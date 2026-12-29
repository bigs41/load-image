"""Windows desktop front end; downloads run in an isolated worker process."""
from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from urllib.parse import urlparse


class GalleryApp:
    def __init__(self, root: tk.Tk, embedded=False, on_completed=None):
        self.on_completed = on_completed
        self.root = root
        self.process = None
        self.events = queue.Queue()
        self.stopping = False
        self.finished_pages = set()
        if not embedded:
            root.title("Gallery Downloader")
            root.geometry("850x650")
            root.minsize(700, 560)
        style = ttk.Style()
        style.theme_use("vista" if "vista" in style.theme_names() else "clam")
        style.configure("TLabel", font=("Segoe UI", 10))
        body = ttk.Frame(root, padding=24)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="Gallery Downloader", font=("Segoe UI", 22, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(body, text="ดาวน์โหลดภาพ • เก็บลิงก์ • ทำงานต่อจากไฟล์เดิม", foreground="#666666").grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 20))
        self.url = tk.StringVar()
        self.output = tk.StringVar(value=str(Path.home() / "Downloads" / "GalleryDownloader"))
        self.cookie = tk.StringVar()
        self.workers = tk.StringVar(value="4")
        self.delay = tk.StringVar(value="1.5")
        self.timeout = tk.StringVar(value="30")
        self.links_only = tk.BooleanVar()
        self.refresh = tk.BooleanVar()
        self.inputs = []
        for row, label, variable in [(2, "Gallery URL", self.url), (3, "โฟลเดอร์ปลายทาง", self.output), (4, "Cookie (ถ้ามี)", self.cookie)]:
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=7)
            entry = ttk.Entry(body, textvariable=variable, show="•" if row == 4 else "")
            entry.grid(row=row, column=1, columnspan=1 if row == 3 else 2, sticky="ew", pady=7)
            self.inputs.append(entry)
        browse = ttk.Button(body, text="เลือก…", command=self.browse)
        browse.grid(row=3, column=2, padx=(8, 0))
        self.inputs.append(browse)
        options = ttk.LabelFrame(body, text="ตั้งค่า", padding=12)
        options.grid(row=5, column=0, columnspan=3, sticky="ew", pady=12)
        for column, (label, variable) in enumerate([("Workers", self.workers), ("Delay (วินาที)", self.delay), ("Timeout (วินาที)", self.timeout)]):
            ttk.Label(options, text=label).grid(row=0, column=column * 2, padx=(0, 6))
            entry = ttk.Entry(options, textvariable=variable, width=7)
            entry.grid(row=0, column=column * 2 + 1, padx=(0, 18))
            self.inputs.append(entry)
        for column, (label, variable) in enumerate([("เก็บลิงก์อย่างเดียว", self.links_only), ("ดึงลิงก์ใหม่", self.refresh)]):
            check = ttk.Checkbutton(options, text=label, variable=variable)
            check.grid(row=1, column=column * 2, columnspan=2, sticky="w", pady=(12, 0))
            self.inputs.append(check)
        actions = ttk.Frame(body)
        actions.grid(row=6, column=0, columnspan=3, sticky="w", pady=6)
        self.start_button = ttk.Button(actions, text="เริ่มดาวน์โหลด", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="หยุด", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        ttk.Button(actions, text="เปิดโฟลเดอร์", command=self.open_folder).pack(side="left")
        self.status = tk.StringVar(value="พร้อมทำงาน")
        ttk.Label(body, textvariable=self.status).grid(row=7, column=0, columnspan=3, sticky="w", pady=(12, 4))
        self.progress = ttk.Progressbar(body, mode="determinate")
        self.progress.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        self.log = ScrolledText(body, height=12, font=("Consolas", 10), state="disabled", wrap="word")
        self.log.grid(row=9, column=0, columnspan=3, sticky="nsew")
        body.rowconfigure(9, weight=1)
        if not embedded:
            root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

    def browse(self):
        selected = filedialog.askdirectory(initialdir=str(Path.home()))
        if selected:
            self.output.set(selected)

    def open_folder(self):
        try:
            path = Path(self.output.get()).expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(path)
        except OSError as error:
            messagebox.showerror("เปิดโฟลเดอร์ไม่ได้", str(error))

    def start(self):
        try:
            url = self.url.get().strip()
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("กรุณากรอก URL ที่ขึ้นต้นด้วย http:// หรือ https://")
            workers, delay, timeout = int(self.workers.get()), float(self.delay.get()), float(self.timeout.get())
            if not (1 <= workers <= 32 and 0 <= delay <= 3600 and 0 < timeout <= 3600):
                raise ValueError("Workers ต้องเป็น 1–32, Delay 0–3600 และ Timeout มากกว่า 0 ถึง 3600")
            if not self.output.get().strip():
                raise ValueError("กรุณาเลือกโฟลเดอร์ปลายทาง")
            command = [sys.executable]
            if not getattr(sys, "frozen", False):
                command.append(str(Path(__file__).resolve()))
            command += ["--worker", url, "-o", str(Path(self.output.get()).expanduser().resolve()), "--workers", str(workers), "--delay", str(delay), "--timeout", str(timeout)]
            if self.cookie.get().strip():
                command += ["--cookie", self.cookie.get().strip()]
            if self.links_only.get():
                command.append("--links-only")
            if self.refresh.get():
                command.append("--refresh-links")
            self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (ValueError, OSError) as error:
            messagebox.showerror("เริ่มงานไม่ได้", str(error))
            return
        self.stopping = False
        self.finished_pages.clear()
        self.progress.configure(value=0)
        self.status.set("กำลังเก็บลิงก์…")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        for widget in self.inputs:
            widget.configure(state="disabled")
        threading.Thread(target=self.read_worker, args=(self.process,), daemon=True).start()

    def read_worker(self, process):
        for line in process.stdout:
            self.events.put(("log", line))
        process.stdout.close()
        self.events.put(("done", process.wait()))

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert("end", value)
                    self.log.see("end")
                    self.log.configure(state="disabled")
                    match = re.search(r"\[(\d+)/(\d+)\].*(?:บันทึก|มีไฟล์แล้ว)", value)
                    if match:
                        self.finished_pages.add(int(match[1]))
                        total = int(match[2])
                        self.progress.configure(maximum=total, value=len(self.finished_pages))
                        self.status.set(f"ดาวน์โหลดแล้ว {len(self.finished_pages)} / {total} ภาพ (รวมไฟล์เดิม)")
                else:
                    self.process = None
                    self.start_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                    for widget in self.inputs:
                        widget.configure(state="normal")
                    self.status.set("หยุดแล้ว — กดเริ่มเพื่อทำงานต่อได้" if self.stopping else "เสร็จสิ้น" if value == 0 else "เกิดข้อผิดพลาด — ดูรายละเอียดด้านล่าง")
                    if value == 0 and not self.stopping and self.on_completed:
                        self.on_completed()
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def stop(self):
        if self.process and self.process.poll() is None:
            self.stopping = True
            self.status.set("กำลังหยุด…")
            self.stop_button.configure(state="disabled")
            self.process.terminate()

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    if "--worker" in sys.argv:
        sys.argv.remove("--worker")
        # PyInstaller's windowed executable has no default standard streams.
        if sys.stdout is None:
            sys.stdout = open(1, "w", encoding="utf-8", buffering=1, closefd=False)
        if sys.stderr is None:
            sys.stderr = open(2, "w", encoding="utf-8", buffering=1, closefd=False)
        from scraper import main
        raise SystemExit(main())
    root = tk.Tk()
    GalleryApp(root)
    root.mainloop()
