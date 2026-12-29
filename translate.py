#!/usr/bin/env python3
"""
Translate images using Google Translate (Selenium + CDP).

Opens the Google Translate Images page, uploads each file, waits for translation,
then downloads the translated image via the "Download translation" button.
"""

import argparse
import base64
import hashlib
import json
import logging
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout) if sys.stdout else logging.NullHandler(),
        logging.FileHandler("translate.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)

TRANSLATE_URL = "https://translate.google.com/?sl=auto&tl={target_lang}&op=images"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

HAS_DOWNLOAD_BUTTON_JS = """
const labels = [
  'download translation',
  'ดาวน์โหลดคำแปล',
  'télécharger la traduction',
  'übersetzung herunterladen',
  'descargar traducción',
];
return Array.from(document.querySelectorAll('button')).some((button) => {
  const label = (button.innerText || button.getAttribute('aria-label') || '').toLowerCase();
  return labels.some((needle) => label.includes(needle));
});
"""

CLICK_DOWNLOAD_BUTTON_JS = """
const labels = [
  'download translation',
  'ดาวน์โหลดคำแปล',
  'télécharger la traduction',
  'übersetzung herunterladen',
  'descargar traducción',
];
const button = Array.from(document.querySelectorAll('button')).find((node) => {
  const label = (node.innerText || node.getAttribute('aria-label') || '').toLowerCase();
  return labels.some((needle) => label.includes(needle));
});
if (!button) {
  return false;
}
button.click();
return true;
"""

HAS_TRANSLATED_IMAGE_JS = """
return Array.from(document.querySelectorAll('div.tyW0pd img, div.CMhTbb.tyW0pd img'))
  .some((img) => img.naturalWidth > 0 && img.offsetWidth > 0);
"""

GET_TRANSLATED_IMAGE_SRC_JS = """
const img = Array.from(document.querySelectorAll('div.tyW0pd img, div.CMhTbb.tyW0pd img'))
  .find((node) => node.offsetWidth > 0 && node.naturalWidth > 0);
return img ? img.src : null;
"""

GET_TRANSLATED_IMAGE_RECT_JS = """
const img = Array.from(document.querySelectorAll('div.tyW0pd img, div.CMhTbb.tyW0pd img'))
  .find((node) => node.offsetWidth > 0 && node.naturalWidth > 0);
if (!img) return null;
const r = img.getBoundingClientRect();
return { x: r.x, y: r.y, width: r.width, height: r.height, scale: window.devicePixelRatio || 1 };
"""

FETCH_BLOB_BYTES_JS = """
const src = arguments[0];
const cb = arguments[arguments.length - 1];
fetch(src)
  .then((response) => response.arrayBuffer())
  .then((buffer) => cb(Array.from(new Uint8Array(buffer))))
  .catch(() => cb(null));
"""


class TranslationService:
    """Automates Google Translate image translation in batch."""

    def __init__(
        self,
        headless: bool = False,
        download_dir: Optional[str] = None,
        timeout: int = 90,
        target_lang: str = "th",
    ):
        self.headless = headless
        self.timeout = timeout
        self.target_lang = target_lang
        self.driver: Optional[webdriver.Chrome] = None
        self.download_dir = Path(download_dir).resolve() if download_dir else None
        self._page_ready = False

    def setup_chrome_options(self) -> Options:
        if not self.download_dir:
            raise RuntimeError("Download directory is required")

        options = Options()
        options.add_argument("--window-size=1920,1080")
        options.add_argument("--force-device-scale-factor=2")
        options.add_argument("--lang=th-TH")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        options.add_experimental_option("useAutomationExtension", False)
        options.add_experimental_option(
            "prefs",
            {
                "download.default_directory": str(self.download_dir),
                "download.prompt_for_download": False,
                "download.directory_upgrade": True,
            },
        )

        if self.headless:
            options.add_argument("--headless=new")
            logger.warning(
                "Headless mode: การดาวน์โหลดอาจได้ไฟล์ต้นฉบับ — "
                "แนะนำรันแบบไม่ใส่ --headless"
            )
        else:
            logger.info("เปิด Chrome แบบเห็นหน้าจอ (แนะนำ)")

        return options

    def setup_webdriver(self) -> webdriver.Chrome:
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            self.driver = webdriver.Chrome(options=self.setup_chrome_options())
            self.driver.set_page_load_timeout(60)
            self._setup_cdp()
            logger.info("WebDriver initialized successfully")
            logger.info("Browser download directory: %s", self.download_dir)
            return self.driver
        except WebDriverException as exc:
            logger.error("Failed to initialize WebDriver: %s", exc)
            raise

    def _setup_cdp(self) -> None:
        if not self.driver or not self.download_dir:
            raise RuntimeError("WebDriver not initialized")

        self.driver.execute_cdp_cmd(
            "Page.setDownloadBehavior",
            {
                "behavior": "allow",
                "downloadPath": str(self.download_dir),
            },
        )

    def open_translate_page(self) -> None:
        if not self.driver:
            raise RuntimeError("WebDriver not initialized")

        url = TRANSLATE_URL.format(target_lang=self.target_lang)
        logger.info("Opening Google Translate image page: %s", url)
        self.driver.get(url)

        WebDriverWait(self.driver, self.timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "input[type='file']"))
        )
        time.sleep(1)
        self._page_ready = True
        logger.info("Page ready (current URL: %s)", self.driver.current_url)

    def _find_image_upload_input(self):
        if not self.driver:
            raise RuntimeError("WebDriver not initialized")

        for upload in self.driver.find_elements(By.CSS_SELECTOR, "input[type='file']"):
            accept = (upload.get_attribute("accept") or "").lower()
            if "image" in accept or "webp" in accept or "jpeg" in accept:
                return upload

        file_inputs = self.driver.find_elements(By.CSS_SELECTOR, "input[type='file']")
        if file_inputs:
            return file_inputs[-1]

        raise TimeoutException("Image upload input not found")

    def upload_image(self, image_path: str) -> None:
        if not self.driver:
            raise RuntimeError("WebDriver not initialized")

        resolved = str(Path(image_path).resolve())
        if not Path(resolved).is_file():
            raise FileNotFoundError(f"Image not found: {resolved}")

        logger.info("Uploading image: %s", resolved)
        upload = self._find_image_upload_input()
        upload.send_keys(resolved)
        logger.info("Image uploaded")

    def wait_for_translation(self) -> None:
        if not self.driver:
            raise RuntimeError("WebDriver not initialized")

        logger.info("Waiting for translation to complete")
        wait = WebDriverWait(self.driver, self.timeout, poll_frequency=0.5)
        started = time.time()

        wait.until(lambda driver: driver.execute_script(HAS_TRANSLATED_IMAGE_JS))
        logger.info("Translated image preview is visible (%.1fs)", time.time() - started)

        wait.until(lambda driver: driver.execute_script(HAS_DOWNLOAD_BUTTON_JS))
        time.sleep(1)
        logger.info("Download button ready (%.1fs)", time.time() - started)

    @staticmethod
    def _file_md5(path: Path) -> str:
        return hashlib.md5(path.read_bytes()).hexdigest()

    @staticmethod
    def _is_valid_image_file(path: Path) -> bool:
        suffix = path.suffix.lower()
        if suffix not in IMAGE_EXTENSIONS:
            return False

        try:
            header = path.read_bytes()[:12]
        except OSError:
            return False

        if header.startswith(b"\xff\xd8\xff"):
            return suffix in {".jpg", ".jpeg"}
        if header.startswith(b"\x89PNG\r\n\x1a\n"):
            return suffix == ".png"
        if header.startswith(b"GIF8"):
            return suffix == ".gif"
        if header.startswith(b"RIFF") and len(header) >= 12 and header[8:12] == b"WEBP":
            return suffix == ".webp"

        return False

    def _cleanup_download_dir(self) -> None:
        if not self.download_dir:
            return

        for path in self.download_dir.iterdir():
            if path.is_file():
                path.unlink(missing_ok=True)

    def _list_completed_downloads(self) -> set[Path]:
        if not self.download_dir:
            raise RuntimeError("Download directory not configured")

        return {
            path.resolve()
            for path in self.download_dir.iterdir()
            if path.is_file() and not path.name.endswith(".crdownload")
        }

    def _wait_for_new_download(self, existing_files: set[Path]) -> Path:
        if not self.download_dir:
            raise RuntimeError("Download directory not configured")

        deadline = time.time() + self.timeout
        ignored_files: set[Path] = set()

        while time.time() < deadline:
            if list(self.download_dir.glob("*.crdownload")):
                time.sleep(0.3)
                continue

            new_files = self._list_completed_downloads() - existing_files - ignored_files
            image_files = [path for path in new_files if self._is_valid_image_file(path)]

            if image_files:
                return max(image_files, key=lambda path: path.stat().st_mtime)

            for path in new_files:
                logger.warning("Ignoring non-image download: %s", path.name)
                path.unlink(missing_ok=True)
                ignored_files.add(path.resolve())

            time.sleep(0.3)

        raise TimeoutException("Timed out waiting for translated image download")

    def _click_download_translation(self) -> None:
        if not self.driver:
            raise RuntimeError("WebDriver not initialized")

        clicked = self.driver.execute_script(CLICK_DOWNLOAD_BUTTON_JS)
        if not clicked:
            raise RuntimeError("Download translation button not found")

        logger.info("Clicked Download translation")

    def download_translated_image(self, source_file: Path, output_base: Path) -> Path:
        if not self.driver or not self.download_dir:
            raise RuntimeError("WebDriver not initialized")

        if not self.headless:
            try:
                return self._save_via_download(source_file, output_base)
            except RuntimeError as exc:
                if "original" not in str(exc).lower():
                    raise
                logger.warning(
                    "Download returned original file, using capture fallback"
                )
        else:
            logger.info("Headless mode: using capture fallback instead of download")

        return self._save_via_capture(source_file, output_base)

    def _save_via_download(self, source_file: Path, output_base: Path) -> Path:
        self._cleanup_download_dir()
        existing_files = self._list_completed_downloads()
        self._click_download_translation()
        downloaded = self._wait_for_new_download(existing_files)

        if not self._is_valid_image_file(downloaded):
            downloaded.unlink(missing_ok=True)
            raise RuntimeError(f"Downloaded file is not a valid image: {downloaded.name}")

        if self._file_md5(downloaded) == self._file_md5(source_file):
            downloaded.unlink(missing_ok=True)
            raise RuntimeError("Downloaded file matches the original")

        output_path = output_base.with_suffix(downloaded.suffix)
        return self._move_to_output(downloaded, output_path, "download")

    def _save_via_capture(self, source_file: Path, output_base: Path) -> Path:
        source_md5 = self._file_md5(source_file)

        blob_path = self._save_via_blob(source_file, output_base, source_md5)
        if blob_path:
            return blob_path

        return self._save_via_cdp(source_file, output_base, source_md5)

    def _save_via_blob(
        self, source_file: Path, output_base: Path, source_md5: str
    ) -> Optional[Path]:
        if not self.driver:
            raise RuntimeError("WebDriver not initialized")

        src = self.driver.execute_script(GET_TRANSLATED_IMAGE_SRC_JS)
        if not src:
            return None

        bytes_list = self.driver.execute_async_script(FETCH_BLOB_BYTES_JS, src)
        if not bytes_list:
            return None

        data = bytes(bytes_list)
        if hashlib.md5(data).hexdigest() == source_md5:
            return None

        suffix = self._suffix_from_bytes(data) or source_file.suffix
        output_path = output_base.with_suffix(suffix)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            output_path.unlink()
        output_path.write_bytes(data)
        logger.info(
            "Saved translated image via blob: %s (%s bytes)",
            output_path.name,
            output_path.stat().st_size,
        )
        return output_path

    def _save_via_cdp(
        self, source_file: Path, output_base: Path, source_md5: str
    ) -> Path:
        if not self.driver:
            raise RuntimeError("WebDriver not initialized")

        rect = self.driver.execute_script(GET_TRANSLATED_IMAGE_RECT_JS)
        if not rect:
            raise RuntimeError("Translated image element not found for CDP capture")

        shot = self.driver.execute_cdp_cmd(
            "Page.captureScreenshot",
            {
                "clip": {**rect, "scale": rect["scale"]},
                "captureBeyondViewport": True,
            },
        )
        data = base64.b64decode(shot["data"])
        if hashlib.md5(data).hexdigest() == source_md5:
            raise RuntimeError("Captured image matches the original")

        output_path = output_base.with_suffix(".png")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            output_path.unlink()
        output_path.write_bytes(data)
        logger.info(
            "Saved translated image via CDP capture: %s (%s bytes)",
            output_path.name,
            output_path.stat().st_size,
        )
        return output_path

    @staticmethod
    def _suffix_from_bytes(data: bytes) -> Optional[str]:
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if data.startswith(b"GIF8"):
            return ".gif"
        if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
            return ".webp"
        return None

    def _move_to_output(
        self, source: Path, output_path: Path, method: str
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            output_path.unlink()
        shutil.move(str(source), str(output_path))
        logger.info(
            "Saved translated image via %s: %s (%s bytes)",
            method,
            output_path.name,
            output_path.stat().st_size,
        )
        return output_path

    def _translate_single_image(self, image_file: Path, output_base: Path) -> Path:
        for attempt in range(1, 4):
            try:
                if attempt > 1:
                    logger.info("Retry %s/3 for %s", attempt, image_file.name)
                    self.reset_for_next_image()

                self.upload_image(str(image_file))
                time.sleep(0.5)
                self.wait_for_translation()
                return self.download_translated_image(image_file, output_base)

            except TimeoutException as exc:
                if attempt == 3:
                    raise
                logger.warning("Timeout on attempt %s: %s", attempt, exc)
            except RuntimeError as exc:
                message = str(exc).lower()
                if attempt < 3 and (
                    "not a valid image" in message
                    or "timed out" in message
                    or "not found" in message
                ):
                    logger.warning("Save issue on attempt %s: %s", attempt, exc)
                    continue
                raise
            except WebDriverException as exc:
                if "stale element" in str(exc).lower() and attempt < 3:
                    logger.warning("Stale element on attempt %s, retrying", attempt)
                    continue
                raise

        raise RuntimeError(f"Failed to translate {image_file.name}")

    def reset_for_next_image(self) -> None:
        self._page_ready = False
        self.open_translate_page()

    def translate_images(
        self,
        image_dir: str,
        output_dir: str = "output",
        pattern: str = "*",
        limit: Optional[int] = None,
        progress_callback=None,
        stop_event=None,
        ocr_languages=None,
    ) -> dict:
        image_path = Path(image_dir)
        output_path = Path(output_dir)

        if not image_path.exists():
            raise FileNotFoundError(f"Directory not found: {image_path}")

        output_path.mkdir(parents=True, exist_ok=True)

        image_files = sorted(
            f
            for f in image_path.glob(pattern)
            if f.is_file() and f.suffix.lower() in IMAGE_EXTENSIONS
        )

        if limit:
            image_files = image_files[:limit]

        if not image_files:
            raise ValueError(f"No supported images found in {image_path}")

        logger.info("Found %s image(s) to translate", len(image_files))

        results = {
            "total": len(image_files),
            "success": 0,
            "failed": 0,
            "errors": [],
            "files": [],
            "copied": 0,
        }

        self.open_translate_page()
        for idx, image_file in enumerate(image_files, 1):
            if stop_event is not None and stop_event.is_set():
                break
            logger.info("Processing image %s/%s: %s", idx, len(image_files), image_file.name)
            output_base = output_path / f"{image_file.stem}_translated"
            try:
                copy_original = False
                if ocr_languages:
                    try:
                        scan = subprocess.run(
                            [ocr_languages[0], str(image_file), "stdout", "-l", ocr_languages[1]],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        if scan.returncode != 0:
                            raise RuntimeError(scan.stderr.strip())
                        copy_original = not scan.stdout.strip()
                    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
                        logger.warning("OCR ไม่สำเร็จ ส่งภาพไปแปล: %s", exc)
                if copy_original:
                    saved_path = output_base.with_suffix(image_file.suffix)
                    shutil.copy2(image_file, saved_path)
                    results["copied"] += 1
                    logger.info("OCR ไม่พบข้อความ คัดลอกภาพ: %s", image_file.name)
                else:
                    saved_path = self._translate_single_image(image_file, output_base)
                results["success"] += 1
                results["files"].append({"file": str(image_file), "output": str(saved_path), "copied": copy_original})
            except Exception as exc:
                results["failed"] += 1
                results["errors"].append({"file": str(image_file), "error": str(exc)})
                logger.error("Error processing %s: %s", image_file.name, exc)
            if progress_callback:
                progress_callback(idx, len(image_files), image_file.name, results)
            if stop_event is not None and stop_event.is_set():
                break
            if idx < len(image_files):
                try:
                    self.reset_for_next_image()
                except Exception as exc:
                    logger.error("Failed to reset page: %s", exc)
                    break

        results["processed"] = results["success"] + results["failed"]
        results["cancelled"] = bool(stop_event is not None and stop_event.is_set())
        results["remaining"] = results["total"] - results["processed"]
        logger.info("\n%s", "=" * 60)
        logger.info("TRANSLATION SUMMARY")
        logger.info("%s", "=" * 60)
        logger.info("Total images: %s", results["total"])
        logger.info("Successfully translated: %s", results["success"])
        logger.info("Failed: %s", results["failed"])

        return results

    def close(self) -> None:
        if self.driver:
            try:
                logger.info("Closing browser...")
                self.driver.quit()
            except Exception as exc:
                logger.error("Error closing browser: %s", exc)
            finally:
                self.driver = None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Translate images using Google Translate (Selenium + download)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python translate.py
  python translate.py -i images -o output
  python translate.py --timeout 90 --limit 1
        """,
    )

    parser.add_argument(
        "--images", "-i", type=str, default="images", help="Input image directory"
    )
    parser.add_argument(
        "--output", "-o", type=str, default="output", help="Output directory"
    )
    parser.add_argument(
        "--pattern", "-p", type=str, default="*", help="Glob pattern for image files"
    )
    parser.add_argument(
        "--headless",
        "-lh",
        action="store_true",
        help="Run browser in headless mode",
    )
    parser.add_argument(
        "--download",
        "-d",
        type=str,
        default=None,
        help="Temporary browser download directory (default: output/.downloads)",
    )
    parser.add_argument(
        "--timeout",
        "-t",
        type=int,
        default=90,
        help="Timeout in seconds (default: 90)",
    )
    parser.add_argument(
        "--target-lang",
        type=str,
        default="th",
        help="Target language code (default: th)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Process only the first N images (useful for testing)",
    )

    args = parser.parse_args()
    download_dir = args.download or str(Path(args.output) / ".downloads")

    translator = TranslationService(
        headless=args.headless,
        download_dir=download_dir,
        timeout=args.timeout,
        target_lang=args.target_lang,
    )

    try:
        translator.setup_webdriver()
        results = translator.translate_images(
            image_dir=args.images,
            output_dir=args.output,
            pattern=args.pattern,
            limit=args.limit,
        )

        results_file = Path(args.output) / "translation_results.json"
        with open(results_file, "w", encoding="utf-8") as handle:
            json.dump(results, handle, indent=2, ensure_ascii=False)
        logger.info("Results saved to: %s", results_file)

        return 0 if results["failed"] == 0 else 1

    except Exception as exc:
        logger.error("Translation failed: %s", exc)
        return 1

    finally:
        translator.close()


if __name__ == "__main__":
    sys.exit(main())
