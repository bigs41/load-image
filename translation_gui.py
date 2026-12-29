"""Windows desktop interface for the image translation service."""
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from zipfile import ZIP_DEFLATED, ZipFile


def zip_translated_images(output, files):
    """Archive this run's translated images without replacing an existing ZIP."""
    paths = dict.fromkeys(Path(item["output"]) for item in files)
    number = 1
    while True:
        suffix = f" ({number})" if number > 1 else ""
        archive = output.parent / f"{output.name}{suffix}.zip"
        try:
            handle = archive.open("xb")
        except FileExistsError:
            number += 1
            continue
        break

    try:
        with handle, ZipFile(handle, "w", compression=ZIP_DEFLATED) as zip_file:
            for path in paths:
                zip_file.write(path, arcname=path.name)
    except Exception:
        archive.unlink(missing_ok=True)
        raise
    return archive


class QueueHandler(logging.Handler):
    def __init__(self, events):
        super().__init__()
        self.events = events

    def emit(self, record):
        self.events.put(("log", self.format(record)))


class TranslationApp:
    def __init__(self, root, embedded=False):
        self.root = root
        if not embedded:
            root.title("Image Translator • แปลภาพด้วย Google")
            root.geometry("880x680")
            root.minsize(720, 600)
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.worker = None
        self.closing = False
        base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
        self.source = tk.StringVar()
        self.output = tk.StringVar(value=str(base / "output"))
        self.language = tk.StringVar(value="th")
        self.timeout = tk.StringVar(value="90")
        self.limit = tk.StringVar(value="0")
        self.headless = tk.BooleanVar(value=False)
        self.zip_output = tk.BooleanVar(value=False)
        self.ocr_enabled = tk.BooleanVar(value=False)
        self.ocr_languages = tk.StringVar(value="eng")
        self.status = tk.StringVar(value="พร้อมใช้งาน • เลือกโฟลเดอร์รูปภาพเพื่อเริ่ม")
        style = ttk.Style(root)
        style.theme_use("vista" if "vista" in style.theme_names() else "clam")
        style.configure("TLabel", font=("Leelawadee UI", 10))
        style.configure("TButton", font=("Leelawadee UI", 10), padding=6)
        body = ttk.Frame(root, padding=24)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="แปลข้อความในรูปภาพ", font=("Leelawadee UI", 22, "bold")).pack(anchor="w")
        ttk.Label(body, text="Google Translate • รองรับ JPG, PNG, WEBP, GIF และ BMP").pack(anchor="w", pady=(4, 18))
        self.inputs = []
        for label, variable in (("โฟลเดอร์รูปภาพ", self.source), ("บันทึกผลลัพธ์ที่", self.output)):
            ttk.Label(body, text=label).pack(anchor="w")
            row = ttk.Frame(body)
            row.pack(fill="x", pady=(4, 12))
            entry = ttk.Entry(row, textvariable=variable)
            entry.pack(side="left", fill="x", expand=True)
            button = ttk.Button(row, text="เลือกโฟลเดอร์…", command=lambda v=variable: self.browse(v))
            button.pack(side="left", padx=(8, 0))
            self.inputs.extend((entry, button))
        options = ttk.LabelFrame(body, text="ตั้งค่า", padding=12)
        options.pack(fill="x", pady=(0, 14))
        for column, (label, variable, width) in enumerate((("รหัสภาษาปลายทาง", self.language, 10), ("เวลารอ / วินาที", self.timeout, 10), ("จำนวนภาพ (0 = ทั้งหมด)", self.limit, 10))):
            ttk.Label(options, text=label).grid(row=0, column=column, sticky="w", padx=(0, 20))
            entry = ttk.Entry(options, textvariable=variable, width=width)
            entry.grid(row=1, column=column, sticky="w", pady=6)
            self.inputs.append(entry)
        check = ttk.Checkbutton(options, text="ซ่อนหน้าต่าง Chrome (อาจมีปัญหาดาวน์โหลดภาพ)", variable=self.headless)
        check.grid(row=2, column=0, columnspan=3, sticky="w")
        self.inputs.append(check)
        for row, (label, variable) in enumerate((
            ("บันทึกภาพแปลเป็น ZIP หลังจบงาน", self.zip_output),
            ("ตรวจข้อความด้วย OCR และคัดลอกภาพที่ไม่พบข้อความ", self.ocr_enabled),
        ), start=3):
            check = ttk.Checkbutton(options, text=label, variable=variable)
            check.grid(row=row, column=0, columnspan=3, sticky="w")
            self.inputs.append(check)
        ttk.Label(options, text="ภาษา OCR (เช่น eng+jpn)").grid(row=5, column=0, sticky="w")
        ocr_entry = ttk.Entry(options, textvariable=self.ocr_languages, width=18)
        ocr_entry.grid(row=5, column=1, sticky="w")
        self.inputs.append(ocr_entry)
        ttk.Label(options, text="ต้องติดตั้ง Google Chrome และ Tesseract พร้อมภาษา OCR ที่ใช้").grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 0))
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(0, 12))
        self.start_button = ttk.Button(actions, text="เริ่มแปลภาพ", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="หยุดหลังภาพปัจจุบัน", command=self.cancel, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        ttk.Button(actions, text="เปิดผลลัพธ์", command=self.open_output).pack(side="right")
        self.progress = ttk.Progressbar(body, mode="determinate")
        self.progress.pack(fill="x")
        ttk.Label(body, textvariable=self.status, wraplength=780).pack(anchor="w", pady=8)
        self.log = ScrolledText(body, height=10, font=("Consolas", 10), state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)
        if not embedded:
            root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

    def browse(self, variable):
        path = filedialog.askdirectory(parent=self.root, title="เลือกโฟลเดอร์")
        if path:
            variable.set(path)

    def open_output(self):
        path = Path(self.output.get()).expanduser()
        if path.is_dir():
            os.startfile(str(path.resolve()))
        else:
            messagebox.showinfo("ผลลัพธ์", "ยังไม่มีโฟลเดอร์ผลลัพธ์", parent=self.root)

    def start(self):
        try:
            source = Path(self.source.get().strip()).expanduser().resolve()
            if not self.source.get().strip() or not source.is_dir():
                raise ValueError("กรุณาเลือกโฟลเดอร์รูปภาพ")
            if not self.output.get().strip():
                raise ValueError("กรุณาเลือกโฟลเดอร์ผลลัพธ์")
            output = Path(self.output.get().strip()).expanduser().resolve()
            if source == output:
                raise ValueError("กรุณาใช้โฟลเดอร์ผลลัพธ์แยกจากโฟลเดอร์ต้นฉบับ")
            timeout, limit = int(self.timeout.get()), int(self.limit.get())
            if timeout < 1 or limit < 0:
                raise ValueError("เวลารอต้องมากกว่า 0 และจำนวนภาพต้องไม่ติดลบ")
            language = self.language.get().strip()
            if not re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z]{2,4})?", language):
                raise ValueError("กรุณาใส่รหัสภาษา เช่น th, en หรือ ja")
            ocr_config = None
            if self.ocr_enabled.get():
                executable = shutil.which("tesseract")
                if not executable:
                    candidate = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
                    if candidate.is_file():
                        executable = str(candidate)
                if not executable:
                    raise ValueError("ไม่พบ Tesseract OCR กรุณาติดตั้ง Tesseract และภาษา OCR ที่ต้องการก่อน")
                languages = self.ocr_languages.get().strip()
                if not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", languages):
                    raise ValueError("กรุณาระบุภาษา OCR เช่น eng หรือ eng+jpn")
                available = subprocess.run([executable, "--list-langs"], capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                missing = set(languages.split("+")) - set(available.stdout.splitlines()[1:])
                if available.returncode or missing:
                    raise ValueError("ไม่พบภาษา OCR ที่เลือก กรุณาติดตั้งข้อมูลภาษา Tesseract: " + ", ".join(sorted(missing)))
                ocr_config = (executable, languages)
            extensions = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
            if not any(p.is_file() and p.suffix.lower() in extensions for p in source.iterdir()):
                raise ValueError("ไม่พบรูปภาพที่รองรับในโฟลเดอร์นี้")
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror("ตรวจสอบข้อมูล", str(exc), parent=self.root)
            return
        self.stop.clear()
        self.set_running(True)
        self.progress["value"] = 0
        self.status.set("กำลังเปิด Chrome…")
        self.worker = threading.Thread(
            target=self.run,
            args=(source, output, timeout, limit, language, self.headless.get()),
            kwargs={"make_zip": self.zip_output.get(), "ocr_config": ocr_config},
            daemon=False,
        )
        self.worker.start()

    def set_running(self, running):
        for widget in self.inputs + [self.start_button]:
            widget.configure(state="disabled" if running else "normal")
        self.stop_button.configure(state="normal" if running else "disabled")

    def run(self, source, output, timeout, limit, language, headless, *, make_zip=False, ocr_config=None):
        service = None
        handler = QueueHandler(self.events)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
        logging.getLogger().addHandler(handler)
        try:
            from translate import TranslationService
            logging.getLogger().setLevel(logging.INFO)
            output.mkdir(parents=True, exist_ok=True)
            service = TranslationService(headless=headless, download_dir=str(output / ".downloads"), timeout=timeout, target_lang=language)
            service.setup_webdriver()
            result = service.translate_images(str(source), str(output), limit=limit or None, stop_event=self.stop, ocr_languages=ocr_config,
                progress_callback=lambda n, total, name, results: self.events.put(("progress", (n, total, name))))
            if make_zip and result["files"] and not result["remaining"] and not self.stop.is_set():
                try:
                    archive = zip_translated_images(output, result["files"])
                    result["zip"] = str(archive)
                    self.events.put(("log", f"บันทึก ZIP ที่ {archive}"))
                except Exception as exc:
                    result["zip_error"] = str(exc)
                    self.events.put(("log", f"สร้าง ZIP ไม่สำเร็จ • {exc}"))
            (output / "translation_results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            self.events.put(("result", result))
        except Exception as exc:
            self.events.put(("error", str(exc)))
        finally:
            if service:
                service.close()
            logging.getLogger().removeHandler(handler)
            self.events.put(("done", None))

    def cancel(self):
        self.stop.set()
        self.stop_button.configure(state="disabled")
        self.status.set("กำลังหยุด • รอให้ภาพปัจจุบันเสร็จและปิด Chrome")

    def close(self):
        if self.worker and self.worker.is_alive():
            self.closing = True
            self.cancel()
        else:
            self.root.destroy()

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert("end", value + "\n")
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "progress":
                    n, total, name = value
                    self.progress.configure(maximum=total, value=n)
                    if not self.stop.is_set():
                        self.status.set(f"แปลแล้ว {n}/{total} ภาพ • {name}")
                elif kind == "result":
                    label = "หยุดแล้ว" if value["cancelled"] else ("จบงาน (ยังมีภาพค้าง)" if value["remaining"] else "เสร็จแล้ว")
                    zip_status = ""
                    if value.get("zip"):
                        zip_status = f" • ZIP {Path(value['zip']).name}"
                    elif value.get("zip_error"):
                        zip_status = " • สร้าง ZIP ไม่สำเร็จ"
                    self.status.set(f"{label} • สำเร็จ {value['success']} • คัดลอก {value.get('copied', 0)} • ไม่สำเร็จ {value['failed']} • เหลือ {value['remaining']}{zip_status}")
                elif kind == "error":
                    self.status.set("เกิดข้อผิดพลาด")
                    if not self.closing:
                        messagebox.showerror("แปลภาพไม่สำเร็จ", value, parent=self.root)
                elif kind == "done":
                    self.set_running(False)
                    if self.closing:
                        self.root.destroy()
                        return
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


def main():
    if os.name == "nt":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except OSError:
            pass
    root = tk.Tk()
    TranslationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
