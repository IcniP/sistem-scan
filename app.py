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
import re
import shutil
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import ImageTk

from core.classifier import LocalDocumentClassifier
from core.config_manager import ConfigManager
from core.email_composer import (
    GMAIL_MAX_ATTACH_MB,
    build_default_body,
    build_email_message,
    collect_pdfs_from_folder,
    open_gmail_drafts_in_browser,
    save_draft_to_gmail,
    total_size_mb,
)
from core.lan_transfer import (
    LanRecipient,
    LanService,
    copy_files_to_windows_clipboard,
    find_lmc_exe,
    send_folder_to_share,
    send_folder_via_tcp,
)
from core.pdf_engine import (
    DocumentGroup,
    build_pdf_from_group,
    render_page_for_preview,
    resolve_output_path,
)
from core.scanner import (
    PAPER_SOURCES,
    check_adf_paper_loaded,
    find_naps2_console,
    import_files_as_pages,
    list_scanner_devices,
    scan_pages_with_naps2,
)


class AdvancedSettingsDialog(tk.Toplevel):
    """Advanced settings dialog for Fujitsu SP-1425 & Auto-Scan behavior."""

    def __init__(self, parent: tk.Misc, scanner_cfg: dict) -> None:
        super().__init__(parent)
        self.title("Advanced Settings — Scanner Fujitsu SP-1425")
        self.geometry("460x420")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.result: dict | None = None

        frm = ttk.Frame(self, padding=14)
        frm.pack(fill="both", expand=True)

        # Driver & Scan Page Size
        r1 = ttk.Frame(frm)
        r1.pack(fill="x", pady=(0, 8))
        ttk.Label(r1, text="Driver Scanner:", width=20).pack(side="left")
        self.driver_var = tk.StringVar(value=scanner_cfg.get("driver", "twain"))
        ttk.Combobox(
            r1, textvariable=self.driver_var, values=["twain", "wia"], state="readonly", width=14
        ).pack(side="left")

        r2 = ttk.Frame(frm)
        r2.pack(fill="x", pady=(0, 8))
        ttk.Label(r2, text="Ukuran Kertas Scan:", width=20).pack(side="left")
        self.pagesize_var = tk.StringVar(value=scanner_cfg.get("scan_pagesize", "Auto"))
        ttk.Combobox(
            r2,
            textvariable=self.pagesize_var,
            values=["Auto", "A4", "Legal", "Letter", "A5"],
            state="readonly",
            width=14,
        ).pack(side="left")

        # Deskew & Blank page skip
        self.deskew_var = tk.BooleanVar(value=bool(scanner_cfg.get("deskew", False)))
        ttk.Checkbutton(
            frm, text="Auto-Luruskan kertas miring (--deskew)", variable=self.deskew_var
        ).pack(anchor="w", pady=(2, 4))

        self.skip_blank_var = tk.BooleanVar(value=bool(scanner_cfg.get("skip_blank", True)))
        ttk.Checkbutton(
            frm, text="Auto-Buang halaman kosong (Blank Page Removal)", variable=self.skip_blank_var
        ).pack(anchor="w", pady=(0, 6))

        r3 = ttk.Frame(frm)
        r3.pack(fill="x", pady=(0, 8))
        ttk.Label(r3, text="Sensitivitas Kosong (%):", width=22).pack(side="left")
        self.blank_thr_var = tk.DoubleVar(value=float(scanner_cfg.get("blank_threshold", 98.5)))
        ttk.Spinbox(
            r3, from_=90.0, to=99.9, increment=0.5, textvariable=self.blank_thr_var, width=8
        ).pack(side="left")

        # Brightness & Contrast
        r4 = ttk.Frame(frm)
        r4.pack(fill="x", pady=(0, 8))
        ttk.Label(r4, text="Brightness (-50..+50):", width=22).pack(side="left")
        self.bright_var = tk.IntVar(value=int(scanner_cfg.get("brightness", 0)))
        ttk.Spinbox(r4, from_=-50, to=50, increment=5, textvariable=self.bright_var, width=8).pack(
            side="left"
        )

        r5 = ttk.Frame(frm)
        r5.pack(fill="x", pady=(0, 8))
        ttk.Label(r5, text="Contrast (-50..+50):", width=22).pack(side="left")
        self.contrast_var = tk.IntVar(value=int(scanner_cfg.get("contrast", 0)))
        ttk.Spinbox(r5, from_=-50, to=50, increment=5, textvariable=self.contrast_var, width=8).pack(
            side="left"
        )

        # Auto-Scan loop delay
        r6 = ttk.Frame(frm)
        r6.pack(fill="x", pady=(0, 10))
        ttk.Label(r6, text="Jeda Auto-Scan (detik):", width=22).pack(side="left")
        self.delay_var = tk.DoubleVar(value=float(scanner_cfg.get("auto_scan_delay", 1.5)))
        ttk.Spinbox(
            r6, from_=0.5, to=10.0, increment=0.5, textvariable=self.delay_var, width=8
        ).pack(side="left")

        # Custom NAPS2 path
        ttk.Label(frm, text="Path NAPS2.Console.exe (kosongkan untuk otomatis):").pack(anchor="w")
        r7 = ttk.Frame(frm)
        r7.pack(fill="x", pady=(4, 14))
        self.naps2_var = tk.StringVar(value=scanner_cfg.get("naps2_path", ""))
        ttk.Entry(r7, textvariable=self.naps2_var).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(r7, text="Browse...", width=9, command=self._browse_naps2).pack(side="right")

        btns = ttk.Frame(frm)
        btns.pack(fill="x", side="bottom")
        ttk.Button(btns, text="Batal", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Simpan Pengaturan", command=self._on_save).pack(side="right")

    def _browse_naps2(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Pilih NAPS2.Console.exe",
            filetypes=[("Executable", "*.exe"), ("Semua File", "*.*")],
            parent=self,
        )
        if chosen:
            self.naps2_var.set(chosen)

    def _on_save(self) -> None:
        self.result = {
            "driver": self.driver_var.get(),
            "scan_pagesize": self.pagesize_var.get(),
            "deskew": bool(self.deskew_var.get()),
            "skip_blank": bool(self.skip_blank_var.get()),
            "blank_threshold": float(self.blank_thr_var.get()),
            "brightness": int(self.bright_var.get()),
            "contrast": int(self.contrast_var.get()),
            "auto_scan_delay": float(self.delay_var.get()),
            "naps2_path": self.naps2_var.get().strip(),
        }
        self.destroy()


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
        self._stop_scan_event = threading.Event()
        self._auto_scanning: bool = False
        self.last_saved_folder: str = ""

        # LAN & LAN Messenger 1.2.35 state
        lan_cfg = self.cfg.data.get("lan", {})
        self.auto_send_lan_var = tk.BooleanVar(value=bool(lan_cfg.get("auto_send_after_save", False)))
        self.lan_recipient_var = tk.StringVar(value=str(lan_cfg.get("selected_recipient", "")))
        self._lan_recipients: list[LanRecipient] = []
        self.lan_service = LanService(
            display_name=str(lan_cfg.get("display_name", os.environ.get("USERNAME", "User"))),
            receive_base_dir_getter=lambda: self.last_stayed_dir,
            on_folder_received=self._on_lan_folder_received,
        )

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
        raw_src = sc.get("source", "Front Side (ADF)")
        legacy_map = {
            "feeder": "Front Side (ADF)",
            "duplex": "Both Side (Duplex)",
            "glass": "Flatbed",
        }
        self.source_var = tk.StringVar(value=legacy_map.get(raw_src, raw_src))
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
        self.lan_service.start()
        self.after(1500, self._refresh_lan_recipients)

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

        ttk.Label(row1, text="Paper Source:").pack(side="left")
        self.cmb_source = ttk.Combobox(
            row1,
            textvariable=self.source_var,
            values=PAPER_SOURCES,
            state="readonly",
            width=18,
        )
        self.cmb_source.pack(side="left", padx=(4, 8))

        ttk.Label(row1, text="DPI:").pack(side="left")
        ttk.Combobox(
            row1,
            textvariable=self.dpi_var,
            values=[150, 200, 300, 400],
            state="readonly",
            width=5,
        ).pack(side="left", padx=(4, 8))

        ttk.Label(row1, text="Warna:").pack(side="left")
        ttk.Combobox(
            row1,
            textvariable=self.bitdepth_var,
            values=["color", "gray", "bw"],
            state="readonly",
            width=6,
        ).pack(side="left", padx=(4, 8))

        ttk.Button(row1, text="⚙ Advanced", width=11, command=self._open_advanced_settings).pack(
            side="left"
        )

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
        self.btn_scan.pack(side="left", padx=(0, 5))

        self.btn_auto_scan = ttk.Button(
            act,
            text="Siaga Kertas (ADF)",
            command=self._start_auto_scan,
        )
        self.btn_auto_scan.pack(side="left", padx=(0, 5))

        self.btn_stop = ttk.Button(
            act,
            text="⏹ STOP",
            state="disabled",
            command=self._stop_scanning,
        )
        self.btn_stop.pack(side="left", padx=(0, 8))

        self.btn_import = ttk.Button(
            act,
            text="Import File",
            command=self._start_import,
        )
        self.btn_import.pack(side="left", padx=(0, 5))

        self.btn_next_type = ttk.Button(
            act,
            text="Lanjut Tipe →",
            command=self._next_document_type,
        )
        self.btn_next_type.pack(side="left", padx=(0, 4))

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

        # LAN / LAN Messenger auto-send options
        lan_box = ttk.LabelFrame(right_frame, text="Kirim Folder via LAN / LAN Messenger", padding=8)
        lan_box.pack(fill="x", pady=(0, 8))

        ttk.Checkbutton(
            lan_box,
            text="Langsung kirim folder setelah Simpan",
            variable=self.auto_send_lan_var,
            command=self._on_auto_send_lan_toggled,
        ).pack(anchor="w", pady=(0, 4))

        lrow = ttk.Frame(lan_box)
        lrow.pack(fill="x")
        ttk.Label(lrow, text="Ke:").pack(side="left")
        self.cmb_lan_recipient = ttk.Combobox(
            lrow,
            textvariable=self.lan_recipient_var,
            state="readonly",
        )
        self.cmb_lan_recipient.pack(side="left", fill="x", expand=True, padx=(4, 4))
        self.cmb_lan_recipient.bind("<<ComboboxSelected>>", self._on_lan_recipient_selected)
        ttk.Button(lrow, text="↻", width=3, command=self._refresh_lan_recipients).pack(
            side="left", padx=(0, 3)
        )
        ttk.Button(lrow, text="+", width=3, command=self._add_lan_contact_dialog).pack(side="right")

        # Save buttons
        save_box = ttk.LabelFrame(right_frame, text="Simpan & Kirim Hasil PDF", padding=8)
        save_box.pack(fill="x")

        ttk.Button(
            save_box,
            text="Simpan Dokumen Terpilih (PDF)",
            command=self._save_selected_group,
        ).pack(fill="x", pady=(0, 5))

        ttk.Button(
            save_box,
            text="Simpan Semua Dokumen (PDF)",
            style="Accent.TButton",
            command=self._save_all_groups,
        ).pack(fill="x", pady=(0, 5))

        send_row = ttk.Frame(save_box)
        send_row.pack(fill="x")
        ttk.Button(
            send_row,
            text="✉ Gmail Draft",
            command=self._open_gmail_compose,
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(
            send_row,
            text="📡 Kirim Folder LAN",
            command=self._send_last_folder_lan_manual,
        ).pack(side="right", fill="x", expand=True)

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

    def _open_advanced_settings(self) -> None:
        dlg = AdvancedSettingsDialog(self, self.cfg.data["scanner"])
        self.wait_window(dlg)
        if not dlg.result:
            return
        self.cfg.data["scanner"].update(dlg.result)
        self.driver_var.set(dlg.result["driver"])
        self.cfg.save()
        self._refresh_scanner_status()
        self.status_var.set("Pengaturan lanjutan (Advanced Settings) berhasil disimpan.")

    def _save_current_scanner_bar(self) -> None:
        self.cfg.data["scanner"]["device_name"] = self.device_var.get()
        self.cfg.data["scanner"]["source"] = self.source_var.get()
        self.cfg.data["scanner"]["dpi"] = int(self.dpi_var.get())
        self.cfg.data["scanner"]["bitdepth"] = self.bitdepth_var.get()
        self.cfg.save()

    def _set_busy(self, busy: bool, msg: str = "", force_stop_reset: bool = False) -> None:
        if not busy and self._auto_scanning and not force_stop_reset:
            # Keep STOP enabled while continuous Auto-Scan loop is active
            if msg:
                self.status_var.set(msg)
            return
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.btn_scan.config(state=state)
        self.btn_auto_scan.config(state=state)
        self.btn_import.config(state=state)
        self.btn_stop.config(state="normal" if busy else "disabled")
        if msg:
            self.status_var.set(msg)

    def _stop_scanning(self) -> None:
        if not self._busy and not self._auto_scanning:
            return
        self._stop_scan_event.set()
        self.status_var.set("Menghentikan proses scan...")

    def _scan_kwargs(self, allow_empty: bool = False) -> dict:
        sc = self.cfg.data["scanner"]
        return {
            "output_dir": self.temp_dir,
            "driver": self.driver_var.get(),
            "device_name": self.device_var.get(),
            "source": self.source_var.get(),
            "dpi": int(self.dpi_var.get()),
            "bitdepth": self.bitdepth_var.get(),
            "custom_naps2_path": sc.get("naps2_path", ""),
            "scan_pagesize": sc.get("scan_pagesize", "Auto"),
            "deskew": bool(sc.get("deskew", False)),
            "skip_blank": bool(sc.get("skip_blank", True)),
            "blank_threshold": float(sc.get("blank_threshold", 98.5)),
            "brightness": int(sc.get("brightness", 0)),
            "contrast": int(sc.get("contrast", 0)),
            "stop_event": self._stop_scan_event,
            "allow_empty": allow_empty,
        }

    def _start_scan(self) -> None:
        if self._busy:
            return
        self._save_current_scanner_bar()
        self._stop_scan_event.clear()
        self._auto_scanning = False
        source = self.source_var.get()
        is_adf = source != "Flatbed"
        self._set_busy(
            True,
            f"Memeriksa sensor kertas ({source})..." if is_adf else "Scanning Flatbed...",
        )

        def worker() -> None:
            try:
                # For non-Flatbed (ADF), check hardware paper sensor first:
                # if confirmed EMPTY, do NOT trigger the scanner.
                if is_adf:
                    loaded = check_adf_paper_loaded(self.device_var.get())
                    if loaded is False:
                        self.after(
                            0,
                            lambda: self._set_busy(
                                False,
                                "Tidak ada kertas di feeder SP-1425. Masukkan kertas lalu klik Scan.",
                                force_stop_reset=True,
                            ),
                        )
                        return

                self.after(
                    0,
                    lambda: self.status_var.set(f"Scanning ({source})... Klik STOP untuk batal."),
                )
                pages = scan_pages_with_naps2(**self._scan_kwargs(allow_empty=is_adf))
                if not pages:
                    msg = (
                        "Scan dibatalkan."
                        if self._stop_scan_event.is_set()
                        else "Tidak ada kertas di feeder SP-1425."
                    )
                    self.after(0, lambda m=msg: self._set_busy(False, m, force_stop_reset=True))
                    return
                self._process_incoming_pages(pages)
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_worker_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _start_auto_scan(self) -> None:
        """Hardware Feeder-Sensor Standby (non-Flatbed only).

        Does NOT continuously trigger the scanner! It only queries the scanner's hardware
        paper sensor (WIA 3087). If paper is detected -> scans immediately; if empty -> stays idle.
        """
        if self._busy:
            return
        source = self.source_var.get()
        if source == "Flatbed":
            messagebox.showinfo(
                "Khusus Mode ADF",
                "Deteksi kertas otomatis hanya tersedia untuk Paper Source selain Flatbed\n"
                "(Front Side, Back Side, atau Both Side).\n\n"
                "Untuk Flatbed, gunakan tombol 'Scan (SP-1425)'.",
            )
            return

        self._save_current_scanner_bar()
        self._stop_scan_event.clear()
        self._auto_scanning = True
        self._set_busy(
            True,
            f"SIAGA KERTAS ({source}) — memantau sensor kertas SP-1425. Klik STOP untuk berhenti.",
        )

        delay = max(0.5, float(self.cfg.data["scanner"].get("auto_scan_delay", 1.5)))

        def worker() -> None:
            batch_count = 0
            try:
                while not self._stop_scan_event.is_set():
                    loaded = check_adf_paper_loaded(self.device_var.get())
                    if loaded is None:
                        self._auto_scanning = False
                        self.after(
                            0,
                            lambda: self._set_busy(
                                False,
                                "Sensor kertas WIA tidak terbaca dari driver. Gunakan tombol 'Scan (SP-1425)' setelah memasukkan kertas.",
                                force_stop_reset=True,
                            ),
                        )
                        return

                    if loaded is True:
                        self.after(
                            0,
                            lambda: self.status_var.set(
                                f"Kertas terdeteksi di SP-1425! Memindai ({source})..."
                            ),
                        )
                        pages = scan_pages_with_naps2(**self._scan_kwargs(allow_empty=True))
                        if pages:
                            batch_count += 1
                            self._process_incoming_pages(pages)
                    else:
                        self.after(
                            0,
                            lambda bc=batch_count: self.status_var.set(
                                f"SIAGA KERTAS (berkas masuk: {bc}) — feeder kosong, menunggu kertas dimasukkan... (Klik STOP untuk selesai)"
                            ),
                        )

                    self._stop_scan_event.wait(timeout=delay)
            except Exception as exc:
                self._auto_scanning = False
                self.after(0, lambda e=exc: self._on_worker_error(str(e)))
                return

            self._auto_scanning = False
            self.after(
                0,
                lambda bc=batch_count: self._set_busy(
                    False,
                    f"Siaga Kertas dihentikan (STOP). Total {bc} berkas masuk — cek Preview PDF lalu Simpan.",
                    force_stop_reset=True,
                ),
            )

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

        # Remember the folder where files were just saved for 1-click Compose Gmail / LAN
        saved_folder: Path | None = None
        if saved_paths:
            saved_folder = saved_paths[0].parent
            self.last_saved_folder = str(saved_folder)

        # Apply Stay vs One-Time directory rule
        self._after_save_directory_behavior()

        # Optional: auto-send folder via LAN / LAN Messenger right after saving
        lan_note = ""
        if self.auto_send_lan_var.get() and saved_folder is not None:
            ok, msg = self._send_folder_to_selected_lan_recipient(saved_folder, silent_on_ok=True)
            lan_note = f"\n\n[Kirim LAN] {msg}"

        summary = "\n".join(f"• {p}" for p in saved_paths[:8])
        if len(saved_paths) > 8:
            summary += f"\n... dan {len(saved_paths) - 8} file lainnya."

        self.status_var.set(f"Berhasil menyimpan {len(saved_paths)} file PDF.")
        messagebox.showinfo(
            "Berhasil Disimpan",
            f"{len(saved_paths)} file PDF berhasil disimpan:\n\n{summary}{lan_note}",
        )

    def _open_gmail_compose(self) -> None:
        initial_folder = self.last_saved_folder or self.active_dir_var.get().strip()
        dlg = GmailComposeDialog(self, self.cfg, initial_folder=initial_folder)
        self.wait_window(dlg)

    # ------------------------------------------------------------------
    # LAN & LAN Messenger 1.2.35 Sending / Receiving
    # ------------------------------------------------------------------
    def _on_auto_send_lan_toggled(self) -> None:
        self.cfg.data.setdefault("lan", {})
        self.cfg.data["lan"]["auto_send_after_save"] = bool(self.auto_send_lan_var.get())
        self.cfg.save()

    def _on_lan_recipient_selected(self, _event: object = None) -> None:
        self.cfg.data.setdefault("lan", {})
        self.cfg.data["lan"]["selected_recipient"] = self.lan_recipient_var.get()
        self.cfg.save()

    def _refresh_lan_recipients(self) -> None:
        saved = self.cfg.data.get("lan", {}).get("contacts", [])
        self._lan_recipients = self.lan_service.get_recipients(saved_contacts=saved)
        labels = [r.display_label() for r in self._lan_recipients]
        self.cmb_lan_recipient["values"] = labels
        if labels and not self.lan_recipient_var.get():
            self.lan_recipient_var.set(labels[0])
        # Periodic background refresh every 10s
        self.after(10000, self._refresh_lan_recipients)

    def _add_lan_contact_dialog(self) -> None:
        name = simpledialog.askstring(
            "Tambah Kontak LAN / LAN Messenger",
            "Nama Orang / User (misal: Budi - Kredit):",
            parent=self,
        )
        if not name or not name.strip():
            return
        target = simpledialog.askstring(
            "Alamat Tujuan LAN",
            "Masukkan salah satu:\n"
            "• Shared Folder PC rekan (contoh: \\\\PC-BUDI\\Inbox)\n"
            "• IP PC rekan yang pakai SmartScan (contoh: 192.168.1.25)\n"
            "• Atau kosongkan jika hanya ingin pakai LAN Messenger (Ctrl+V):",
            parent=self,
        )
        contacts = self.cfg.data.setdefault("lan", {}).setdefault("contacts", [])
        contacts.append({"name": name.strip(), "target": (target or "").strip()})
        self.cfg.save()
        self._lan_recipients = self.lan_service.get_recipients(saved_contacts=contacts)
        labels = [r.display_label() for r in self._lan_recipients]
        self.cmb_lan_recipient["values"] = labels
        # Select the newly added contact
        for lbl in labels:
            if lbl.startswith(name.strip()):
                self.lan_recipient_var.set(lbl)
                self._on_lan_recipient_selected()
                break
        self.status_var.set(f"Kontak LAN '{name.strip()}' ditambahkan.")

    def _get_selected_lan_recipient(self) -> LanRecipient | None:
        label = self.lan_recipient_var.get().strip()
        for r in self._lan_recipients:
            if r.display_label() == label:
                return r
        return None

    def _send_folder_to_selected_lan_recipient(
        self, folder_path: Path, silent_on_ok: bool = False
    ) -> tuple[bool, str]:
        rec = self._get_selected_lan_recipient()
        if rec is None:
            msg = "Belum ada orang tujuan LAN yang dipilih. Klik '↻' atau '+' untuk menambah."
            if not silent_on_ok:
                messagebox.showwarning("Tujuan LAN Kosong", msg)
            return False, msg

        addr = rec.address.strip()
        sender_name = self.cfg.data.get("lan", {}).get("display_name", os.environ.get("USERNAME", "User"))

        # Route 1: Direct LAN Shared Folder (\\PC\Share)
        if addr.startswith("\\\\"):
            try:
                dest = send_folder_to_share(addr, folder_path)
                msg = f"Folder berhasil disalin ke {rec.name} ({dest})."
                if not silent_on_ok:
                    messagebox.showinfo("Terkirim via Shared Folder LAN", msg)
                return True, msg
            except Exception as exc:
                err = f"Gagal salin ke Shared Folder {addr}: {exc}"
                if not silent_on_ok:
                    messagebox.showerror("Gagal Kirim LAN", err)
                return False, err

        # Route 2: Direct SmartScanClassifier TCP Peer Transfer
        if rec.source == "SmartScan LAN" or (addr and re.match(r"^\d+\.\d+\.\d+\.\d+$", addr)):
            try:
                cnt = send_folder_via_tcp(addr, folder_path, sender_name=sender_name, port=rec.tcp_port)
                msg = f"{cnt} file PDF dalam folder '{folder_path.name}' berhasil terkirim langsung ke {rec.name} ({addr})."
                if not silent_on_ok:
                    messagebox.showinfo("Terkirim via LAN", msg)
                return True, msg
            except Exception as tcp_exc:
                # If TCP failed on an LMC peer (SmartScan not running on target PC), fall through to LMC Clipboard
                if rec.source != "LAN Messenger":
                    err = (
                        f"PC {rec.name} ({addr}) tidak merespons di port SmartScan.\n"
                        f"Detail: {tcp_exc}\n\nMencoba fallback ke LAN Messenger..."
                    )
                    self.status_var.set(err)

        # Route 3: LAN Messenger 1.2.35 (lmc.exe) Clipboard + Auto-Open
        pdfs = collect_pdfs_from_folder(folder_path)
        copied = copy_files_to_windows_clipboard(pdfs if pdfs else [folder_path])
        lmc_exe = find_lmc_exe()
        if lmc_exe:
            try:
                os.startfile(lmc_exe)
            except Exception:
                pass
        if copied:
            msg = (
                f"{len(pdfs)} file PDF dari '{folder_path.name}' sudah disalin ke Clipboard.\n"
                f"Buka chat '{rec.name}' di LAN Messenger 1.2.35 lalu tekan Ctrl + V untuk mengirim!"
            )
            if not silent_on_ok:
                messagebox.showinfo("Siap Kirim di LAN Messenger", msg)
            return True, msg

        err = "Gagal menyalin file ke Clipboard untuk LAN Messenger."
        if not silent_on_ok:
            messagebox.showerror("Gagal", err)
        return False, err

    def _send_last_folder_lan_manual(self) -> None:
        folder = self.last_saved_folder or self.active_dir_var.get().strip()
        if not folder or not os.path.isdir(folder):
            folder = filedialog.askdirectory(title="Pilih Folder PDF untuk Dikirim via LAN")
        if not folder:
            return
        self._send_folder_to_selected_lan_recipient(Path(folder), silent_on_ok=False)

    def _on_lan_folder_received(self, sender: str, dest_dir: Path, count: int) -> None:
        self.after(
            0,
            lambda: self.status_var.set(
                f"📥 Diterima {count} PDF dari {sender} via LAN → {dest_dir}"
            ),
        )

    def _on_close(self) -> None:
        self._stop_scan_event.set()
        self._auto_scanning = False
        self.lan_service.stop()
        try:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        except Exception:
            pass
        self.destroy()


class GmailComposeDialog(tk.Toplevel):
    """Compose a Gmail Draft with all PDFs from a completed folder (Option 1: IMAP Drafts)."""

    def __init__(self, parent: tk.Misc, cfg: ConfigManager, initial_folder: str = "") -> None:
        super().__init__(parent)
        self.title("Compose Gmail Draft — Lampirkan PDF dari Folder")
        self.geometry("600x590")
        self.minsize(540, 540)
        self.transient(parent)
        self.grab_set()

        self.cfg = cfg
        gm = cfg.data.get("gmail", {})
        self.pdf_files: list[Path] = []

        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)

        # 1. Folder selector
        f_box = ttk.LabelFrame(frm, text="1. Folder Dokumen PDF", padding=8)
        f_box.pack(fill="x", pady=(0, 8))
        frow = ttk.Frame(f_box)
        frow.pack(fill="x")
        self.folder_var = tk.StringVar(value=initial_folder)
        ttk.Entry(frow, textvariable=self.folder_var, state="readonly").pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        ttk.Button(frow, text="Pilih Folder...", command=self._pick_folder).pack(side="right")

        self.lbl_files = ttk.Label(f_box, text="0 file PDF", foreground="#555555")
        self.lbl_files.pack(anchor="w", pady=(4, 0))

        # 2. Gmail Account (saved locally in config.json)
        a_box = ttk.LabelFrame(frm, text="2. Akun Gmail Pengirim (Tersimpan Lokal)", padding=8)
        a_box.pack(fill="x", pady=(0, 8))

        r_em = ttk.Frame(a_box)
        r_em.pack(fill="x", pady=(0, 4))
        ttk.Label(r_em, text="Email Gmail:", width=16).pack(side="left")
        self.sender_var = tk.StringVar(value=gm.get("sender_email", ""))
        ttk.Entry(r_em, textvariable=self.sender_var).pack(side="left", fill="x", expand=True)

        r_pw = ttk.Frame(a_box)
        r_pw.pack(fill="x")
        ttk.Label(r_pw, text="App Password:", width=16).pack(side="left")
        self.pwd_var = tk.StringVar(value=gm.get("app_password", ""))
        ttk.Entry(r_pw, textvariable=self.pwd_var, show="*").pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        ttk.Button(r_pw, text="? Cara Buat", width=11, command=self._show_app_pwd_help).pack(
            side="right"
        )

        # 3. Email Details
        m_box = ttk.LabelFrame(frm, text="3. Detail Email", padding=8)
        m_box.pack(fill="both", expand=True, pady=(0, 8))

        r_to = ttk.Frame(m_box)
        r_to.pack(fill="x", pady=(0, 4))
        ttk.Label(r_to, text="Kepada (To):", width=14).pack(side="left")
        self.to_var = tk.StringVar(value=gm.get("default_to", ""))
        ttk.Entry(r_to, textvariable=self.to_var).pack(side="left", fill="x", expand=True)

        r_cc = ttk.Frame(m_box)
        r_cc.pack(fill="x", pady=(0, 4))
        ttk.Label(r_cc, text="CC (opsional):", width=14).pack(side="left")
        self.cc_var = tk.StringVar(value=gm.get("default_cc", ""))
        ttk.Entry(r_cc, textvariable=self.cc_var).pack(side="left", fill="x", expand=True)

        r_sb = ttk.Frame(m_box)
        r_sb.pack(fill="x", pady=(0, 6))
        ttk.Label(r_sb, text="Subjek:", width=14).pack(side="left")
        self.subj_var = tk.StringVar(value="")
        ttk.Entry(r_sb, textvariable=self.subj_var).pack(side="left", fill="x", expand=True)

        ttk.Label(m_box, text="Isi Email:").pack(anchor="w")
        self.txt_body = tk.Text(m_box, height=8, font=("Segoe UI", 9))
        self.txt_body.pack(fill="both", expand=True, pady=(2, 0))

        # Footer buttons & status
        self.lbl_status = ttk.Label(frm, text="", foreground="#555555")
        self.lbl_status.pack(anchor="w", pady=(0, 6))

        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="Tutup", command=self.destroy).pack(side="right", padx=(6, 0))
        self.btn_create = ttk.Button(
            btns,
            text="✉ Buat Draft di Gmail & Buka Browser",
            style="Accent.TButton",
            command=self._on_create_draft,
        )
        self.btn_create.pack(side="right")

        self._load_folder_pdfs(initial_folder)

    def _pick_folder(self) -> None:
        initial = self.folder_var.get()
        if not os.path.isdir(initial):
            initial = str(Path.home())
        chosen = filedialog.askdirectory(
            title="Pilih Folder Berisi File PDF",
            initialdir=initial,
            parent=self,
        )
        if chosen:
            norm = os.path.normpath(chosen)
            self.folder_var.set(norm)
            self._load_folder_pdfs(norm)

    def _load_folder_pdfs(self, folder: str) -> None:
        self.pdf_files = collect_pdfs_from_folder(folder) if folder else []
        mb = total_size_mb(self.pdf_files)
        if not self.pdf_files:
            self.lbl_files.config(
                text="Belum ada file PDF di folder ini. Pilih folder yang berisi PDF hasil simpan."
            )
            return
        warn = " (PERINGATAN: > 24 MB, batas Gmail 25 MB!)" if mb > GMAIL_MAX_ATTACH_MB else ""
        self.lbl_files.config(text=f"{len(self.pdf_files)} file PDF ditemukan • Total {mb:.2f} MB{warn}")

        folder_name = Path(folder).name or "Dokumen"
        prefix = self.cfg.data.get("gmail", {}).get("subject_prefix", "Berkas Dokumen")
        self.subj_var.set(f"{prefix} - {folder_name} ({len(self.pdf_files)} file)")
        self.txt_body.delete("1.0", "end")
        self.txt_body.insert("1.0", build_default_body(folder_name, self.pdf_files))

    def _show_app_pwd_help(self) -> None:
        messagebox.showinfo(
            "Cara Buat App Password Gmail (1 Menit)",
            "1. Buka https://myaccount.google.com/security di browser.\n"
            "2. Aktifkan 'Verifikasi 2 Langkah' (2-Step Verification) jika belum.\n"
            "3. Buka https://myaccount.google.com/apppasswords\n"
            "4. Ketik nama aplikasi (misal: SmartScan) lalu klik 'Create'.\n"
            "5. Copy 16 huruf App Password tersebut dan paste di kolom ini.\n\n"
            "App Password ini tersimpan lokal di PC Anda saja.",
            parent=self,
        )

    def _on_create_draft(self) -> None:
        if not self.pdf_files:
            messagebox.showwarning("Perhatian", "Tidak ada file PDF di folder terpilih.", parent=self)
            return
        sender = self.sender_var.get().strip()
        pwd = self.pwd_var.get().strip()
        to_addrs = self.to_var.get().strip()
        cc_addrs = self.cc_var.get().strip()
        subject = self.subj_var.get().strip()
        body = self.txt_body.get("1.0", "end").strip()

        if not sender or not pwd:
            messagebox.showwarning(
                "Akun Gmail Belum Diisi",
                "Isi Email Gmail Pengirim dan App Password (16 huruf) terlebih dahulu.",
                parent=self,
            )
            return

        # Persist sender / default recipients locally in config.json
        self.cfg.data.setdefault("gmail", {})
        self.cfg.data["gmail"]["sender_email"] = sender
        self.cfg.data["gmail"]["app_password"] = pwd
        self.cfg.data["gmail"]["default_to"] = to_addrs
        self.cfg.data["gmail"]["default_cc"] = cc_addrs
        self.cfg.save()

        self.btn_create.config(state="disabled")
        self.lbl_status.config(text="Mengunggah Draft + lampiran PDF ke Gmail...")

        def worker() -> None:
            try:
                msg = build_email_message(
                    sender_email=sender,
                    to_addrs=to_addrs,
                    cc_addrs=cc_addrs,
                    subject=subject,
                    body=body,
                    attachments=self.pdf_files,
                )
                box = save_draft_to_gmail(sender, pwd, msg)
                open_gmail_drafts_in_browser()
                self.after(0, lambda b=box: self._on_success(b))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_error(str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_success(self, mailbox: str) -> None:
        self.btn_create.config(state="normal")
        self.lbl_status.config(text=f"Draft berhasil dibuat di {mailbox}!")
        messagebox.showinfo(
            "Draft Gmail Berhasil Dibuat",
            f"Draft email beserta {len(self.pdf_files)} lampiran PDF sudah masuk ke {mailbox}.\n"
            "Browser Gmail Drafts telah dibuka — silakan cek lalu klik Kirim.",
            parent=self,
        )
        self.destroy()

    def _on_error(self, err: str) -> None:
        self.btn_create.config(state="normal")
        self.lbl_status.config(text="Gagal membuat draft Gmail.")
        messagebox.showerror("Gagal Membuat Draft Gmail", err, parent=self)


if __name__ == "__main__":
    app = SmartScanApp()
    app.mainloop()
