"""Resumable gallery image scraper.

Link collection is sequential and delayed. Image downloads run in parallel
workers (configurable). Links are cached before downloads start, and existing
files are skipped.
"""

from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


LOG = logging.getLogger("gallery_scraper")
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class ScraperError(RuntimeError):
    """A useful, user-facing scraper failure."""


@dataclass
class CachedPage:
    index: int
    page_url: str
    image_url: str | None = None


@dataclass
class GalleryCache:
    gallery_url: str
    expected_length: int
    pages: list[CachedPage]

    def to_dict(self) -> dict:
        return {
            "gallery_url": self.gallery_url,
            "expected_length": self.expected_length,
            "pages": [asdict(page) for page in self.pages],
        }

    @classmethod
    def from_dict(cls, value: dict) -> "GalleryCache":
        return cls(
            gallery_url=value["gallery_url"],
            expected_length=int(value["expected_length"]),
            pages=[CachedPage(**page) for page in value["pages"]],
        )


def listing_url(gallery_url: str, page: int) -> str:
    """Set the p query argument while preserving all other query arguments."""
    parsed = urlparse(gallery_url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["p"] = str(page)
    return urlunparse(parsed._replace(query=urlencode(query)))


def parse_gallery(html: str, base_url: str) -> tuple[int, list[str]]:
    """Return the declared image count and thumbnail detail-page links."""
    soup = BeautifulSoup(html, "html.parser")
    length = None

    for cell in soup.select("#gdd td, #gdd div"):
        if cell.get_text(" ", strip=True).lower().rstrip(":") == "length":
            sibling = cell.find_next_sibling()
            if sibling:
                match = re.search(r"\d+", sibling.get_text(" ", strip=True))
                if match:
                    length = int(match.group())
                    break

    if length is None:
        match = re.search(r"\bLength\s*:\s*(\d+)\s*(?:pages?)?", soup.get_text(" ", strip=True), re.I)
        if match:
            length = int(match.group(1))

    links: list[str] = []
    seen: set[str] = set()
    for anchor in soup.select("div#gdt.gt200 a[href], div#gdt a[href]"):
        url = urljoin(base_url, anchor["href"])
        if "/s/" in urlparse(url).path and url not in seen:
            seen.add(url)
            links.append(url)

    if length is None:
        raise ScraperError("ไม่พบค่า Length ในหน้าแกลเลอรี")
    if not links:
        raise ScraperError("ไม่พบลิงก์รูปใน div#gdt (อาจต้องใช้ cookie หรือถูก rate-limit)")
    return length, links


def _accept_gallery_warning(
    response: requests.Response, session: requests.Session, *, timeout: float, stream: bool = False
) -> requests.Response:
    """Follow E-Hentai's one-time offensive-content warning when present."""
    if "text/html" not in response.headers.get("Content-Type", "").lower():
        return response
    if "content warning" not in response.text.lower():
        return response
    soup = BeautifulSoup(response.text, "html.parser")
    link = soup.find("a", href=re.compile(r"[?&]nw=session(?:&|$)"))
    if not link:
        return response
    warning_url = urljoin(response.url, link["href"])
    response.close()
    return session.get(warning_url, timeout=timeout, stream=stream)


def parse_image_url(html: str, base_url: str) -> str:
    """Extract the displayed image from a gallery image page."""
    soup = BeautifulSoup(html, "html.parser")
    image = soup.select_one("img#img")
    if image and image.get("src"):
        return urljoin(base_url, image["src"])
    raise ScraperError(f"ไม่พบ img#img ใน {base_url}")


def extension_for(url: str, content_type: str | None) -> str:
    content_type = (content_type or "").split(";", 1)[0].strip().lower()
    known = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/avif": ".avif",
    }
    if content_type in known:
        return known[content_type]
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}:
        return ".jpg" if suffix == ".jpeg" else suffix
    return mimetypes.guess_extension(content_type) or ".img"


@dataclass
class _WorkerState:
    session: requests.Session
    last_request_at: float = 0.0


