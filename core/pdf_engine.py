"""PDF assembly, page manipulation, preview rendering, and size optimization using PyMuPDF."""

from __future__ import annotations

import gc
import io
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
from PIL import Image


# Standard page sizes in PDF points (1 inch = 72 pt, 1 mm = 72 / 25.4 pt)
MM_TO_PT = 72.0 / 25.4
PAGE_SIZES_PT: dict[str, tuple[float, float] | None] = {
    "Asli": None,
    "A4": (210 * MM_TO_PT, 297 * MM_TO_PT),
    "F4": (215 * MM_TO_PT, 330 * MM_TO_PT),
    "Letter": (215.9 * MM_TO_PT, 279.4 * MM_TO_PT),
}


@dataclass
class DocumentGroup:
    doc_id: str
    category: str
    person_name: str = ""
    pages: list[Path] = field(default_factory=list)
    rotations: list[int] = field(default_factory=list)  # degrees per page (0, 90, 180, 270)
    custom_filename: str = ""
    ocr_preview: str = ""

    def add_page(self, page_path: Path, rotation: int = 0) -> None:
        self.pages.append(page_path)
        self.rotations.append(rotation % 360)

    def rotate_page(self, index: int, delta: int = 90) -> None:
        if 0 <= index < len(self.rotations):
            self.rotations[index] = (self.rotations[index] + delta) % 360

    def remove_page(self, index: int) -> None:
        if 0 <= index < len(self.pages):
            self.pages.pop(index)
            self.rotations.pop(index)

    def suggested_filename(self) -> str:
        if self.custom_filename.strip():
            base = sanitize_filename(self.custom_filename.strip())
        elif self.person_name.strip():
            base = sanitize_filename(f"{self.person_name.strip()}_{self.category}")
        else:
            base = sanitize_filename(self.category)
        if not base.lower().endswith(".pdf"):
            base += ".pdf"
        return base


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", name)
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._ ")
    return cleaned or "Dokumen"


def render_page_for_preview(
    page_path: Path,
    rotation: int = 0,
    max_width: int = 620,
    max_height: int = 760,
) -> Image.Image:
    """Load a page image, apply rotation, and resize cleanly for Tkinter preview."""
    with Image.open(page_path) as img:
        rgb = img.convert("RGB")
        if rotation % 360 != 0:
            # PIL rotate is counter-clockwise, so negate for clockwise rotation
            rgb = rgb.rotate(-(rotation % 360), expand=True)
        rgb.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
        return rgb


def build_pdf_from_group(
    group: DocumentGroup,
    output_path: Path,
    page_size_name: str = "Asli",
    max_kb: int = 0,
) -> Path:
    """Build a PDF from a DocumentGroup with optional page sizing and target KB compression."""
    if not group.pages:
        raise ValueError("Dokumen tidak memiliki halaman untuk disimpan.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Avoid overwriting existing file silently: append counter if exists
    final_path = _unique_path(output_path)

    if max_kb and max_kb > 0:
        # Iteratively lower JPEG quality / scale until file fits under max_kb
        presets = [
            (85, 1.0),
            (72, 0.9),
            (60, 0.8),
            (50, 0.7),
            (40, 0.6),
            (32, 0.5),
            (25, 0.4),
        ]
        last_bytes = b""
        for quality, scale in presets:
            last_bytes = _compile_pdf_bytes(
                group, page_size_name=page_size_name, jpeg_quality=quality, scale=scale
            )
            if len(last_bytes) <= max_kb * 1024:
                break
        final_path.write_bytes(last_bytes)
    else:
        pdf_bytes = _compile_pdf_bytes(
            group, page_size_name=page_size_name, jpeg_quality=88, scale=1.0
        )
        final_path.write_bytes(pdf_bytes)

    gc.collect()
    return final_path


def _compile_pdf_bytes(
    group: DocumentGroup,
    page_size_name: str = "Asli",
    jpeg_quality: int = 85,
    scale: float = 1.0,
) -> bytes:
    target_pt = PAGE_SIZES_PT.get(page_size_name)
    doc = fitz.open()
    try:
        for idx, page_path in enumerate(group.pages):
            rot = group.rotations[idx] if idx < len(group.rotations) else 0
            with Image.open(page_path) as img:
                rgb = img.convert("RGB")
                if rot % 360 != 0:
                    rgb = rgb.rotate(-(rot % 360), expand=True)
                if scale < 0.99:
                    new_w = max(200, int(rgb.width * scale))
                    new_h = max(200, int(rgb.height * scale))
                    rgb = rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)

                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
                img_bytes = buf.getvalue()
                w_px, h_px = rgb.size

            if target_pt is None:
                # Preserve aspect ratio at 150-200 DPI equivalent
                page_w = w_px * 72.0 / 200.0
                page_h = h_px * 72.0 / 200.0
                page = doc.new_page(width=page_w, height=page_h)
                page.insert_image(fitz.Rect(0, 0, page_w, page_h), stream=img_bytes)
            else:
                pw, ph = target_pt
                # Auto-orient landscape image on landscape page
                if w_px > h_px and pw < ph:
                    pw, ph = ph, pw
                page = doc.new_page(width=pw, height=ph)
                # Fit image inside page with small 10pt margin
                margin = 10.0
                avail_w = pw - 2 * margin
                avail_h = ph - 2 * margin
                ratio = min(avail_w / w_px, avail_h / h_px)
                draw_w = w_px * ratio
                draw_h = h_px * ratio
                x0 = (pw - draw_w) / 2.0
                y0 = (ph - draw_h) / 2.0
                page.insert_image(
                    fitz.Rect(x0, y0, x0 + draw_w, y0 + draw_h),
                    stream=img_bytes,
                )

        return doc.tobytes(garbage=4, deflate=True)
    finally:
        doc.close()


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    counter = 2
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def resolve_output_path(
    base_dir: str,
    group: DocumentGroup,
    create_person_subfolder: bool = True,
) -> Path:
    root = Path(base_dir)
    if create_person_subfolder and group.person_name.strip():
        folder = root / sanitize_filename(group.person_name.strip())
    else:
        folder = root
    return folder / group.suggested_filename()
