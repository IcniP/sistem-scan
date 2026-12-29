"""Gmail Draft Composer (Option 1: IMAP Append to Gmail Drafts + Open in Browser).

Uses only Python standard library (imaplib, email, ssl, webbrowser):
- Zero extra dependencies, zero extra RAM overhead.
- Automatically detects localized Gmail Drafts mailbox via IMAP \\Drafts attribute
  (works for both English '[Gmail]/Drafts' and Indonesian '[Gmail]/Draf').
"""

from __future__ import annotations

import imaplib
import re
import ssl
import time
import webbrowser
from email.message import EmailMessage
from pathlib import Path


GMAIL_IMAP_HOST = "imap.gmail.com"
GMAIL_IMAP_PORT = 993
GMAIL_DRAFTS_URL = "https://mail.google.com/mail/u/0/#drafts"
GMAIL_MAX_ATTACH_MB = 24.0


def collect_pdfs_from_folder(folder: str | Path) -> list[Path]:
    """Return all PDF files inside a completed folder (sorted by name)."""
    p = Path(folder)
    if not p.is_dir():
        return []
    return sorted(
        [f for f in p.iterdir() if f.is_file() and f.suffix.lower() == ".pdf"],
        key=lambda x: x.name.lower(),
    )


def total_size_mb(files: list[Path]) -> float:
    total_bytes = sum(f.stat().st_size for f in files if f.exists())
    return total_bytes / (1024 * 1024)


def build_default_body(folder_name: str, pdf_files: list[Path]) -> str:
    doc_lines = "\n".join(f"{idx}. {f.name}" for idx, f in enumerate(pdf_files, start=1))
    return (
        "Halo,\n\n"
        f"Berikut terlampir berkas dokumen hasil scan untuk {folder_name}:\n\n"
        f"{doc_lines}\n\n"
        "Terima kasih."
    )


def build_email_message(
    sender_email: str,
    to_addrs: str,
    subject: str,
    body: str,
    attachments: list[Path],
    cc_addrs: str = "",
) -> EmailMessage:
    """Create an RFC-compliant EmailMessage with all PDF attachments."""
    msg = EmailMessage()
    msg["From"] = sender_email.strip()
    if to_addrs.strip():
        msg["To"] = to_addrs.strip()
    if cc_addrs.strip():
        msg["Cc"] = cc_addrs.strip()
    msg["Subject"] = subject.strip() or "Berkas Dokumen"
    msg.set_content(body)

    for pdf_path in attachments:
        if not pdf_path.exists():
            continue
        data = pdf_path.read_bytes()
        msg.add_attachment(
            data,
            maintype="application",
            subtype="pdf",
            filename=pdf_path.name,
        )
    return msg


def _find_drafts_mailbox(imap: imaplib.IMAP4_SSL) -> str:
    """Detect the exact Gmail Drafts folder name regardless of account language."""
    status, mailboxes = imap.list()
    if status == "OK" and mailboxes:
        for raw in mailboxes:
            line = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else str(raw)
            if "\\Drafts" in line or "\\drafts" in line.lower():
                # Extract mailbox name after the delimiter (last quoted or space-separated token)
                m = re.search(r'"([^"]+)"\s*$', line)
                if m:
                    return m.group(1)
                parts = line.rsplit(" ", 1)
                if len(parts) == 2:
                    return parts[1].strip('"')
    return "[Gmail]/Drafts"


def save_draft_to_gmail(
    gmail_address: str,
    app_password: str,
    msg: EmailMessage,
) -> str:
    """Upload the composed EmailMessage directly into the user's Gmail Drafts folder."""
    email_clean = gmail_address.strip()
    pwd_clean = re.sub(r"\s+", "", app_password.strip())

    if not email_clean or "@" not in email_clean:
        raise ValueError("Alamat Email Gmail pengirim belum diisi dengan benar.")
    if not pwd_clean:
        raise ValueError(
            "App Password Gmail belum diisi.\n"
            "Buat App Password (16 huruf) di: myaccount.google.com/apppasswords"
        )

    ctx = ssl.create_default_context()
    with imaplib.IMAP4_SSL(GMAIL_IMAP_HOST, GMAIL_IMAP_PORT, ssl_context=ctx) as imap:
        try:
            imap.login(email_clean, pwd_clean)
        except imaplib.IMAP4.error as exc:
            raise RuntimeError(
                "Gagal login ke Gmail.\n"
                "Pastikan:\n"
                "1. Verifikasi 2 Langkah (2FA) di akun Google sudah aktif.\n"
                "2. Gunakan 'App Password' (16 huruf), bukan password login biasa.\n"
                "3. IMAP aktif di pengaturan Gmail.\n\n"
                f"Detail: {exc}"
            ) from exc

        drafts_box = _find_drafts_mailbox(imap)
        # Quote mailbox name if it contains spaces or brackets
        box_arg = f'"{drafts_box}"' if not drafts_box.startswith('"') else drafts_box
        status, resp = imap.append(
            box_arg,
            "\\Draft",
            imaplib.Time2Internaldate(time.time()),
            msg.as_bytes(),
        )
        if status != "OK":
            raise RuntimeError(f"Gagal menyimpan Draft ke Gmail ({drafts_box}): {resp}")
        return drafts_box


def open_gmail_drafts_in_browser() -> None:
    webbrowser.open(GMAIL_DRAFTS_URL)
