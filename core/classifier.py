"""Ultra-lightweight local OCR & Document Classifier for 4 GB RAM laptops.

No LLM required:
- Uses RapidOCR (ONNX CPU, fast & accurate for Indonesian/English) with graceful fallback
  to Tesseract CLI if installed.
- Uses weighted keyword scoring + regex name extraction (< 0.05s per page, ~0 MB RAM).
"""

from __future__ import annotations

import gc
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class ClassificationResult:
    category: str
    score: float
    person_name: str
    extracted_text: str


class LocalDocumentClassifier:
    def __init__(self) -> None:
        self._rapid_ocr = None
        self._ocr_backend: Optional[str] = None

    def _init_ocr(self) -> str:
        if self._ocr_backend is not None:
            return self._ocr_backend
        try:
            from rapidocr_onnxruntime import RapidOCR

            self._rapid_ocr = RapidOCR()
            self._ocr_backend = "rapidocr"
            return self._ocr_backend
        except Exception:
            pass

        if shutil.which("tesseract") or Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe").exists():
            self._ocr_backend = "tesseract"
            return self._ocr_backend

        self._ocr_backend = "none"
        return self._ocr_backend

    def get_backend_name(self) -> str:
        return self._init_ocr()

    def extract_text(self, image_path: Path) -> str:
        """Run lightweight local OCR on a single page image."""
        backend = self._init_ocr()
        if backend == "rapidocr" and self._rapid_ocr is not None:
            try:
                result, _ = self._rapid_ocr(str(image_path))
                if not result:
                    return ""
                lines = [item[1] for item in result if len(item) >= 2 and item[1]]
                return "\n".join(lines)
            finally:
                gc.collect()

        if backend == "tesseract":
            exe = shutil.which("tesseract") or r"C:\Program Files\Tesseract-OCR\tesseract.exe"
            try:
                proc = subprocess.run(
                    [exe, str(image_path), "stdout", "-l", "ind+eng"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return proc.stdout or ""
            except Exception:
                return ""

        return ""

    def classify_text(
        self,
        text: str,
        categories: dict[str, list[str]],
        fallback_person: str = "",
    ) -> ClassificationResult:
        """Classify extracted OCR text into the best matching category and extract person name."""
        lower = text.lower()
        normalized = re.sub(r"\s+", " ", lower)

        best_cat = "Lainnya"
        best_score = 0.0

        for cat_name, keywords in categories.items():
            if cat_name == "Lainnya":
                continue
            score = 0.0
            # Direct category name match (word-boundary safe so short names like 'PK'
            # don't falsely match words like 'Bpk' or 'dampak')
            cname = cat_name.strip().lower()
            if keywords and self._term_in_text(cname, normalized):
                score += 2.0
            for kw in keywords:
                k = kw.strip().lower()
                if not k:
                    continue
                if self._term_in_text(k, normalized):
                    # Multi-word phrases are more specific than single words
                    weight = 3.0 if " " in k else 2.0
                    score += weight
            if score > best_score:
                best_score = score
                best_cat = cat_name

        person = self._extract_person_name(text) or fallback_person.strip()
        return ClassificationResult(
            category=best_cat,
            score=best_score,
            person_name=person,
            extracted_text=text,
        )

    def classify_image(
        self,
        image_path: Path,
        categories: dict[str, list[str]],
        fallback_person: str = "",
    ) -> ClassificationResult:
        text = self.extract_text(image_path)
        return self.classify_text(text, categories, fallback_person=fallback_person)

    @staticmethod
    def _term_in_text(term: str, normalized_text: str) -> bool:
        if not term:
            return False
        if len(term) <= 4:
            return re.search(rf"\b{re.escape(term)}\b", normalized_text) is not None
        return term in normalized_text

    @staticmethod
    def _extract_person_name(text: str) -> str:
        """Extract person name from common Indonesian office/ID document patterns."""
        patterns = [
            r"(?:nama\s*lengkap|nama\s*karyawan|nama\s*pegawai|nama)\s*[:\-]\s*([A-Za-z][A-Za-z\s\.,']{2,45})",
            r"(?:kepada\s*yth\.?|yth\.?)\s*[:\-]?\s*(?:bpk\.?|ibu\.?|sdr\.?)?\s*([A-Za-z][A-Za-z\s\.,']{2,45})",
        ]
        for line in text.splitlines():
            clean_line = line.strip()
            for pat in patterns:
                m = re.search(pat, clean_line, flags=re.IGNORECASE)
                if m:
                    candidate = m.group(1).strip(" .,-:")
                    # Strip trailing common field labels if OCR merged columns
                    candidate = re.split(
                        r"\b(nik|nip|tempat|tgl|tanggal|alamat|jabatan|jenis|status)\b",
                        candidate,
                        flags=re.IGNORECASE,
                    )[0].strip(" .,-:")
                    if 2 <= len(candidate) <= 45:
                        return candidate.title()
        return ""
