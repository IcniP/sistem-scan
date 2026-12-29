"""LAN & LAN Messenger 1.2.35 Discovery + Direct Folder Transfer Module.

Uses only Python standard library (zero extra RAM/dependencies):
1. Discovers recipients from:
   - Live LAN Messenger 1.2.35 UDP presence packets (239.255.100.100:50000, passive SO_REUSEADDR)
   - LAN Messenger 1.2.35 local config/history files (%APPDATA%\\LAN Messenger)
   - Live SmartScanClassifier peers on the LAN (UDP port 50555)
   - Saved/manual LAN contacts (IP or \\\\Hostname\\SharedFolder)
2. Sends an entire folder of PDFs automatically via:
   - Direct TCP transfer to another SmartScanClassifier peer (port 50556)
   - Direct copy to a Windows LAN Shared Folder (\\\\PC\\Share)
   - Clipboard (CF_HDROP) + launch LAN Messenger 1.2.35 (lmc.exe) fallback so user just presses Ctrl+V
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


SMARTSCAN_UDP_PORT = 50555
SMARTSCAN_TCP_PORT = 50556
LMC_MCAST_GROUP = "239.255.100.100"
LMC_UDP_PORT = 50000

COMMON_LMC_PATHS = [
    r"C:\Program Files (x86)\LAN Messenger\lmc.exe",
    r"C:\Program Files\LAN Messenger\lmc.exe",
    r"D:\Program Files\LAN Messenger\lmc.exe",
]


@dataclass
class LanRecipient:
    name: str
    address: str  # IP, hostname, or \\PC\Share
    source: str  # "SmartScan LAN" | "LAN Messenger" | "Kontak LAN"
    tcp_port: int = SMARTSCAN_TCP_PORT
    last_seen: float = 0.0

    def display_label(self) -> str:
        addr_part = f" ({self.address})" if self.address else ""
        return f"{self.name}{addr_part} [{self.source}]"


def find_lmc_exe() -> str | None:
    for p in COMMON_LMC_PATHS:
        if os.path.isfile(p):
            return p
    return shutil.which("lmc.exe")


def read_lmc_local_users() -> list[LanRecipient]:
    """Read known user names from LAN Messenger 1.2.35 local AppData files (if present)."""
    found: dict[str, LanRecipient] = {}
    roots = [
        Path(os.environ.get("APPDATA", "")) / "LAN Messenger",
        Path(os.environ.get("LOCALAPPDATA", "")) / "LAN Messenger",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for xml_file in root.glob("*.xml"):
            try:
                tree = ET.parse(xml_file)
                for elem in tree.iter():
                    tag = elem.tag.lower()
                    if tag in {"user", "contact", "item"}:
                        uname = (
                            elem.attrib.get("name")
                            or elem.attrib.get("userName")
                            or (elem.text or "").strip()
                        )
                        addr = elem.attrib.get("address") or elem.attrib.get("ip") or ""
                        if uname and len(uname) <= 60 and uname.lower() not in found:
                            found[uname.lower()] = LanRecipient(
                                name=uname,
                                address=addr,
                                source="LAN Messenger",
                            )
            except Exception:
                pass
        # Also scan lmc.ini if present for recently seen user entries
        ini_file = root / "lmc.ini"
        if ini_file.is_file():
            try:
                txt = ini_file.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r"(?:userName|UserName)\s*=\s*([^\r\n]+)", txt):
                    uname = m.group(1).strip()
                    if uname and uname.lower() not in found:
                        found[uname.lower()] = LanRecipient(
                            name=uname,
                            address="",
                            source="LAN Messenger",
                        )
            except Exception:
                pass
    return list(found.values())


def copy_files_to_windows_clipboard(paths: list[Path]) -> bool:
    """Copy real files/folder to Windows Explorer clipboard (CF_HDROP) via PowerShell."""
    valid = [str(p.resolve()) for p in paths if p.exists()]
    if not valid:
        return False
    ps_list = ", ".join("'" + s.replace("'", "''") + "'" for s in valid)
    ps_cmd = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$col = New-Object System.Collections.Specialized.StringCollection; "
        f"$col.AddRange([string[]]@({ps_list})); "
        "[System.Windows.Forms.Clipboard]::SetFileDropList($col)"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except Exception:
        return False


def send_folder_via_tcp(
    target_ip: str,
    folder_path: Path,
    sender_name: str,
    port: int = SMARTSCAN_TCP_PORT,
    timeout: float = 15.0,
) -> int:
    """Send all PDF files inside `folder_path` to a SmartScanClassifier peer over LAN TCP."""
    files = sorted(
        [f for f in folder_path.iterdir() if f.is_file() and f.suffix.lower() == ".pdf"],
        key=lambda x: x.name.lower(),
    )
    if not files:
        raise ValueError("Folder tidak memiliki file PDF untuk dikirim.")

    manifest = {
        "sender": sender_name or os.environ.get("USERNAME", "User"),
        "folder_name": folder_path.name,
        "files": [{"name": f.name, "size": f.stat().st_size} for f in files],
    }
    header_bytes = json.dumps(manifest, ensure_ascii=False).encode("utf-8")

    with socket.create_connection((target_ip, port), timeout=timeout) as sock:
        sock.sendall(struct.pack("!I", len(header_bytes)))
        sock.sendall(header_bytes)
        for f in files:
            with open(f, "rb") as fp:
                while True:
                    chunk = fp.read(65536)
                    if not chunk:
                        break
                    sock.sendall(chunk)
        # Wait for simple "OK" ack
        ack = sock.recv(16)
        if not ack.startswith(b"OK"):
            raise RuntimeError("Penerima tidak mengonfirmasi penerimaan file.")
    return len(files)


def send_folder_to_share(share_path: str, folder_path: Path) -> Path:
    """Copy an entire folder of PDFs to a Windows LAN Shared Folder (\\\\PC\\Share)."""
    dest_root = Path(share_path)
    if not dest_root.exists():
        raise FileNotFoundError(
            f"Shared folder LAN tidak dapat diakses:\n{share_path}\n"
            "Pastikan PC tujuan menyala dan folder sudah di-share di LAN."
        )
    target_dir = dest_root / folder_path.name
    target_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for f in folder_path.iterdir():
        if f.is_file() and f.suffix.lower() == ".pdf":
            shutil.copy2(f, target_dir / f.name)
            copied += 1
    if copied == 0:
        raise ValueError("Tidak ada file PDF di folder untuk disalin.")
    return target_dir


class LanService:
    """Lightweight background LAN discovery & folder receiver (SmartScan + LAN Messenger 1.2.35)."""

    def __init__(
        self,
        display_name: str,
        receive_base_dir_getter: Callable[[], str],
        on_folder_received: Optional[Callable[[str, Path, int], None]] = None,
    ) -> None:
        self.display_name = display_name or os.environ.get("USERNAME", "User")
        self.receive_base_dir_getter = receive_base_dir_getter
        self.on_folder_received = on_folder_received
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._peers: dict[str, LanRecipient] = {}
        self._local_ips = self._get_local_ips()

    @staticmethod
    def _get_local_ips() -> set[str]:
        ips = {"127.0.0.1"}
        try:
            hostname = socket.gethostname()
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                ips.add(info[4][0])
        except Exception:
            pass
        return ips

    def start(self) -> None:
        self._stop.clear()
        # Preload known LAN Messenger local users
        for u in read_lmc_local_users():
            self._upsert_peer(u)

        threading.Thread(target=self._smartscan_beacon_loop, daemon=True).start()
        threading.Thread(target=self._smartscan_listener_loop, daemon=True).start()
        threading.Thread(target=self._lmc_passive_listener_loop, daemon=True).start()
        threading.Thread(target=self._tcp_receiver_loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _upsert_peer(self, peer: LanRecipient) -> None:
        key = f"{peer.name.lower()}|{peer.address.lower()}"
        with self._lock:
            self._peers[key] = peer

    def get_recipients(self, saved_contacts: list[dict] | None = None) -> list[LanRecipient]:
        now = time.time()
        result: list[LanRecipient] = []
        seen_keys: set[str] = set()

        # 1. Saved manual contacts first (highest priority)
        for c in saved_contacts or []:
            name = str(c.get("name", "")).strip()
            target = str(c.get("target", "")).strip()
            if name:
                rec = LanRecipient(name=name, address=target, source="Kontak LAN", last_seen=now)
                result.append(rec)
                seen_keys.add(f"{name.lower()}|{target.lower()}")

        # 2. Live discovered peers (SmartScan LAN & LAN Messenger 1.2.35)
        with self._lock:
            for k, p in list(self._peers.items()):
                # Keep LMC static entries (last_seen == 0) or recently seen peers (< 5 min)
                if p.last_seen > 0 and (now - p.last_seen) > 300:
                    continue
                if k not in seen_keys:
                    result.append(p)
                    seen_keys.add(k)

        return result

    def _smartscan_beacon_loop(self) -> None:
        """Broadcast this PC's SmartScan presence every 5 seconds on LAN."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            payload = json.dumps(
                {
                    "app": "SmartScanClassifier",
                    "name": self.display_name,
                    "host": socket.gethostname(),
                    "port": SMARTSCAN_TCP_PORT,
                }
            ).encode("utf-8")
            while not self._stop.is_set():
                try:
                    sock.sendto(payload, ("255.255.255.255", SMARTSCAN_UDP_PORT))
                except Exception:
                    pass
                self._stop.wait(5.0)
        finally:
            sock.close()

    def _smartscan_listener_loop(self) -> None:
        """Listen for other SmartScanClassifier PCs on the LAN."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", SMARTSCAN_UDP_PORT))
            sock.settimeout(2.0)
            while not self._stop.is_set():
                try:
                    data, addr = sock.recvfrom(4096)
                    ip = addr[0]
                    if ip in self._local_ips:
                        continue
                    info = json.loads(data.decode("utf-8", errors="ignore"))
                    if info.get("app") == "SmartScanClassifier":
                        name = str(info.get("name") or info.get("host") or ip)
                        self._upsert_peer(
                            LanRecipient(
                                name=name,
                                address=ip,
                                source="SmartScan LAN",
                                tcp_port=int(info.get("port", SMARTSCAN_TCP_PORT)),
                                last_seen=time.time(),
                            )
                        )
                except socket.timeout:
                    continue
                except Exception:
                    continue
        except Exception:
            pass
        finally:
            sock.close()

    def _lmc_passive_listener_loop(self) -> None:
        """Passively listen to LAN Messenger 1.2.35 UDP multicast presence packets."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", LMC_UDP_PORT))
            mreq = struct.pack("4sl", socket.inet_aton(LMC_MCAST_GROUP), socket.INADDR_ANY)
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except Exception:
                pass
            sock.settimeout(2.0)

            while not self._stop.is_set():
                try:
                    data, addr = sock.recvfrom(8192)
                    ip = addr[0]
                    if ip in self._local_ips:
                        continue
                    txt = data.decode("utf-8", errors="ignore")
                    # Parse LAN Messenger 1.2.35 XML <userName> or <name> tag
                    m_user = re.search(r"<userName>([^<]+)</userName>", txt, re.IGNORECASE)
                    if not m_user:
                        m_user = re.search(r"<name>([^<]+)</name>", txt, re.IGNORECASE)
                    if m_user:
                        uname = m_user.group(1).strip()
                        if uname:
                            self._upsert_peer(
                                LanRecipient(
                                    name=uname,
                                    address=ip,
                                    source="LAN Messenger",
                                    last_seen=time.time(),
                                )
                            )
                except socket.timeout:
                    continue
                except Exception:
                    continue
        except Exception:
            pass
        finally:
            sock.close()

    def _tcp_receiver_loop(self) -> None:
        """Receive incoming PDF folders sent from another SmartScanClassifier on LAN."""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("", SMARTSCAN_TCP_PORT))
            srv.listen(5)
            srv.settimeout(2.0)
            while not self._stop.is_set():
                try:
                    conn, _addr = srv.accept()
                except socket.timeout:
                    continue
                except Exception:
                    continue
                threading.Thread(
                    target=self._handle_incoming_client, args=(conn,), daemon=True
                ).start()
        except Exception:
            pass
        finally:
            srv.close()

    def _handle_incoming_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(30.0)
            raw_len = self._recv_exact(conn, 4)
            if not raw_len:
                return
            header_len = struct.unpack("!I", raw_len)[0]
            if header_len <= 0 or header_len > 1_000_000:
                return
            header_bytes = self._recv_exact(conn, header_len)
            manifest = json.loads(header_bytes.decode("utf-8"))

            sender = re.sub(r'[<>:"/\\|?*]+', "_", str(manifest.get("sender", "Rekan")))
            folder_name = re.sub(r'[<>:"/\\|?*]+', "_", str(manifest.get("folder_name", "Kiriman")))
            base = Path(self.receive_base_dir_getter())
            dest_dir = base / "Diterima_LAN" / sender / folder_name
            dest_dir.mkdir(parents=True, exist_ok=True)

            count = 0
            for fmeta in manifest.get("files", []):
                fname = Path(str(fmeta.get("name", f"file_{count+1}.pdf"))).name
                fsize = int(fmeta.get("size", 0))
                out_path = dest_dir / fname
                remaining = fsize
                with open(out_path, "wb") as fp:
                    while remaining > 0:
                        chunk = conn.recv(min(65536, remaining))
                        if not chunk:
                            break
                        fp.write(chunk)
                        remaining -= len(chunk)
                count += 1

            conn.sendall(b"OK")
            if self.on_folder_received:
                self.on_folder_received(sender, dest_dir, count)
        except Exception:
            pass
        finally:
            conn.close()

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)
