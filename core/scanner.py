"""Scanner interface for Fujitsu SP-1425 (and any TWAIN/WIA scanner) via NAPS2 Console.

Also supports importing existing PDF/image files so the app can be tested and used
even without a physical scanner attached.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable

import pymupdf as fitz  # PyMuPDF
from PIL import Image


COMMON_NAPS2_PATHS = [
    r"C:\Program Files\NAPS2\NAPS2.Console.exe",
    r"C:\Program Files (x86)\NAPS2\NAPS2.Console.exe",
    r"D:\Program Files\NAPS2\NAPS2.Console.exe",
]


def find_naps2_console(custom_path: str = "") -> str | None:
    """Locate NAPS2.Console.exe on the system or bundled alongside the app."""
    candidates: list[str] = []
    if custom_path:
        candidates.append(custom_path)

    # Check bundled location next to exe / project
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
    else:
        app_dir = Path(__file__).resolve().parent.parent
    candidates.append(str(app_dir / "bin" / "NAPS2" / "NAPS2.Console.exe"))
    candidates.extend(COMMON_NAPS2_PATHS)

    which_res = shutil.which("NAPS2.Console.exe") or shutil.which("naps2.console")
    if which_res:
        candidates.insert(0, which_res)

    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def list_scanner_devices(driver: str = "twain", custom_naps2_path: str = "") -> list[str]:
    """Query connected scanner devices using NAPS2 Console."""
    naps2 = find_naps2_console(custom_naps2_path)
    if not naps2:
        return []
    try:
        proc = subprocess.run(
            [naps2, "--listdevices", "--driver", driver],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        return lines
    except Exception:
        return []


def scan_pages_with_naps2(
    output_dir: Path,
    driver: str = "twain",
    device_name: str = "",
    source: str = "feeder",
    dpi: int = 200,
    bitdepth: str = "color",
    custom_naps2_path: str = "",
) -> list[Path]:
    """Trigger Fujitsu SP-1425 (or chosen TWAIN/WIA device) via NAPS2.Console.exe.

    Saves each scanned page as a separate PNG in `output_dir` to keep RAM usage minimal
    on 4 GB RAM laptops.
    """
    naps2 = find_naps2_console(custom_naps2_path)
    if not naps2:
        raise FileNotFoundError(
            "NAPS2.Console.exe tidak ditemukan.\n"
            "Jalankan INSTALL_NAPS2.bat atau install NAPS2 (gratis) terlebih dahulu,\n"
            "atau gunakan tombol 'Import File' untuk tes tanpa scanner."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    batch_tag = f"scan_{int(time.time() * 1000)}"
    out_pattern = str(output_dir / f"{batch_tag}_$(n).png")

    cmd = [
        naps2,
        "-o",
        out_pattern,
        "--driver",
        driver,
        "--source",
        source,
        "--dpi",
        str(dpi),
        "--bitdepth",
        bitdepth,
        "--noprofile",
        "--force",
    ]
    if device_name and device_name.strip() and device_name.strip().lower() != "(auto)":
        cmd.extend(["--device", device_name.strip()])

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    scanned = sorted(output_dir.glob(f"{batch_tag}_*.png"))
    if not scanned:
        err_msg = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            "Tidak ada halaman yang berhasil di-scan.\n"
            "Pastikan kertas sudah terpasang dan driver PaperStream IP (TWAIN) Fujitsu SP-1425 aktif.\n"
            + (f"\nDetail: {err_msg}" if err_msg else "")
        )
    return scanned


def import_files_as_pages(file_paths: Iterable[str], output_dir: Path, dpi: int = 200) -> list[Path]:
    """Convert imported PDF or image files into per-page PNGs on disk (low RAM)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    result: list[Path] = []
    batch_tag = f"imp_{int(time.time() * 1000)}"
    counter = 1

    for raw_path in file_paths:
        p = Path(raw_path)
        if not p.exists():
            continue
        ext = p.suffix.lower()
        if ext == ".pdf":
            doc = fitz.open(str(p))
            try:
                zoom = dpi / 72.0
                mat = fitz.Matrix(zoom, zoom)
                for page in doc:
                    pix = page.get_pixmap(matrix=mat, alpha=False)
                    out_path = output_dir / f"{batch_tag}_{counter:04d}.png"
                    pix.save(str(out_path))
                    result.append(out_path)
                    counter += 1
                    del pix
            finally:
                doc.close()
        elif ext in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}:
            with Image.open(p) as img:
                rgb = img.convert("RGB")
                out_path = output_dir / f"{batch_tag}_{counter:04d}.png"
                rgb.save(str(out_path), format="PNG")
                result.append(out_path)
                counter += 1
    return result
