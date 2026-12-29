"""Unified gallery downloader and Google image translator."""
import os
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from download_gui import GalleryApp
from translation_gui import TranslationApp


class LoadImageApp:
    def __init__(self, root):
        self.root = root
        self.closing = False
        root.title("Load Image • ดาวน์โหลดและแปลภาพ")
        root.geometry("960x820")
        root.minsize(900, 780)
        # Keep user files in Documents, fully separate from the executable and
        # PyInstaller's replaceable build directories.
        base = (
            Path.home() / "Documents" / "LoadImage"
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent
        )
        self.base = base.resolve()
        bar = ttk.Frame(root, padding=(20, 12))
        bar.pack(fill="x")
        self.auto_translate = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="แปลภาพอัตโนมัติหลังดาวน์โหลดเสร็จ (ใช้ค่าจากแท็บแปลภาพ)", variable=self.auto_translate).pack(side="left")
        ttk.Button(bar, text="ส่งโฟลเดอร์ดาวน์โหลดไปแปล", command=self.use_downloads).pack(side="right")
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        download_frame = ttk.Frame(self.tabs)
        self.translation_frame = ttk.Frame(self.tabs)
        self.tabs.add(download_frame, text="  ดาวน์โหลดภาพ  ")
        self.tabs.add(self.translation_frame, text="  แปลภาพด้วย Google  ")
        self.downloader = GalleryApp(download_frame, embedded=True, on_completed=self.download_completed)
        self.translator = TranslationApp(self.translation_frame, embedded=True)
        self.downloader.output.set(str(self.base / "downloads"))
        self.translator.output.set(str(self.base / "output"))
        root.protocol("WM_DELETE_WINDOW", self.close)

    def use_downloads(self):
        if self.translator.worker and self.translator.worker.is_alive():
            self.tabs.select(self.translation_frame)
            return False
        source = Path(self.downloader.output.get()).expanduser().resolve()
        downloads_root = (self.base / "downloads").resolve()
        try:
            relative = source.relative_to(downloads_root)
        except ValueError:
            # Keep the user's current translation destination for custom paths.
            pass
        else:
            self.translator.output.set(str(self.base / "output" / relative))
        self.translator.source.set(str(source))
        self.tabs.select(self.translation_frame)
        return True

    def download_completed(self):
        if self.closing or self.downloader.links_only.get():
            return
        if self.auto_translate.get() and self.use_downloads():
            self.translator.start()

    def close(self):
        self.closing = True
        self.downloader.stop()
        if self.translator.worker and self.translator.worker.is_alive():
            self.translator.cancel()
        self.wait_for_shutdown()

    def wait_for_shutdown(self):
        downloading = self.downloader.process and self.downloader.process.poll() is None
        translating = self.translator.worker and self.translator.worker.is_alive()
        if downloading or translating:
            self.root.after(100, self.wait_for_shutdown)
        else:
            self.root.destroy()


def main():
    if "--worker" in sys.argv:
        sys.argv.remove("--worker")
        for name, descriptor in (("stdout", 1), ("stderr", 2)):
            if getattr(sys, name) is None:
                setattr(sys, name, open(descriptor, "w", encoding="utf-8", buffering=1, closefd=False))
        from scraper import main as worker_main
        return worker_main()
    if os.name == "nt":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except OSError:
            pass
    root = tk.Tk()
    LoadImageApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
