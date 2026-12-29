"""Scanner interface for Fujitsu SP-1425 (and any TWAIN/WIA scanner) via NAPS2 Console.

Supports:
- Paper sources: Front Side (ADF), Back Side (ADF), Both Side (Duplex), Flatbed
- Continuous Auto-Scan with clean STOP cancellation via threading.Event
- Advanced settings: deskew, scan page size, blank page removal, brightness & contrast
- File import (PDF/Images) for testing or existing scans
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageEnhance, ImageStat


COMMON_NAPS2_PATHS = [
    r"C:\Program Files\NAPS2\NAPS2.Console.exe",
    r"C:\Program Files (x86)\NAPS2\NAPS2.Console.exe",
    r"D:\Program Files\NAPS2\NAPS2.Console.exe",
]

PAPER_SOURCES = [
    "Front Side (ADF)",
    "Back Side (ADF)",
    "Both Side (Duplex)",
    "Flatbed",
]

# Map UI paper source label -> (naps2 --source flag, keep_mode)
SOURCE_MAP: dict[str, tuple[str, str]] = {
    "Front Side (ADF)": ("feeder", "all"),
    "Back Side (ADF)": ("duplex", "back_only"),
    "Both Side (Duplex)": ("duplex", "all"),
    "Flatbed": ("glass", "all"),
    # Backward compatibility with legacy config values
    "feeder": ("feeder", "all"),
    "duplex": ("duplex", "all"),
    "glass": ("glass", "all"),
}


def find_naps2_console(custom_path: str = "") -> str | None:
    """Locate NAPS2.Console.exe on the system or bundled alongside the app."""
    candidates: list[str] = []
    if custom_path:
        candidates.append(custom_path)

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


def check_adf_paper_loaded(device_hint: str = "") -> Optional[bool]:
    """Query the scanner's hardware ADF paper sensor via Windows WIA (Property 3087).

    Returns:
        True  -> Paper IS loaded in the ADF feeder (FEED_READY bit set).
        False -> ADF feeder is EMPTY (do not start scanning).
        None  -> Sensor status unavailable (e.g. driver doesn't expose WIA 3087 or no WIA device).
    """
    hint_safe = (device_hint or "").replace("'", "").strip().lower()
    ps_script = f"""
try {{
  $dm = New-Object -ComObject WIA.DeviceManager
  if ($dm.DeviceInfos.Count -eq 0) {{ Write-Output 'NONE'; exit 0 }}
  $target = $null
  foreach ($info in $dm.DeviceInfos) {{
    if ($info.Type -eq 1) {{
      $name = ''
      try {{ $name = ($info.Properties.Item('Name').Value).ToString().ToLower() }} catch {{}}
      if ($target -eq $null) {{ $target = $info }}
      if ('{hint_safe}' -ne '' -and ($name -like '*{hint_safe}*' -or $name -like '*1425*' -or $name -like '*fujitsu*')) {{
        $target = $info
        break
      }}
    }}
  }}
  if ($target -eq $null) {{ Write-Output 'NONE'; exit 0 }}
  $dev = $target.Connect()
  $val = [int]($dev.Properties.Item('3087').Value)
  if (($val -band 1) -ne 0) {{ Write-Output 'LOADED' }} else {{ Write-Output 'EMPTY' }}
}} catch {{
  Write-Output 'NONE'
}}
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip().splitlines()
        tag = out[-1].strip() if out else "NONE"
        if tag == "LOADED":
            return True
        if tag == "EMPTY":
            return False
        return None
    except Exception:
        return None


def is_blank_page(image_path: Path, white_percent_threshold: float = 98.5) -> bool:
    """Detect whether a scanned page is essentially blank (ultra-fast, low RAM)."""
    try:
        with Image.open(image_path) as img:
            gray = img.convert("L")
            # Downscale for instant check
            gray.thumbnail((300, 300))
            hist = gray.histogram()
            total = sum(hist)
            if total == 0:
                return True
            # Pixels >= 240 are considered white/paper background
            white_px = sum(hist[240:])
            white_pct = (white_px / total) * 100.0
            if white_pct >= white_percent_threshold:
                return True
            # Also check very low stddev (uniform blank tint)
            stat = ImageStat.Stat(gray)
            return stat.stddev[0] < 4.0 and stat.mean[0] > 210
    except Exception:
        return False


def apply_image_adjustments(image_path: Path, brightness: int = 0, contrast: int = 0) -> None:
    """Apply optional brightness/contrast (-50..+50) in-place."""
    if brightness == 0 and contrast == 0:
        return
    try:
        with Image.open(image_path) as img:
            rgb = img.convert("RGB")
            if brightness != 0:
                factor = max(0.2, 1.0 + (brightness / 100.0))
                rgb = ImageEnhance.Brightness(rgb).enhance(factor)
            if contrast != 0:
                factor = max(0.2, 1.0 + (contrast / 100.0))
                rgb = ImageEnhance.Contrast(rgb).enhance(factor)
            rgb.save(image_path, format="PNG")
    except Exception:
        pass


def scan_pages_with_naps2(
    output_dir: Path,
    driver: str = "twain",
    device_name: str = "",
    source: str = "Front Side (ADF)",
    dpi: int = 200,
    bitdepth: str = "color",
    custom_naps2_path: str = "",
    scan_pagesize: str = "Auto",
    deskew: bool = False,
    skip_blank: bool = True,
    blank_threshold: float = 98.5,
    brightness: int = 0,
    contrast: int = 0,
    stop_event: Optional[threading.Event] = None,
    allow_empty: bool = False,
) -> list[Path]:
    """Trigger Fujitsu SP-1425 (or chosen TWAIN/WIA device) via NAPS2.Console.exe.

    Supports STOP cancellation via `stop_event`.
    """
    naps2 = find_naps2_console(custom_naps2_path)
    if not naps2:
        raise FileNotFoundError(
            "NAPS2.Console.exe tidak ditemukan.\n"
            "Jalankan INSTALL_NAPS2.bat atau install NAPS2 (gratis) terlebih dahulu,\n"
            "atau gunakan tombol 'Import File' untuk tes tanpa scanner."
        )

    naps2_source, keep_mode = SOURCE_MAP.get(source, ("feeder", "all"))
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
        naps2_source,
        "--dpi",
        str(dpi),
        "--bitdepth",
        bitdepth,
        "--noprofile",
        "--force",
    ]
    if device_name and device_name.strip() and device_name.strip().lower() != "(auto)":
        cmd.extend(["--device", device_name.strip()])
    if scan_pagesize and scan_pagesize.lower() != "auto":
        cmd.extend(["--pagesize", scan_pagesize.lower()])
    if deskew:
        cmd.append("--deskew")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    # Poll process so STOP button can cancel promptly
    start_ts = time.time()
    while proc.poll() is None:
        if stop_event is not None and stop_event.is_set():
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            break
        if time.time() - start_ts > 300:
            proc.kill()
            break
        time.sleep(0.15)

    try:
        stdout, stderr = proc.communicate(timeout=3)
    except Exception:
        stdout, stderr = "", ""

    scanned = sorted(output_dir.glob(f"{batch_tag}_*.png"))

    # Handle Back Side (ADF) mode: keep only back pages (2nd, 4th, ...)
    if keep_mode == "back_only" and scanned:
        kept: list[Path] = []
        for idx, p in enumerate(scanned):
            if idx % 2 == 1:
                kept.append(p)
            else:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
        scanned = kept

    # Optional blank page removal & brightness/contrast
    final_pages: list[Path] = []
    for p in scanned:
        if skip_blank and is_blank_page(p, white_percent_threshold=blank_threshold):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
            continue
        if brightness != 0 or contrast != 0:
            apply_image_adjustments(p, brightness=brightness, contrast=contrast)
        final_pages.append(p)

    if not final_pages:
        if allow_empty or (stop_event is not None and stop_event.is_set()):
            return []
        err_msg = (stderr or stdout or "").strip()
        raise RuntimeError(
            "Tidak ada halaman yang berhasil di-scan.\n"
            "Pastikan kertas sudah terpasang dan driver PaperStream IP (TWAIN) Fujitsu SP-1425 aktif.\n"
            + (f"\nDetail: {err_msg}" if err_msg else "")
        )
    return final_pages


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
