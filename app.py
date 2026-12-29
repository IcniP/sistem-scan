"""Smart Scan & Document Classifier (Ultra-Lightweight Desktop App for 4 GB RAM).

Features:
- Fujitsu SP-1425 support via NAPS2 Console (TWAIN/WIA, ADF Simplex/Duplex & Flatbed)
- File import (PDF/Images) for testing or existing scans
- 2 Modes: Guided (Step-by-Step) and Auto-Classify (Batch OCR + Keyword Scoring)
- '+ Add' custom document type & manual type override anytime
- Interactive PDF Preview (navigate, rotate, delete page, append page)
- Manual Directory Selector with 'Stay' checkbox:
    * Stay checked   -> directory is pinned and remembered for future saves
    * Stay unchecked -> one-time directory; reverts to last used/stayed directory after save
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import ImageTk

from core.classifier import LocalDocumentClassifier
from core.config_manager import ConfigManager
from core.pdf_engine import (
    DocumentGroup,
    build_pdf_from_group,
    render_page_for_preview,
    resolve_output_path,
)
from core.scanner import (
    find_naps2_console,
    import_files_as_pages,
    list_scanner_devices,
    scan_pages_with_naps2,
)


class AddCategoryDialog(tk.Toplevel):
    """Modal dialog to add a new custom document type (+ optional OCR keywords)."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.title("Tambah Tipe Dokumen Baru")
        self.geometry("420x210")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.result: tuple[str, list[str]] | None = None

        frm = ttk.Frame(self, padding=14)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="Nama Tipe Dokumen (misal: Surat Kuasa, BPJS, SIM):").pack(anchor="w")
        self.name_var = tk.StringVar()
        ent_name = ttk.Entry(frm, textvariable=self.name_var, width=48)
        ent_name.pack(fill="x", pady=(4, 10))
        ent_name.focus_set()

        ttk.Label(
            frm,
            text="Kata Kunci Auto-Klasifikasi (opsional, pisahkan koma):",
        ).pack(anchor="w")
        self.kw_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.kw_var, width=48).pack(fill="x", pady=(4, 4))
        ttk.Label(
            frm,
            text="Contoh: surat kuasa, memberi kuasa, penerima kuasa",
            foreground="#666666",
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(0, 12))

        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="Batal", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Simpan Tipe", command=self._on_ok).pack(side="right")

        self.bind("<Return>", lambda _e: self._on_ok())
        self.bind("<Escape>", lambda _e: self.destroy())

    def _on_ok(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Perhatian", "Nama tipe dokumen wajib diisi.", parent=self)
            return
        kws = [k.strip() for k in self.kw_var.get().split(",") if k.strip()]
        self.result = (name, kws)
        self.destroy()


class SmartScanApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Smart Scan & Klasifikasi Dokumen — Fujitsu SP-1425 Edition")
        self.geometry("1220x740")
        self.minsize(1040, 640)

        self.cfg = ConfigManager()
        self.classifier = LocalDocumentClassifier()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="smartscan_"))

        # App state
        self.groups: list[DocumentGroup] = []
        self.selected_group_idx: int = -1
        self.selected_page_idx: int = 0
        self._group_counter: int = 0
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._busy: bool = False

        # Directory Stay state:
        # `last_stayed_dir` = persistent folder remembered across saves.
        # `active_dir_var`  = currently displayed folder (can be a one-time override when Stay is OFF).
        self.last_stayed_dir: str = self.cfg.get_stay_dir()
        self.active_dir_var = tk.StringVar(value=self.last_stayed_dir)
        self.stay_var = tk.BooleanVar(value=self.cfg.is_stay_enabled())
        self.subfolder_var = tk.BooleanVar(value=self.cfg.get_create_person_subfolder())

        # Scan / workflow variables
        self.mode_var = tk.StringVar(value="guided")  # guided | auto
        self.first_page_only_var = tk.BooleanVar(
            value=bool(self.cfg.data.get("classify_first_page_only", True))
        )
        self.person_var = tk.StringVar(value="")
        cats = self.cfg.get_category_names()
        self.active_type_var = tk.StringVar(value=cats[0] if cats else "Lainnya")

        sc = self.cfg.data["scanner"]
        self.driver_var = tk.StringVar(value=sc.get("driver", "twain"))
        self.device_var = tk.StringVar(value=sc.get("device_name", "PaperStream IP SP-1425"))
        self.source_var = tk.StringVar(value=sc.get("source", "feeder"))
        self.dpi_var = tk.IntVar(value=int(sc.get("dpi", 200)))
        self.bitdepth_var = tk.StringVar(value=sc.get("bitdepth", "color"))

        # Right-panel edit variables for currently selected group
        self.edit_type_var = tk.StringVar(value="")
        self.edit_person_var = tk.StringVar(value="")
        self.edit_filename_var = tk.StringVar(value="")
        self.page_size_var = tk.StringVar(value=self.cfg.data["pdf"].get("page_size", "Asli"))
        self.max_kb_var = tk.StringVar(value="Tanpa Batas")
        self.status_var = tk.StringVar(value="Siap. Pilih Mode Terpandu atau Mode Otomatis.")

        self._configure_styles()
        self._build_ui()
        self._update_stay_hint()
        self._refresh_scanner_status()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Accent.TButton", font=("Segoe UI", 9, "bold"))
        style.configure("Header.TLabel", font=("Segoe UI", 10, "bold"))
        style.configure("Muted.TLabel", foreground="#555555", font=("Segoe UI", 8))

    def _build_ui(self) -> None:
        # 1. TOP BAR: Scanner & Mode
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")

        # Mode selector
        mode_frame = ttk.LabelFrame(top, text="Mode Kerja", padding=(8, 4))
        mode_frame.pack(side="left", fill="y", padx=(0, 8))
        ttk.Radiobutton(
            mode_frame,
            text="Terpandu (Set Tipe → Scan → Lanjut)",
            variable=self.mode_var,
            value="guided",
            command=self._on_mode_changed,
        ).pack(anchor="w")
        ttk.Radiobutton(
            mode_frame,
            text="Otomatis (Batch Scan + OCR Klasifikasi)",
            variable=self.mode_var,
            value="auto",
            command=self._on_mode_changed,
        ).pack(anchor="w")
        ttk.Checkbutton(
            mode_frame,
            text="Klasifikasi dari Halaman 1 saja (berkas tersusun)",
            variable=self.first_page_only_var,
            command=self._on_first_page_only_toggled,
        ).pack(anchor="w", padx=(16, 0), pady=(2, 0))

        # Fujitsu SP-1425 Scanner Settings
        scan_frame = ttk.LabelFrame(top, text="Scanner (Fujitsu SP-1425 / TWAIN)", padding=(8, 4))
        scan_frame.pack(side="left", fill="both", expand=True)

        row1 = ttk.Frame(scan_frame)
        row1.pack(fill="x", pady=(0, 4))
        ttk.Label(row1, text="Device:").pack(side="left")
        self.cmb_device = ttk.Combobox(row1, textvariable=self.device_var, width=28)
        self.cmb_device.pack(side="left", padx=(4, 6))
        ttk.Button(row1, text="Deteksi", width=8, command=self._detect_scanners).pack(side="left", padx=(0, 10))

        ttk.Label(row1, text="Sumber:").pack(side="left")
        self.cmb_source = ttk.Combobox(
            row1,
            textvariable=self.source_var,
            values=["feeder", "duplex", "glass"],
            state="readonly",
            width=9,
        )
        self.cmb_source.pack(side="left", padx=(4, 10))

        ttk.Label(row1, text="DPI:").pack(side="left")
        ttk.Combobox(
            row1,
            textvariable=self.dpi_var,
            values=[150, 200, 300],
            state="readonly",
            width=5,
        ).pack(side="left", padx=(4, 10))

        ttk.Label(row1, text="Warna:").pack(side="left")
        ttk.Combobox(
            row1,
            textvariable=self.bitdepth_var,
            values=["color", "gray", "bw"],
            state="readonly",
            width=6,
        ).pack(side="left", padx=(4, 0))

        # 2. ACTION BAR: Person, Document Type (+ Add), Scan, Import, Next Type
        act = ttk.LabelFrame(self, text="Input Scan & Tipe Dokumen", padding=(10, 6))
        act.pack(fill="x", padx=10, pady=(0, 6))

        ttk.Label(act, text="Nama Orang:").pack(side="left")
        ttk.Entry(act, textvariable=self.person_var, width=22).pack(side="left", padx=(4, 12))

        ttk.Label(act, text="Tipe Dokumen:").pack(side="left")
        self.cmb_active_type = ttk.Combobox(
            act,
            textvariable=self.active_type_var,
            values=self.cfg.get_category_names(),
            state="readonly",
            width=18,
        )
        self.cmb_active_type.pack(side="left", padx=(4, 4))
        ttk.Button(act, text="+ Add", width=7, command=self._add_category_dialog).pack(
            side="left", padx=(0, 12)
        )

        self.btn_scan = ttk.Button(
            act,
            text="Scan (SP-1425)",
            style="Accent.TButton",
            command=self._start_scan,
        )
        self.btn_scan.pack(side="left", padx=(0, 6))

        self.btn_import = ttk.Button(
            act,
            text="Import File (PDF/Gambar)",
            command=self._start_import,
        )
        self.btn_import.pack(side="left", padx=(0, 6))

        self.btn_next_type = ttk.Button(
            act,
            text="Lanjut Tipe Berikutnya →",
            command=self._next_document_type,
        )
        self.btn_next_type.pack(side="left", padx=(0, 6))

        # 3. MAIN 3-COLUMN WORKSPACE
        main_pane = ttk.PanedWindow(self, orient="horizontal")
        main_pane.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        # --- LEFT: Document List ---
        left_frame = ttk.LabelFrame(main_pane, text="Daftar Dokumen", padding=6)
        main_pane.add(left_frame, weight=2)

        cols = ("orang", "tipe", "hal")
        self.tree = ttk.Treeview(left_frame, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("orang", text="Nama Orang")
        self.tree.heading("tipe", text="Tipe Dokumen")
        self.tree.heading("hal", text="Hal")
        self.tree.column("orang", width=110, anchor="w")
        self.tree.column("tipe", width=110, anchor="w")
        self.tree.column("hal", width=38, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select_group)

        left_btns = ttk.Frame(left_frame)
        left_btns.pack(fill="x", pady=(6, 0))
        ttk.Button(left_btns, text="+ Manual", width=10, command=self._add_manual_group).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left_btns, text="Hapus", width=8, command=self._delete_selected_group).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left_btns, text="Bersihkan", width=9, command=self._clear_all_groups).pack(
            side="right"
        )

        # --- CENTER: PDF Preview ---
        center_frame = ttk.LabelFrame(main_pane, text="Preview PDF (Cek Sebelum Simpan)", padding=6)
        main_pane.add(center_frame, weight=5)

        self.preview_canvas = tk.Canvas(center_frame, bg="#2b2b2b", highlightthickness=0)
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._render_current_preview())

        pbar = ttk.Frame(center_frame)
        pbar.pack(fill="x", pady=(6, 0))
        ttk.Button(pbar, text="< Prev", width=7, command=self._prev_page).pack(side="left")
        self.lbl_page = ttk.Label(pbar, text="Hal 0 / 0", width=12, anchor="center")
        self.lbl_page.pack(side="left", padx=4)
        ttk.Button(pbar, text="Next >", width=7, command=self._next_page).pack(side="left", padx=(0, 10))

        ttk.Button(pbar, text="↻ Putar 90°", command=self._rotate_current_page).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(pbar, text="Hapus Hal", command=self._delete_current_page).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(
            pbar, text="+ Tambah Hal (File)", command=self._append_page_to_selected
        ).pack(side="right")

        # --- RIGHT: Metadata Override & Save Directory (with Stay) ---
        right_frame = ttk.Frame(main_pane, padding=(4, 0))
        main_pane.add(right_frame, weight=3)

        # Edit selected document panel
        edit_box = ttk.LabelFrame(right_frame, text="Edit Dokumen Terpilih", padding=8)
        edit_box.pack(fill="x", pady=(0, 8))

        ttk.Label(edit_box, text="Ganti Tipe Dokumen:").pack(anchor="w")
        type_row = ttk.Frame(edit_box)
        type_row.pack(fill="x", pady=(2, 6))
        self.cmb_edit_type = ttk.Combobox(
            type_row,
            textvariable=self.edit_type_var,
            values=self.cfg.get_category_names(),
            state="readonly",
        )
        self.cmb_edit_type.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.cmb_edit_type.bind("<<ComboboxSelected>>", self._apply_group_edits)
        ttk.Button(type_row, text="+ Add", width=6, command=self._add_category_dialog).pack(
            side="right"
        )

        ttk.Label(edit_box, text="Nama Orang:").pack(anchor="w")
        ent_ep = ttk.Entry(edit_box, textvariable=self.edit_person_var)
        ent_ep.pack(fill="x", pady=(2, 6))
        ent_ep.bind("<FocusOut>", self._apply_group_edits)
        ent_ep.bind("<Return>", self._apply_group_edits)

        ttk.Label(edit_box, text="Nama File PDF:").pack(anchor="w")
        ent_fn = ttk.Entry(edit_box, textvariable=self.edit_filename_var)
        ent_fn.pack(fill="x", pady=(2, 6))
        ent_fn.bind("<FocusOut>", self._apply_group_edits)
        ent_fn.bind("<Return>", self._apply_group_edits)

        pdf_opts = ttk.Frame(edit_box)
        pdf_opts.pack(fill="x", pady=(2, 0))
        ttk.Label(pdf_opts, text="Kertas:").pack(side="left")
        ttk.Combobox(
            pdf_opts,
            textvariable=self.page_size_var,
            values=["Asli", "A4", "F4", "Letter"],
            state="readonly",
            width=7,
        ).pack(side="left", padx=(4, 8))

        ttk.Label(pdf_opts, text="Max Ukuran:").pack(side="left")
        ttk.Combobox(
            pdf_opts,
            textvariable=self.max_kb_var,
            values=["Tanpa Batas", "300 KB", "500 KB", "1024 KB", "2048 KB"],
            state="readonly",
            width=11,
        ).pack(side="left", padx=(4, 0))

        # Directory selector with Stay checkbox
        dir_box = ttk.LabelFrame(right_frame, text="Folder Tujuan Penyimpanan", padding=8)
        dir_box.pack(fill="x", pady=(0, 8))

        dir_row = ttk.Frame(dir_box)
        dir_row.pack(fill="x", pady=(0, 6))
        ttk.Entry(dir_row, textvariable=self.active_dir_var, state="readonly").pack(
            side="left", fill="x", expand=True, padx=(0, 4)
        )
        ttk.Button(dir_row, text="Pilih Folder...", command=self._choose_directory).pack(side="right")

        ttk.Checkbutton(
            dir_box,
            text="Stay (Simpan di folder ini terus)",
            variable=self.stay_var,
            command=self._on_stay_toggled,
        ).pack(anchor="w")

        ttk.Checkbutton(
            dir_box,
            text="Buat subfolder per Nama Orang",
            variable=self.subfolder_var,
            command=lambda: self.cfg.set_create_person_subfolder(self.subfolder_var.get()),
        ).pack(anchor="w", pady=(2, 4))

        self.lbl_stay_hint = ttk.Label(dir_box, text="", style="Muted.TLabel", wraplength=290)
        self.lbl_stay_hint.pack(anchor="w")

        # Save buttons
        save_box = ttk.LabelFrame(right_frame, text="Simpan Hasil PDF", padding=8)
        save_box.pack(fill="x")

        ttk.Button(
            save_box,
            text="Simpan Dokumen Terpilih (PDF)",
            command=self._save_selected_group,
        ).pack(fill="x", pady=(0, 6))

        ttk.Button(
            save_box,
            text="Simpan Semua Dokumen (PDF)",
            style="Accent.TButton",
            command=self._save_all_groups,
        ).pack(fill="x")

        # 4. STATUS BAR
        sbar = ttk.Frame(self, padding=(10, 4))
        sbar.pack(fill="x", side="bottom")
        ttk.Label(sbar, textvariable=self.status_var).pack(side="left")

    # ------------------------------------------------------------------
    # Directory & Stay Logic
    # ------------------------------------------------------------------
    def _choose_directory(self) -> None:
        initial = self.active_dir_var.get()
        if not os.path.isdir(initial):
            initial = str(Path.home())
        chosen = filedialog.askdirectory(
            title="Pilih Folder Tujuan Penyimpanan PDF",
            initialdir=initial,
        )
        if not chosen:
            return
        norm = os.path.normpath(chosen)
        self.active_dir_var.set(norm)
        if self.stay_var.get():
            # Stay ON: lock & remember this folder permanently
            self.last_stayed_dir = norm
            self.cfg.set_stay_dir(norm)
        self._update_stay_hint()

    def _on_stay_toggled(self) -> None:
        stay_on = self.stay_var.get()
        self.cfg.set_stay_enabled(stay_on)
        if stay_on:
            # Pin whatever folder is currently active
            current = self.active_dir_var.get().strip()
            if current:
                self.last_stayed_dir = current
                self.cfg.set_stay_dir(current)
        self._update_stay_hint()

    def _update_stay_hint(self) -> None:
        if self.stay_var.get():
            self.lbl_stay_hint.config(
                text=f"Stay AKTIF: semua PDF akan terus disimpan ke folder ini."
            )
        else:
            cur = os.path.normpath(self.active_dir_var.get())
            last = os.path.normpath(self.last_stayed_dir)
            if cur != last:
                self.lbl_stay_hint.config(
                    text=f"Sekali pakai: setelah simpan akan otomatis kembali ke:\n{last}"
                )
            else:
                self.lbl_stay_hint.config(
                    text="Stay NONAKTIF: jika Anda pilih folder lain, hanya berlaku 1x simpan lalu kembali ke folder terakhir."
                )

    def _after_save_directory_behavior(self) -> None:
        """If Stay is OFF, revert active directory back to the last stayed directory."""
        if not self.stay_var.get():
            self.active_dir_var.set(self.last_stayed_dir)
            self._update_stay_hint()

    # ------------------------------------------------------------------
    # Categories (+ Add & Next Type)
    # ------------------------------------------------------------------
    def _refresh_category_dropdowns(self, select_name: str | None = None) -> None:
        names = self.cfg.get_category_names()
        self.cmb_active_type["values"] = names
        self.cmb_edit_type["values"] = names
        if select_name and select_name in names:
            self.active_type_var.set(select_name)

    def _add_category_dialog(self) -> None:
        dlg = AddCategoryDialog(self)
        self.wait_window(dlg)
        if not dlg.result:
            return
        name, kws = dlg.result
        try:
            added = self.cfg.add_category(name, kws)
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return
        self._refresh_category_dropdowns(select_name=added)
        if 0 <= self.selected_group_idx < len(self.groups):
            self.edit_type_var.set(added)
            self._apply_group_edits()
        self.status_var.set(f"Tipe dokumen '{added}' ditambahkan.")

    def _next_document_type(self) -> None:
        names = self.cfg.get_category_names()
        if not names:
            return
        cur = self.active_type_var.get()
        try:
            idx = names.index(cur)
            nxt = names[(idx + 1) % len(names)]
        except ValueError:
            nxt = names[0]
        self.active_type_var.set(nxt)
        self.status_var.set(f"Lanjut ke tipe dokumen: {nxt}")

    def _on_first_page_only_toggled(self) -> None:
        self.cfg.data["classify_first_page_only"] = bool(self.first_page_only_var.get())
        self.cfg.save()

    def _on_mode_changed(self) -> None:
        if self.mode_var.get() == "guided":
            self.btn_next_type.config(state="normal")
            self.status_var.set("Mode Terpandu aktif: pilih tipe dokumen → Scan → Lanjut tipe berikutnya.")
        else:
            self.btn_next_type.config(state="disabled")
            if self.first_page_only_var.get():
                self.status_var.set(
                    "Mode Otomatis (Halaman 1 saja): hanya OCR halaman pertama, sisa halaman otomatis ikut."
                )
            else:
                self.status_var.set(
                    "Mode Otomatis (Multi-berkas tersusun): tiap judul baru buat berkas baru, halaman lanjutan ikut sebelumnya."
                )

    # ------------------------------------------------------------------
    # Scanner & Import
    # ------------------------------------------------------------------
    def _refresh_scanner_status(self) -> None:
        naps2 = find_naps2_console(self.cfg.data["scanner"].get("naps2_path", ""))
        if naps2:
            self.status_var.set(f"Siap. NAPS2 terdeteksi ({Path(naps2).name}).")
        else:
            self.status_var.set(
                "NAPS2 belum terpasang (jalankan INSTALL_NAPS2.bat untuk Fujitsu SP-1425). "
                "Anda tetap bisa gunakan 'Import File'."
            )

    def _detect_scanners(self) -> None:
        self.status_var.set("Mendeteksi scanner TWAIN...")
        self.update_idletasks()
        devices = list_scanner_devices(
            driver=self.driver_var.get(),
            custom_naps2_path=self.cfg.data["scanner"].get("naps2_path", ""),
        )
        if not devices:
            messagebox.showinfo(
                "Deteksi Scanner",
                "Tidak ada scanner TWAIN yang terdeteksi.\n\n"
                "Pastikan:\n"
                "1. Fujitsu SP-1425 menyala & kabel USB terpasang.\n"
                "2. Driver PaperStream IP (TWAIN) sudah terinstall.\n"
                "3. NAPS2 sudah terinstall (bisa pakai INSTALL_NAPS2.bat).",
            )
            self.status_var.set("Scanner tidak terdeteksi.")
            return
        self.cmb_device["values"] = devices
        # Prefer SP-1425 if present
        preferred = next((d for d in devices if "1425" in d or "fujitsu" in d.lower()), devices[0])
        self.device_var.set(preferred)
        self.status_var.set(f"Scanner ditemukan: {preferred}")

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.btn_scan.config(state=state)
        self.btn_import.config(state=state)
        if msg:
            self.status_var.set(msg)

    def _start_scan(self) -> None:
        if self._busy:
            return
        # Save latest scanner settings
        self.cfg.data["scanner"]["device_name"] = self.device_var.get()
        self.cfg.data["scanner"]["source"] = self.source_var.get()
        self.cfg.data["scanner"]["dpi"] = int(self.dpi_var.get())
        self.cfg.data["scanner"]["bitdepth"] = self.bitdepth_var.get()
        self.cfg.save()

        self._set_busy(True, "Menjalankan scanner Fujitsu SP-1425...")

        def worker() -> None:
            try:
                pages = scan_pages_with_naps2(
                    output_dir=self.temp_dir,
                    driver=self.driver_var.get(),
                    device_name=self.device_var.get(),
                    source=self.source_var.get(),
                    dpi=int(self.dpi_var.get()),
                    bitdepth=self.bitdepth_var.get(),
                    custom_naps2_path=self.cfg.data["scanner"].get("naps2_path", ""),
                )
                self._process_incoming_pages(pages)
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_worker_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _start_import(self) -> None:
        if self._busy:
            return
        files = filedialog.askopenfilenames(
            title="Pilih File PDF atau Gambar Hasil Scan",
            filetypes=[
                ("PDF & Gambar", "*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp"),
                ("Semua File", "*.*"),
            ],
        )
        if not files:
            return

        self._set_busy(True, f"Mengimpor {len(files)} file...")

        def worker() -> None:
            try:
                pages = import_files_as_pages(files, self.temp_dir, dpi=int(self.dpi_var.get()))
                if not pages:
                    raise RuntimeError("Tidak ada halaman valid yang dapat dibaca.")
                self._process_incoming_pages(pages)
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_worker_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _process_incoming_pages(self, pages: list[Path]) -> None:
        mode = self.mode_var.get()
        person_input = self.person_var.get().strip()
        active_type = self.active_type_var.get().strip() or "Lainnya"

        if mode == "guided":
            # Guided mode: put all scanned pages into the active category & person
            self.after(
                0,
                lambda: self._add_guided_pages(pages, category=active_type, person=person_input),
            )
            return

        # Auto mode: lightweight OCR
        categories = self.cfg.get_categories()

        if self.first_page_only_var.get():
            # Fast mode: OCR ONLY page 1; all following pages in the ordered stack belong to it
            self.after(
                0,
                lambda tot=len(pages): self.status_var.set(
                    f"OCR Halaman 1 dari {tot} halaman (mode berkas tersusun)..."
                ),
            )
            res = self.classifier.classify_image(
                pages[0], categories=categories, fallback_person=person_input
            )
            detected_person = res.person_name or person_input
            self.after(
                0,
                lambda: self._add_first_page_classified_group(
                    pages=pages,
                    category=res.category,
                    person=detected_person,
                    ocr_preview=res.extracted_text[:300],
                ),
            )
            return

        # Multi-document ordered stack: classify each page; continuation pages (Lainnya)
        # automatically attach to the previous document group in order.
        classified_items: list[tuple[Path, str, str, str, bool]] = []
        last_person = person_input

        for i, page_path in enumerate(pages, start=1):
            self.after(
                0,
                lambda idx=i, tot=len(pages): self.status_var.set(
                    f"OCR & klasifikasi halaman {idx}/{tot}..."
                ),
            )
            res = self.classifier.classify_image(
                page_path, categories=categories, fallback_person=last_person
            )
            if res.person_name:
                last_person = res.person_name
            is_new_doc = res.score >= 2.0 and res.category != "Lainnya"
            classified_items.append(
                (page_path, res.category, res.person_name or last_person, res.extracted_text, is_new_doc)
            )

        self.after(0, lambda: self._add_auto_classified_pages(classified_items))

    def _add_first_page_classified_group(
        self,
        pages: list[Path],
        category: str,
        person: str,
        ocr_preview: str = "",
    ) -> None:
        self._group_counter += 1
        grp = DocumentGroup(
            doc_id=f"doc_{self._group_counter}",
            category=category,
            person_name=person.strip(),
            ocr_preview=ocr_preview,
        )
        for p in pages:
            grp.add_page(p)
        self.groups.append(grp)
        self.selected_group_idx = len(self.groups) - 1
        self.selected_page_idx = 0
        self._refresh_tree(select_idx=self.selected_group_idx)
        self._set_busy(
            False,
            f"Terklasifikasi dari Halaman 1 sebagai [{category}] ({len(pages)} hal). "
            "Cek Preview PDF sebelum menyimpan.",
        )

    def _add_guided_pages(self, pages: list[Path], category: str, person: str) -> None:
        # If the currently selected group matches the exact same person & category, append to it
        target_group: DocumentGroup | None = None
        if 0 <= self.selected_group_idx < len(self.groups):
            cur = self.groups[self.selected_group_idx]
            if cur.category == category and cur.person_name == person:
                target_group = cur

        if target_group is None:
            self._group_counter += 1
            target_group = DocumentGroup(
                doc_id=f"doc_{self._group_counter}",
                category=category,
                person_name=person,
            )
            self.groups.append(target_group)
            self.selected_group_idx = len(self.groups) - 1

        for p in pages:
            target_group.add_page(p)

        self.selected_page_idx = max(0, len(target_group.pages) - 1)
        self._refresh_tree(select_idx=self.selected_group_idx)
        self._set_busy(
            False,
            f"Berhasil menambahkan {len(pages)} halaman ke [{category}]. "
            "Cek preview lalu klik 'Lanjut Tipe Berikutnya' atau 'Simpan'.",
        )

    def _add_auto_classified_pages(self, items: list[tuple[Path, str, str, str, bool]]) -> None:
        # Ordered stack grouping: a page with a strong new header starts a new group;
        # continuation pages (is_new_doc=False) attach directly to the current group.
        created: list[DocumentGroup] = []
        current_group: DocumentGroup | None = None

        for page_path, cat, person, ocr_txt, is_new_doc in items:
            if current_group is None or is_new_doc:
                self._group_counter += 1
                current_group = DocumentGroup(
                    doc_id=f"doc_{self._group_counter}",
                    category=cat,
                    person_name=person.strip(),
                    ocr_preview=ocr_txt[:300],
                )
                created.append(current_group)
                self.groups.append(current_group)
            current_group.add_page(page_path)

        if self.groups:
            self.selected_group_idx = len(self.groups) - 1
            self.selected_page_idx = 0
        self._refresh_tree(select_idx=self.selected_group_idx)
        self._set_busy(
            False,
            f"Selesai mengklasifikasi {len(items)} halaman tersusun menjadi {len(created)} berkas. "
            "Silakan cek Preview PDF sebelum menyimpan.",
        )

    def _on_worker_error(self, message: str) -> None:
        self._set_busy(False, "Terjadi kendala saat scan/import.")
        messagebox.showerror("Gagal Scan / Import", message)

    # ------------------------------------------------------------------
    # Document List & Manual Edit
    # ------------------------------------------------------------------
    def _refresh_tree(self, select_idx: int = -1) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        for idx, grp in enumerate(self.groups):
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(grp.person_name or "-", grp.category, len(grp.pages)),
            )
        if 0 <= select_idx < len(self.groups):
            self.tree.selection_set(str(select_idx))
            self.tree.focus(str(select_idx))
            self.selected_group_idx = select_idx
            self._load_selected_group_fields()
        else:
            self.selected_group_idx = -1
            self._clear_preview_and_fields()

    def _on_select_group(self, _event: object = None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.groups):
            self.selected_group_idx = idx
            self.selected_page_idx = 0
            self._load_selected_group_fields()

    def _load_selected_group_fields(self) -> None:
        if not (0 <= self.selected_group_idx < len(self.groups)):
            self._clear_preview_and_fields()
            return
        grp = self.groups[self.selected_group_idx]
        self.edit_type_var.set(grp.category)
        self.edit_person_var.set(grp.person_name)
        self.edit_filename_var.set(grp.suggested_filename())
        self._render_current_preview()

    def _clear_preview_and_fields(self) -> None:
        self.edit_type_var.set("")
        self.edit_person_var.set("")
        self.edit_filename_var.set("")
        self.preview_canvas.delete("all")
        self.lbl_page.config(text="Hal 0 / 0")

    def _apply_group_edits(self, _event: object = None) -> None:
        if not (0 <= self.selected_group_idx < len(self.groups)):
            return
        grp = self.groups[self.selected_group_idx]
        old_suggested = grp.suggested_filename()

        new_cat = self.edit_type_var.get().strip()
        if new_cat:
            grp.category = new_cat
        grp.person_name = self.edit_person_var.get().strip()

        typed_fn = self.edit_filename_var.get().strip()
        if typed_fn and typed_fn != old_suggested:
            grp.custom_filename = typed_fn
        else:
            grp.custom_filename = ""
            self.edit_filename_var.set(grp.suggested_filename())

        self.tree.item(
            str(self.selected_group_idx),
            values=(grp.person_name or "-", grp.category, len(grp.pages)),
        )

    def _add_manual_group(self) -> None:
        """Create a new manual document group (helpful when two documents have similar types)."""
        self._group_counter += 1
        grp = DocumentGroup(
            doc_id=f"doc_{self._group_counter}",
            category=self.active_type_var.get() or "Lainnya",
            person_name=self.person_var.get().strip(),
        )
        self.groups.append(grp)
        self._refresh_tree(select_idx=len(self.groups) - 1)
        self.status_var.set("Kelompok dokumen manual dibuat. Klik Scan atau '+ Tambah Hal (File)'.")

    def _delete_selected_group(self) -> None:
        if not (0 <= self.selected_group_idx < len(self.groups)):
            return
        self.groups.pop(self.selected_group_idx)
        nxt = min(self.selected_group_idx, len(self.groups) - 1)
        self._refresh_tree(select_idx=nxt)

    def _clear_all_groups(self) -> None:
        if not self.groups:
            return
        if not messagebox.askyesno("Konfirmasi", "Hapus semua daftar dokumen yang belum disimpan?"):
            return
        self.groups.clear()
        self._refresh_tree(select_idx=-1)
        self.status_var.set("Daftar dokumen dibersihkan.")

    # ------------------------------------------------------------------
    # PDF Preview Controls
    # ------------------------------------------------------------------
    def _render_current_preview(self) -> None:
        self.preview_canvas.delete("all")
        if not (0 <= self.selected_group_idx < len(self.groups)):
            self.lbl_page.config(text="Hal 0 / 0")
            return
        grp = self.groups[self.selected_group_idx]
        if not grp.pages:
            self.lbl_page.config(text="Hal 0 / 0")
            self.preview_canvas.create_text(
                max(150, self.preview_canvas.winfo_width() // 2),
                max(100, self.preview_canvas.winfo_height() // 2),
                text="Belum ada halaman.\nKlik 'Scan' atau '+ Tambah Hal (File)'.",
                fill="#cccccc",
                font=("Segoe UI", 10),
                justify="center",
            )
            return

        if self.selected_page_idx >= len(grp.pages):
            self.selected_page_idx = len(grp.pages) - 1

        cw = max(300, self.preview_canvas.winfo_width() - 24)
        ch = max(360, self.preview_canvas.winfo_height() - 24)
        img = render_page_for_preview(
            grp.pages[self.selected_page_idx],
            rotation=grp.rotations[self.selected_page_idx],
            max_width=cw,
            max_height=ch,
        )
        self._preview_photo = ImageTk.PhotoImage(img)
        self.preview_canvas.create_image(
            self.preview_canvas.winfo_width() // 2,
            self.preview_canvas.winfo_height() // 2,
            image=self._preview_photo,
            anchor="center",
        )
        self.lbl_page.config(text=f"Hal {self.selected_page_idx + 1} / {len(grp.pages)}")

    def _prev_page(self) -> None:
        if self.selected_page_idx > 0:
            self.selected_page_idx -= 1
            self._render_current_preview()

    def _next_page(self) -> None:
        if 0 <= self.selected_group_idx < len(self.groups):
            grp = self.groups[self.selected_group_idx]
            if self.selected_page_idx < len(grp.pages) - 1:
                self.selected_page_idx += 1
                self._render_current_preview()

    def _rotate_current_page(self) -> None:
        if 0 <= self.selected_group_idx < len(self.groups):
            grp = self.groups[self.selected_group_idx]
            if grp.pages:
                grp.rotate_page(self.selected_page_idx, 90)
                self._render_current_preview()

    def _delete_current_page(self) -> None:
        if 0 <= self.selected_group_idx < len(self.groups):
            grp = self.groups[self.selected_group_idx]
            if grp.pages:
                grp.remove_page(self.selected_page_idx)
                self.selected_page_idx = max(0, min(self.selected_page_idx, len(grp.pages) - 1))
                self.tree.item(
                    str(self.selected_group_idx),
                    values=(grp.person_name or "-", grp.category, len(grp.pages)),
                )
                self._render_current_preview()

    def _append_page_to_selected(self) -> None:
        if not (0 <= self.selected_group_idx < len(self.groups)):
            messagebox.showinfo("Info", "Pilih atau buat kelompok dokumen di sebelah kiri dulu.")
            return
        files = filedialog.askopenfilenames(
            title="Tambah Halaman ke Dokumen Terpilih",
            filetypes=[("PDF & Gambar", "*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp")],
        )
        if not files:
            return
        pages = import_files_as_pages(files, self.temp_dir, dpi=int(self.dpi_var.get()))
        grp = self.groups[self.selected_group_idx]
        for p in pages:
            grp.add_page(p)
        self.selected_page_idx = len(grp.pages) - 1
        self.tree.item(
            str(self.selected_group_idx),
            values=(grp.person_name or "-", grp.category, len(grp.pages)),
        )
        self._render_current_preview()

    # ------------------------------------------------------------------
    # Save PDF
    # ------------------------------------------------------------------
    def _parse_max_kb(self) -> int:
        val = self.max_kb_var.get()
        if "KB" in val:
            try:
                return int(val.split()[0])
            except ValueError:
                return 0
        return 0

    def _save_selected_group(self) -> None:
        if not (0 <= self.selected_group_idx < len(self.groups)):
            messagebox.showwarning("Perhatian", "Pilih dokumen yang ingin disimpan.")
            return
        self._apply_group_edits()
        grp = self.groups[self.selected_group_idx]
        if not grp.pages:
            messagebox.showwarning("Perhatian", "Dokumen ini belum memiliki halaman.")
            return
        self._save_groups([grp])

    def _save_all_groups(self) -> None:
        if not self.groups:
            messagebox.showwarning("Perhatian", "Belum ada dokumen untuk disimpan.")
            return
        self._apply_group_edits()
        valid = [g for g in self.groups if g.pages]
        if not valid:
            messagebox.showwarning("Perhatian", "Semua kelompok dokumen masih kosong.")
            return
        self._save_groups(valid)

    def _save_groups(self, targets: list[DocumentGroup]) -> None:
        base_dir = self.active_dir_var.get().strip()
        if not base_dir:
            messagebox.showwarning("Perhatian", "Folder tujuan penyimpanan belum dipilih.")
            return

        page_size = self.page_size_var.get()
        max_kb = self._parse_max_kb()
        create_sub = self.subfolder_var.get()
        saved_paths: list[Path] = []

        try:
            for grp in targets:
                out_path = resolve_output_path(base_dir, grp, create_person_subfolder=create_sub)
                final = build_pdf_from_group(
                    grp, output_path=out_path, page_size_name=page_size, max_kb=max_kb
                )
                saved_paths.append(final)
        except Exception as exc:
            messagebox.showerror("Gagal Menyimpan PDF", str(exc))
            return

        # Apply Stay vs One-Time directory rule
        self._after_save_directory_behavior()

        summary = "\n".join(f"• {p}" for p in saved_paths[:8])
        if len(saved_paths) > 8:
            summary += f"\n... dan {len(saved_paths) - 8} file lainnya."

        self.status_var.set(f"Berhasil menyimpan {len(saved_paths)} file PDF.")
        messagebox.showinfo(
            "Berhasil Disimpan",
            f"{len(saved_paths)} file PDF berhasil disimpan:\n\n{summary}",
        )

    def _on_close(self) -> None:
        try:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        except Exception:
            pass
        self.destroy()


if __name__ == "__main__":
    app = SmartScanApp()
    app.mainloop()
