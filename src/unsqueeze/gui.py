"""Unsqueeze desktop app (CustomTkinter: modern widgets, dark/light mode)."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
from importlib import resources
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

from . import __version__
from .core import run_all
from .discover import find_memory_cards
from .settings import Settings, gui_state_path, load_config, save_toml
from .tools import doctor

# ---------------------------------------------------------------- palette
# (light, dark) pairs. CustomTkinter switches automatically.
BG = ("#F3F5FA", "#0E1120")
SIDEBAR = ("#E8ECF5", "#141931")
CARD = ("#FFFFFF", "#1A2038")
FIELD = ("#F6F8FC", "#11162B")
BORDER = ("#D8DDEA", "#2A3254")
TEXT = ("#111827", "#E8ECF8")
MUTED = ("#6B7280", "#8D96B8")
ACCENT = ("#2563EB", "#3B82F6")
ACCENT_HOVER = ("#1D4ED8", "#2563EB")
DANGER = ("#DC2626", "#EF4444")
SUCCESS = ("#059669", "#34D399")

FACTORS = ["1.25", "1.33", "1.5", "1.55", "1.6", "1.8", "2.0"]
DETECT_LABELS = {
    "Every file": "all",
    "3:2 / open gate only": "aspect",
    "Camera flag only": "flag",
    "Flag or 3:2": "flag-or-aspect",
}
DETECT_BY_MODE = {v: k for k, v in DETECT_LABELS.items()}

# Fields remembered between sessions. The API key is deliberately not stored.
REMEMBER = [
    "inputs", "output", "factor", "detect", "aspects", "model", "video_method",
    "raw", "unmatched", "upload", "immich_url", "album", "delete_after_upload",
]


def _asset(name: str) -> Path:
    return Path(str(resources.files("unsqueeze") / "assets" / name))


def _mono() -> str:
    if sys.platform == "win32":
        return "Consolas"
    if sys.platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


def _open_folder(path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError as e:
        messagebox.showerror("Unsqueeze", f"Couldn't open the folder:\n{e}")


def _load_settings() -> Settings:
    values: dict = {}
    for path in (None, gui_state_path()):
        try:
            if path is None or path.exists():
                values.update(load_config(path))
        except Exception:
            pass
    try:
        s = Settings(**values)
        s.validate()
        return s
    except Exception:
        return Settings()


class Card(ctk.CTkFrame):
    """A rounded panel with a title."""

    def __init__(self, master, title: str, subtitle: str = "", **kw) -> None:
        super().__init__(master, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER, **kw)
        self.columnconfigure(1, weight=1)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=3, sticky="ew", padx=18, pady=(14, 8))
        head.columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text=title, text_color=TEXT,
                     font=ctk.CTkFont(size=15, weight="bold")).grid(row=0, column=0, sticky="w")
        if subtitle:
            ctk.CTkLabel(head, text=subtitle, text_color=MUTED,
                         font=ctk.CTkFont(size=12)).grid(row=1, column=0, sticky="w")
        self.head = head


class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__(fg_color=BG)
        self.title("Unsqueeze")
        self.geometry("1080x760")
        self.minsize(940, 680)
        self._set_icon()

        self.s = _load_settings()
        self.messages: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.last_output: Path | None = None

        self.f_body = ctk.CTkFont(size=13)
        self.f_small = ctk.CTkFont(size=12)
        self.f_label = ctk.CTkFont(size=11, weight="bold")

        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_main()
        self._sync_upload_state()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._drain)

    # -------------------------------------------------------------- helpers
    def _set_icon(self) -> None:
        try:
            if sys.platform == "win32":
                # Own taskbar group + icon instead of the generic Python one.
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Unsqueeze.App")
                self.iconbitmap(str(_asset("icon.ico")))
            else:
                from tkinter import PhotoImage

                self._icon_photo = PhotoImage(file=str(_asset("icon.png")))
                self.iconphoto(True, self._icon_photo)
        except Exception:
            pass

    def _entry(self, master, value: str = "", placeholder: str = "", **kw) -> ctk.CTkEntry:
        e = ctk.CTkEntry(master, placeholder_text=placeholder, fg_color=FIELD, border_color=BORDER,
                         text_color=TEXT, height=36, corner_radius=8, font=self.f_body, **kw)
        if value:
            e.insert(0, value)
        return e

    def _ghost_button(self, master, text: str, command, width: int = 96) -> ctk.CTkButton:
        return ctk.CTkButton(master, text=text, command=command, width=width, height=36, corner_radius=8,
                             fg_color="transparent", border_width=1, border_color=BORDER,
                             text_color=TEXT, hover_color=BORDER, font=self.f_body)

    def _switch(self, master, text: str, value: bool) -> tuple[ctk.CTkSwitch, ctk.BooleanVar]:
        var = ctk.BooleanVar(value=value)
        sw = ctk.CTkSwitch(master, text=text, variable=var, onvalue=True, offvalue=False,
                           progress_color=ACCENT, text_color=TEXT, font=self.f_body)
        return sw, var

    def _section(self, master, text: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(master, text=text.upper(), text_color=MUTED, font=self.f_label)

    # -------------------------------------------------------------- sidebar
    def _build_sidebar(self) -> None:
        sb = ctk.CTkFrame(self, fg_color=SIDEBAR, corner_radius=0, width=250)
        sb.grid(row=0, column=0, sticky="nsw")
        sb.grid_propagate(False)
        sb.columnconfigure(0, weight=1)

        brand = ctk.CTkFrame(sb, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=22, pady=(26, 30))
        try:
            img = Image.open(_asset("icon.png"))
            self._logo = ctk.CTkImage(light_image=img, dark_image=img, size=(46, 46))
            ctk.CTkLabel(brand, image=self._logo, text="").grid(row=0, column=0, rowspan=2, padx=(0, 12))
        except Exception:
            pass
        ctk.CTkLabel(brand, text="Unsqueeze", text_color=TEXT,
                     font=ctk.CTkFont(size=22, weight="bold")).grid(row=0, column=1, sticky="sw")
        ctk.CTkLabel(brand, text="Anamorphic desqueeze", text_color=MUTED,
                     font=self.f_small).grid(row=1, column=1, sticky="nw")

        self._section(sb, "Squeeze factor").grid(row=1, column=0, sticky="w", padx=24)
        self.factor_var = ctk.StringVar(value=self.s.factor)
        self.factor_big = ctk.CTkLabel(sb, text="", text_color=ACCENT,
                                       font=ctk.CTkFont(size=40, weight="bold"))
        self.factor_big.grid(row=2, column=0, sticky="w", padx=22, pady=(0, 4))
        ctk.CTkComboBox(sb, values=FACTORS, variable=self.factor_var, height=36, corner_radius=8,
                        fg_color=FIELD, border_color=BORDER, button_color=BORDER,
                        button_hover_color=ACCENT, text_color=TEXT, font=self.f_body,
                        command=lambda _v: self._update_factor_label()).grid(
            row=3, column=0, sticky="ew", padx=22)
        self.factor_var.trace_add("write", lambda *_: self._update_factor_label())
        self._update_factor_label()

        self._section(sb, "Which files").grid(row=4, column=0, sticky="w", padx=24, pady=(22, 4))
        self.detect_var = ctk.StringVar(value=DETECT_BY_MODE.get(self.s.detect, "Every file"))
        ctk.CTkOptionMenu(sb, values=list(DETECT_LABELS), variable=self.detect_var, height=36,
                          corner_radius=8, fg_color=FIELD, button_color=BORDER, button_hover_color=ACCENT,
                          text_color=TEXT, font=self.f_body, dropdown_font=self.f_body).grid(
            row=5, column=0, sticky="ew", padx=22)
        ctk.CTkLabel(sb, text="Use 3:2 or a flag if you mix\nanamorphic and normal lenses.",
                     text_color=MUTED, font=self.f_small, justify="left").grid(
            row=6, column=0, sticky="w", padx=24, pady=(6, 0))

        sb.rowconfigure(7, weight=1)

        self._ghost_button(sb, "Check tools", self._check_tools).grid(
            row=8, column=0, sticky="ew", padx=22, pady=(0, 10))
        self._section(sb, "Appearance").grid(row=9, column=0, sticky="w", padx=24, pady=(4, 4))
        mode = ctk.CTkSegmentedButton(sb, values=["System", "Light", "Dark"], height=32,
                                      selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
                                      command=ctk.set_appearance_mode, font=self.f_small)
        mode.grid(row=10, column=0, sticky="ew", padx=22)
        mode.set("System")
        ctk.CTkLabel(sb, text=f"v{__version__}", text_color=MUTED, font=self.f_small).grid(
            row=11, column=0, sticky="w", padx=24, pady=(12, 18))

    def _update_factor_label(self) -> None:
        text = self.factor_var.get().strip().rstrip("xX") or "?"
        self.factor_big.configure(text=f"{text}×")

    # ----------------------------------------------------------------- main
    def _build_main(self) -> None:
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew", padx=24, pady=22)
        main.columnconfigure((0, 1), weight=1, uniform="cols")
        main.rowconfigure(3, weight=1)

        # Source and output
        io = Card(main, "Files", "Leave the source empty to use the inserted memory card")
        io.grid(row=0, column=0, columnspan=2, sticky="ew")
        ctk.CTkLabel(io, text="Source", text_color=MUTED, font=self.f_body, width=64, anchor="w").grid(
            row=1, column=0, padx=(18, 8), pady=(0, 8), sticky="w")
        self.input_entry = self._entry(io, self.s.inputs[0] if self.s.inputs else "", "Auto-detect SD card")
        self.input_entry.grid(row=1, column=1, sticky="ew", pady=(0, 8))
        src_btns = ctk.CTkFrame(io, fg_color="transparent")
        src_btns.grid(row=1, column=2, padx=(8, 18), pady=(0, 8))
        self._ghost_button(src_btns, "Browse", self._pick_input).pack(side="left")
        self._ghost_button(src_btns, "Find card", self._find_card).pack(side="left", padx=(8, 0))

        ctk.CTkLabel(io, text="Output", text_color=MUTED, font=self.f_body, width=64, anchor="w").grid(
            row=2, column=0, padx=(18, 8), pady=(0, 16), sticky="w")
        self.output_entry = self._entry(io, str(self.s.output_dir))
        self.output_entry.grid(row=2, column=1, sticky="ew", pady=(0, 16))
        out_btns = ctk.CTkFrame(io, fg_color="transparent")
        out_btns.grid(row=2, column=2, padx=(8, 18), pady=(0, 16), sticky="w")
        self._ghost_button(out_btns, "Browse", self._pick_output).pack(side="left")
        self._ghost_button(out_btns, "Open", lambda: _open_folder(self._output_path())).pack(
            side="left", padx=(8, 0))

        # Options
        opt = Card(main, "Options")
        opt.grid(row=1, column=0, sticky="nsew", pady=16, padx=(0, 8))
        self.sw_reencode, self.reencode_var = self._switch(
            opt, "Re-encode video to square pixels", self.s.video_method == "reencode")
        self.sw_reencode.grid(row=1, column=0, columnspan=3, sticky="w", padx=18, pady=4)
        ctk.CTkLabel(opt, text="Off = lossless and instant (recommended)", text_color=MUTED,
                     font=self.f_small).grid(row=2, column=0, columnspan=3, sticky="w", padx=62, pady=(0, 6))
        self.sw_raw, self.raw_var = self._switch(opt, "Copy RAW files (.RW2) untouched", self.s.raw == "copy")
        self.sw_raw.grid(row=3, column=0, columnspan=3, sticky="w", padx=18, pady=4)
        self.sw_unmatched, self.unmatched_var = self._switch(
            opt, "Copy files that don't need desqueezing", self.s.unmatched == "copy")
        self.sw_unmatched.grid(row=4, column=0, columnspan=3, sticky="w", padx=18, pady=4)

        filt = ctk.CTkFrame(opt, fg_color="transparent")
        filt.grid(row=5, column=0, columnspan=3, sticky="ew", padx=18, pady=(10, 16))
        filt.columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(filt, text="Camera model", text_color=MUTED, font=self.f_small).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(filt, text="Anamorphic aspect", text_color=MUTED, font=self.f_small).grid(
            row=0, column=1, sticky="w", padx=(10, 0))
        self.model_entry = self._entry(filt, self.s.model, "Any (e.g. DC-S9)")
        self.model_entry.grid(row=1, column=0, sticky="ew")
        self.aspect_entry = self._entry(filt, ", ".join(self.s.aspects), "3:2")
        self.aspect_entry.grid(row=1, column=1, sticky="ew", padx=(10, 0))

        # Immich
        im = Card(main, "Immich")
        im.grid(row=1, column=1, sticky="nsew", pady=16, padx=(8, 0))
        self.upload_var = ctk.BooleanVar(value=self.s.upload)
        ctk.CTkSwitch(im.head, text="Upload", variable=self.upload_var, onvalue=True, offvalue=False,
                      progress_color=ACCENT, text_color=TEXT, font=self.f_body,
                      command=self._sync_upload_state).grid(row=0, column=1, rowspan=2, sticky="e")
        rows = [
            ("Server", self.s.immich_url or os.environ.get("IMMICH_INSTANCE_URL", ""), "http://192.168.1.10:2283", {}),
            ("API key", self.s.immich_api_key, "Uses IMMICH_API_KEY if empty", {"show": "•"}),
            ("Album", self.s.album, "Optional", {}),
        ]
        self.immich_entries = []
        for i, (label, value, ph, kw) in enumerate(rows, start=1):
            ctk.CTkLabel(im, text=label, text_color=MUTED, font=self.f_body, width=64, anchor="w").grid(
                row=i, column=0, padx=(18, 8), pady=4, sticky="w")
            e = self._entry(im, value, ph, **kw)
            e.grid(row=i, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=4)
            self.immich_entries.append(e)
        self.url_entry, self.key_entry, self.album_entry = self.immich_entries
        self.delete_var = ctk.BooleanVar(value=self.s.delete_after_upload)
        self.delete_cb = ctk.CTkCheckBox(im, text="Delete local copies after upload", variable=self.delete_var,
                                         onvalue=True, offvalue=False, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                         text_color=TEXT, font=self.f_body, corner_radius=6)
        self.delete_cb.grid(row=4, column=0, columnspan=3, sticky="w", padx=18, pady=(8, 16))

        # Action bar
        bar = ctk.CTkFrame(main, fg_color="transparent")
        bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        bar.columnconfigure(3, weight=1)
        self.run_btn = ctk.CTkButton(bar, text="Unsqueeze", command=lambda: self._start(False), width=170,
                                     height=46, corner_radius=12, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                     font=ctk.CTkFont(size=15, weight="bold"))
        self.run_btn.grid(row=0, column=0, rowspan=2)
        self.dry_btn = self._ghost_button(bar, "Preview", lambda: self._start(True), width=100)
        self.dry_btn.configure(height=46, corner_radius=12)
        self.dry_btn.grid(row=0, column=1, rowspan=2, padx=(10, 0))
        self.stop_btn = ctk.CTkButton(bar, text="Stop", command=self.cancel.set, width=80, height=46,
                                      corner_radius=12, fg_color="transparent", border_width=1,
                                      border_color=BORDER, text_color=DANGER, hover_color=BORDER,
                                      font=self.f_body, state="disabled")
        self.stop_btn.grid(row=0, column=2, rowspan=2, padx=(10, 0))
        self.status = ctk.CTkLabel(bar, text="Ready", text_color=MUTED, font=self.f_body, anchor="w")
        self.status.grid(row=0, column=3, sticky="sw", padx=(20, 0))
        self.progress = ctk.CTkProgressBar(bar, height=8, corner_radius=4, progress_color=ACCENT,
                                           fg_color=BORDER)
        self.progress.grid(row=1, column=3, sticky="ew", padx=(20, 0), pady=(6, 0))
        self.progress.set(0)
        self.open_btn = ctk.CTkButton(bar, text="Open folder", width=110, height=34, corner_radius=8,
                                      fg_color="transparent", border_width=1, border_color=SUCCESS,
                                      text_color=SUCCESS, hover_color=BORDER, font=self.f_body,
                                      command=lambda: self.last_output and _open_folder(self.last_output))

        # Log
        self.log = ctk.CTkTextbox(main, fg_color=CARD, border_width=1, border_color=BORDER, corner_radius=14,
                                  text_color=TEXT, font=ctk.CTkFont(family=_mono(), size=12), wrap="none")
        self.log.grid(row=3, column=0, columnspan=2, sticky="nsew")
        self.log.configure(state="disabled")
        self._log("Ready. Insert a memory card or choose a folder, then press Unsqueeze.")

    # -------------------------------------------------------------- actions
    def _sync_upload_state(self) -> None:
        state = "normal" if self.upload_var.get() else "disabled"
        for w in (*self.immich_entries, self.delete_cb):
            w.configure(state=state)

    def _output_path(self) -> Path:
        text = self.output_entry.get().strip()
        return Path(text).expanduser() if text else Settings().output_dir

    def _set_entry(self, entry: ctk.CTkEntry, value: str) -> None:
        entry.delete(0, "end")
        entry.insert(0, value)

    def _pick_input(self) -> None:
        d = filedialog.askdirectory(title="Choose a folder with anamorphic footage")
        if d:
            self._set_entry(self.input_entry, d)

    def _pick_output(self) -> None:
        d = filedialog.askdirectory(title="Choose the output folder")
        if d:
            self._set_entry(self.output_entry, d)

    def _find_card(self) -> None:
        cards = find_memory_cards()
        if cards:
            self._set_entry(self.input_entry, str(cards[0]))
            self._log(f"Memory card found: {cards[0]}")
        else:
            messagebox.showinfo("Unsqueeze", "No memory card with a DCIM folder was found.")

    def _check_tools(self) -> None:
        self._log(doctor())

    def _collect(self, dry: bool) -> Settings:
        s = Settings(**dict(self.s.__dict__))
        src = self.input_entry.get().strip()
        s.inputs = [src] if src else []
        s.output = self.output_entry.get().strip()
        s.factor = self.factor_var.get().strip()
        s.detect = DETECT_LABELS.get(self.detect_var.get(), "all")
        s.aspects = [a.strip() for a in self.aspect_entry.get().split(",") if a.strip()] or ["3:2"]
        s.model = self.model_entry.get().strip()
        s.video_method = "reencode" if self.reencode_var.get() else "remux"
        s.raw = "copy" if self.raw_var.get() else "skip"
        s.unmatched = "copy" if self.unmatched_var.get() else "skip"
        s.upload = bool(self.upload_var.get())
        s.immich_url = self.url_entry.get().strip()
        s.immich_api_key = self.key_entry.get().strip()
        s.album = self.album_entry.get().strip()
        s.delete_after_upload = bool(self.delete_var.get())
        s.dry_run = dry
        s.validate()
        return s

    def _remember(self, s: Settings) -> None:
        try:
            save_toml({k: getattr(s, k) for k in REMEMBER}, gui_state_path())
        except OSError:
            pass

    def _start(self, dry: bool) -> None:
        if self.worker and self.worker.is_alive():
            return
        try:
            settings = self._collect(dry)
        except ValueError as e:
            messagebox.showerror("Unsqueeze", str(e))
            return
        self._remember(settings)
        self.cancel.clear()
        self.progress.set(0)
        self.open_btn.grid_forget()
        self.status.configure(text="Previewing…" if dry else "Working…", text_color=MUTED)
        self._set_running(True)
        self._log("")

        def target() -> None:
            try:
                report = run_all(
                    settings,
                    log=lambda m: self.messages.put(("log", m)),
                    cancel=self.cancel,
                    progress=lambda d, t: self.messages.put(("progress", (d, t))),
                )
                self.messages.put(("done", (settings, report)))
            except Exception as e:
                self.messages.put(("error", str(e)))
            finally:
                self.messages.put(("finished", None))

        self.worker = threading.Thread(target=target, daemon=True)
        self.worker.start()

    def _set_running(self, running: bool) -> None:
        self.run_btn.configure(state="disabled" if running else "normal")
        self.dry_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")

    def _drain(self) -> None:
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "log":
                    self._log(payload)
                elif kind == "progress":
                    done, total = payload
                    self.progress.set(done / max(total, 1))
                    self.status.configure(text=f"Processing {done} of {total}")
                elif kind == "done":
                    settings, report = payload
                    if settings.dry_run:
                        self.status.configure(text="Preview finished. Nothing was changed.", text_color=MUTED)
                    else:
                        failed = bool(report.failed) or report.uploaded is False
                        self.status.configure(text=report.summary().capitalize(),
                                              text_color=DANGER if failed else SUCCESS)
                        self.progress.set(1)
                        if report.outputs and not settings.delete_after_upload:
                            self.last_output = settings.output_dir
                            self.open_btn.grid(row=0, column=4, rowspan=2, padx=(14, 0))
                elif kind == "error":
                    self._log(f"Error: {payload}")
                    self.status.configure(text=payload.splitlines()[0][:90], text_color=DANGER)
                elif kind == "finished":
                    self._set_running(False)
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def _log(self, msg: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("Unsqueeze", "A job is still running. Stop it and quit?"):
                return
            self.cancel.set()
        self.destroy()


def main() -> None:
    ctk.set_appearance_mode("System")
    ctk.set_default_color_theme("blue")
    App().mainloop()


if __name__ == "__main__":
    main()