class GalleryScraper:
    def __init__(
        self,
        output_dir: Path,
        *,
        delay: float = 1.5,
        timeout: float = 30,
        cookie: str | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        workers: int = 4,
    ) -> None:
        self.output_dir = output_dir
        self.delay = max(0, delay)
        self.timeout = timeout
        self.workers = max(1, workers)
        self._user_agent = user_agent
        self._cookie = cookie
        self.session = self._make_session()
        self._last_request_at = 0.0
        self._worker_local = threading.local()

    def _make_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({"User-Agent": self._user_agent})
        if self._cookie:
            session.headers.update({"Cookie": self._cookie})
        retry = Retry(
            total=4,
            connect=4,
            read=4,
            status=4,
            backoff_factor=1,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
            respect_retry_after_header=True,
        )
        session.mount("https://", HTTPAdapter(max_retries=retry))
        session.mount("http://", HTTPAdapter(max_retries=retry))
        return session

    @property
    def cache_path(self) -> Path:
        return self.output_dir / "links.json"

    def _wait_since(self, last_request_at: float) -> None:
        remaining = self.delay - (time.monotonic() - last_request_at)
        if remaining > 0:
            time.sleep(remaining)

    def _get_worker_state(self) -> _WorkerState:
        state = getattr(self._worker_local, "state", None)
        if state is None:
            state = _WorkerState(session=self._make_session())
            self._worker_local.state = state
        return state

    def _get_with_state(
        self,
        state: _WorkerState,
        url: str,
        *,
        referer: str | None = None,
        stream: bool = False,
    ) -> requests.Response:
        self._wait_since(state.last_request_at)
        headers = {"Referer": referer} if referer else None
        response = state.session.get(url, headers=headers, timeout=self.timeout, stream=stream)
        response = _accept_gallery_warning(response, state.session, timeout=self.timeout, stream=stream)
        state.last_request_at = time.monotonic()
        if response.status_code in (403, 509):
            response.close()
            raise ScraperError(
                f"เว็บไซต์ตอบ HTTP {response.status_code}; โปรดเว้นช่วงนานขึ้น "
                "หรือตั้ง --cookie จาก session ที่มีสิทธิ์"
            )
        response.raise_for_status()
        return response

    def _get(self, url: str, *, referer: str | None = None, stream: bool = False) -> requests.Response:
        self._wait_since(self._last_request_at)
        headers = {"Referer": referer} if referer else None
        response = self.session.get(url, headers=headers, timeout=self.timeout, stream=stream)
        response = _accept_gallery_warning(response, self.session, timeout=self.timeout, stream=stream)
        self._last_request_at = time.monotonic()
        if response.status_code in (403, 509):
            response.close()
            raise ScraperError(
                f"เว็บไซต์ตอบ HTTP {response.status_code}; โปรดเว้นช่วงนานขึ้น "
                "หรือตั้ง --cookie จาก session ที่มีสิทธิ์"
            )
        response.raise_for_status()
        return response

    def _save_cache(self, cache: GalleryCache) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(cache.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.cache_path)

    def load_cache(self, gallery_url: str) -> GalleryCache | None:
        if not self.cache_path.exists():
            return None
        cache = GalleryCache.from_dict(json.loads(self.cache_path.read_text(encoding="utf-8")))
        if cache.gallery_url.rstrip("/") != gallery_url.rstrip("/"):
            raise ScraperError(
                f"{self.cache_path} เป็น cache ของ URL อื่น; ใช้ output directory ใหม่ "
                "หรือลบไฟล์ cache เดิม"
            )
        return cache

    def collect_links(self, gallery_url: str, *, refresh: bool = False) -> GalleryCache:
        if not refresh:
            cached = self.load_cache(gallery_url)
            if cached and len(cached.pages) >= cached.expected_length:
                LOG.info("ใช้ลิงก์จาก cache จำนวน %d รายการ", len(cached.pages))
                return cached

        all_links: list[str] = []
        seen: set[str] = set()
        expected_length: int | None = None
        page_number = 0

        while expected_length is None or len(all_links) < expected_length:
            url = listing_url(gallery_url, page_number)
            LOG.info("อ่านหน้ารายการ %d: %s", page_number, url)
            response = self._get(url, referer=gallery_url)
            found_length, page_links = parse_gallery(response.text, response.url)
            expected_length = expected_length or found_length
            new_links = [link for link in page_links if link not in seen]
            if not new_links:
                break
            seen.update(new_links)
            all_links.extend(new_links)
            page_number += 1

        if expected_length is None:
            raise ScraperError("ไม่สามารถอ่านจำนวนหน้าได้")
        if len(all_links) < expected_length:
            raise ScraperError(
                f"พบลิงก์เพียง {len(all_links)} จาก Length {expected_length}; "
                "ยังไม่เขียนทับ cache เพื่อป้องกันข้อมูลไม่ครบ"
            )

        pages = [CachedPage(index=i, page_url=url) for i, url in enumerate(all_links[:expected_length], 1)]
        cache = GalleryCache(gallery_url=gallery_url, expected_length=expected_length, pages=pages)
        self._save_cache(cache)
        LOG.info("บันทึก cache %d ลิงก์ที่ %s", len(pages), self.cache_path)
        return cache

    def _existing_image(self, index: int) -> Path | None:
        matches = [
            path
            for path in self.output_dir.glob(f"{index:04d}.*")
            if path.suffix not in {".part", ".tmp"} and path.is_file()
        ]
        return matches[0] if matches else None

    def _download_page(
        self,
        page: CachedPage,
        cache: GalleryCache,
        cache_lock: threading.Lock,
    ) -> str:
        existing = self._existing_image(page.index)
        if existing:
            LOG.info("[%d/%d] มีไฟล์แล้ว: %s", page.index, cache.expected_length, existing.name)
            return "skipped"

        state = self._get_worker_state()
        LOG.info("[%d/%d] เปิดหน้ารูป", page.index, cache.expected_length)

        if not page.image_url:
            detail = self._get_with_state(state, page.page_url, referer=cache.gallery_url)
            image_url = parse_image_url(detail.text, detail.url)
            with cache_lock:
                page.image_url = image_url
                self._save_cache(cache)
        else:
            image_url = page.image_url

        response = self._get_with_state(state, image_url, referer=page.page_url, stream=True)
        content_type = response.headers.get("Content-Type")
        if content_type and not content_type.lower().startswith("image/"):
            response.close()
            raise ScraperError(f"URL รูปตอบ Content-Type ที่ไม่ใช่ภาพ: {content_type}")

        target = self.output_dir / f"{page.index:04d}{extension_for(image_url, content_type)}"
        temporary = target.with_suffix(target.suffix + ".part")
        try:
            with temporary.open("wb") as file:
                for chunk in response.iter_content(chunk_size=128 * 1024):
                    if chunk:
                        file.write(chunk)
            if temporary.stat().st_size == 0:
                raise ScraperError(f"ไฟล์รูปว่างเปล่า: {image_url}")
            temporary.replace(target)
        finally:
            response.close()
        LOG.info("[%d/%d] บันทึก %s", page.index, cache.expected_length, target.name)
        return "completed"

    def download(self, cache: GalleryCache) -> tuple[int, int]:
        completed = skipped = 0
        cache_lock = threading.Lock()

        if self.workers == 1:
            for page in cache.pages:
                result = self._download_page(page, cache, cache_lock)
                if result == "skipped":
                    skipped += 1
                else:
                    completed += 1
            return completed, skipped

        with ThreadPoolExecutor(max_workers=self.workers) as executor:
            futures = [
                executor.submit(self._download_page, page, cache, cache_lock)
                for page in cache.pages
            ]
            for future in as_completed(futures):
                result = future.result()
                if result == "skipped":
                    skipped += 1
                else:
                    completed += 1
        return completed, skipped


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="เก็บลิงก์และดาวน์โหลดรูปจากหน้า gallery แบบ resume ได้")
    parser.add_argument("url", help="URL หน้า gallery")
    parser.add_argument("-o", "--output", type=Path, default=Path("downloads"), help="โฟลเดอร์ปลายทาง")
    parser.add_argument("--delay", type=float, default=1.5, help="เวลารอขั้นต่ำระหว่าง request (วินาที)")
    parser.add_argument("--timeout", type=float, default=30, help="request timeout (วินาที)")
    parser.add_argument("--cookie", help='ค่า Cookie header เช่น "ipb_member_id=...; ipb_pass_hash=..."')
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    parser.add_argument("--refresh-links", action="store_true", help="ดึงลิงก์รายการใหม่ แม้มี cache")
    parser.add_argument("--links-only", action="store_true", help="เก็บ links.json เท่านั้น ยังไม่โหลดรูป")
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="จำนวน worker สำหรับดาวน์โหลดรูปพร้อมกัน (1 = sequential)",
    )
    return parser


def main() -> int:
    # Keep Thai CLI output working even when Windows starts Python with a
    # legacy console encoding such as cp1252.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    scraper = GalleryScraper(
        args.output,
        delay=args.delay,
        timeout=args.timeout,
        cookie=args.cookie,
        user_agent=args.user_agent,
        workers=args.workers,
    )
    try:
        cache = scraper.collect_links(args.url, refresh=args.refresh_links)
        if args.links_only:
            LOG.info("เสร็จสิ้น: เก็บ %d ลิงก์", len(cache.pages))
            return 0
        downloaded, skipped = scraper.download(cache)
        LOG.info("เสร็จสิ้น: ดาวน์โหลดใหม่ %d, ข้ามไฟล์เดิม %d", downloaded, skipped)
        return 0
    except (ScraperError, requests.RequestException, OSError, ValueError, json.JSONDecodeError) as error:
        LOG.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
