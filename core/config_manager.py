"""Configuration manager for Smart Scan & Document Classifier.

Handles:
- Document categories and their OCR classification keywords
- Manual addition/deletion of document types
- Output directory persistence with Stay (pin) vs One-Time behavior
- Fujitsu SP-1425 scanner defaults
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = APP_DIR / "config.json"

DEFAULT_CATEGORIES: dict[str, list[str]] = {
    "SK (Surat Keterangan)": [],
    "IPK": ["instruksi pencairan kredit"],
    "Ceklist": ["cek list", "ceklist"],
    "BA SK": [],
    "Asuransi": ["asuransi"],
    "PK": ["perjanjian kredit briguna"],
    "Riplay": ["riplay"],
    "Lainnya": [],
}

DEFAULT_CONFIG: dict[str, Any] = {
    "categories": DEFAULT_CATEGORIES,
    "stay_dir": str(Path.home() / "Documents" / "SmartScan_Output"),
    "stay_enabled": True,
    "create_person_subfolder": True,
    "classify_first_page_only": True,
    "scanner": {
        "driver": "twain",
        "device_name": "PaperStream IP SP-1425",
        "source": "Front Side (ADF)",  # Front Side (ADF) | Back Side (ADF) | Both Side (Duplex) | Flatbed
        "dpi": 200,
        "bitdepth": "color",  # color | gray | bw
        "naps2_path": "",
        "scan_pagesize": "Auto",  # Auto | a4 | legal | letter | a5
        "deskew": False,
        "skip_blank": True,
        "blank_threshold": 98.5,  # % white pixels to consider blank
        "brightness": 0,  # -50 .. +50
        "contrast": 0,  # -50 .. +50
        "auto_scan_delay": 1.5,  # seconds between continuous scans
    },
    "pdf": {
        "page_size": "Asli",  # Asli | A4 | F4
        "max_kb": 0,  # 0 = tanpa batas, e.g. 500 or 1024
    },
    "gmail": {
        "sender_email": "",
        "app_password": "",
        "default_to": "",
        "default_cc": "",
        "subject_prefix": "Berkas Dokumen",
    },
    "lan": {
        "display_name": os.environ.get("USERNAME", "User"),
        "auto_send_after_save": False,
        "selected_recipient": "",
        "contacts": [],  # list of {"name": "...", "target": "192.168.1.10" or "\\\\PC\\Share", "method": "auto|share|lmc"}
    },
}


class ConfigManager:
    def __init__(self, path: Path = CONFIG_PATH) -> None:
        self.path = path
        self.data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            cfg = json.loads(json.dumps(DEFAULT_CONFIG))
            self._save_dict(cfg)
            return cfg
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
        except Exception:
            loaded = json.loads(json.dumps(DEFAULT_CONFIG))

        # Ensure all default keys exist
        merged = json.loads(json.dumps(DEFAULT_CONFIG))
        for k, v in loaded.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v
        if "Lainnya" not in merged["categories"]:
            merged["categories"]["Lainnya"] = []
        return merged

    def _save_dict(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def save(self) -> None:
        self._save_dict(self.data)

    # --- Categories ---
    def get_category_names(self) -> list[str]:
        return list(self.data["categories"].keys())

    def get_categories(self) -> dict[str, list[str]]:
        return self.data["categories"]

    def add_category(self, name: str, keywords: list[str] | None = None) -> str:
        clean = name.strip()
        if not clean:
            raise ValueError("Nama tipe dokumen tidak boleh kosong.")
        kw = [k.strip().lower() for k in (keywords or []) if k.strip()]
        # Keep "Lainnya" at the end
        cats = self.data["categories"]
        lainnya = cats.pop("Lainnya", [])
        cats[clean] = kw
        cats["Lainnya"] = lainnya
        self.save()
        return clean

    def delete_category(self, name: str) -> bool:
        if name == "Lainnya" or name not in self.data["categories"]:
            return False
        del self.data["categories"][name]
        self.save()
        return True

    # --- Directory with Stay logic ---
    def get_stay_dir(self) -> str:
        return self.data.get("stay_dir") or str(Path.home() / "Documents" / "SmartScan_Output")

    def set_stay_dir(self, directory: str) -> None:
        if directory and directory.strip():
            self.data["stay_dir"] = os.path.normpath(directory.strip())
            self.save()

    def is_stay_enabled(self) -> bool:
        return bool(self.data.get("stay_enabled", True))

    def set_stay_enabled(self, enabled: bool) -> None:
        self.data["stay_enabled"] = bool(enabled)
        self.save()

    def get_create_person_subfolder(self) -> bool:
        return bool(self.data.get("create_person_subfolder", True))

    def set_create_person_subfolder(self, enabled: bool) -> None:
        self.data["create_person_subfolder"] = bool(enabled)
        self.save()
