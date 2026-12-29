"""本机路径和进程读取。macOS 与 Windows 分开实现，不把凭证写进仓库。"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
CREATE_NO_WINDOW = 0x08000000


def home() -> Path:
    return Path.home()


def cc_switch_db() -> Path:
    override = os.environ.get("CC_SWITCH_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser() / "cc-switch.db"
    return home() / ".cc-switch" / "cc-switch.db"


def cc_switch_providers_dir() -> Path:
    return cc_switch_db().parent / "providers"


def claude_settings_path() -> Path:
    return home() / ".claude" / "settings.json"


def claude_code_router_config() -> Path:
    return home() / ".claude-code-router" / "config.json"


def claude_desktop_config_path() -> Path:
    if IS_WINDOWS:
        appdata = Path(os.environ.get("APPDATA") or (home() / "AppData" / "Roaming"))
        return appdata / "Claude" / "claude_desktop_config.json"
    return home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"


def codex_config_path() -> Path:
    return home() / ".codex" / "config.toml"


def codex_auth_path() -> Path:
    return home() / ".codex" / "auth.json"


def cursor_sdk_auth_path() -> Path:
    return home() / ".cursor" / "sdk" / "auth.json"


def cursor_state_db() -> Path:
    if IS_WINDOWS:
        appdata = Path(os.environ.get("APPDATA") or (home() / "AppData" / "Roaming"))
        return appdata / "Cursor" / "User" / "globalStorage" / "state.vscdb"
    return home() / "Library" / "Application Support" / "Cursor" / "User" / "globalStorage" / "state.vscdb"


def workbuddy_endpoint() -> Path:
    return home() / ".workbuddy" / "wbipc" / "endpoint.json"


def chrome_cookie_roots() -> tuple[tuple[str, str, Path], ...]:
    if IS_WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA") or (home() / "AppData" / "Local"))
        return (
            ("Chrome", "Chrome Safe Storage", local / "Google" / "Chrome" / "User Data"),
            ("Microsoft Edge", "Microsoft Edge Safe Storage", local / "Microsoft" / "Edge" / "User Data"),
            ("Brave", "Brave Safe Storage", local / "BraveSoftware" / "Brave-Browser" / "User Data"),
            ("Chromium", "Chromium Safe Storage", local / "Chromium" / "User Data"),
        )
    return (
        ("Chrome", "Chrome Safe Storage", home() / "Library/Application Support/Google/Chrome"),
        ("Microsoft Edge", "Microsoft Edge Safe Storage", home() / "Library/Application Support/Microsoft Edge"),
        ("Brave", "Brave Safe Storage", home() / "Library/Application Support/BraveSoftware/Brave-Browser"),
        ("Chromium", "Chromium Safe Storage", home() / "Library/Application Support/Chromium"),
    )


def safari_cookie_paths() -> tuple[Path, ...]:
    if IS_WINDOWS:
        return ()
    return (
        home() / "Library/Containers/com.apple.Safari/Data/Library/Cookies/Cookies.binarycookies",
        home() / "Library/Cookies/Cookies.binarycookies",
    )


def codex_bin_candidates() -> tuple[Path, ...]:
    rows = [
        home() / ".local" / "bin" / "codex",
        home() / ".local" / "bin" / "codex.exe",
        home() / ".local" / "bin" / "codex.cmd",
    ]
    if IS_WINDOWS:
        appdata = Path(os.environ.get("APPDATA") or (home() / "AppData" / "Roaming"))
        rows.extend(
            [
                appdata / "npm" / "codex.cmd",
                appdata / "npm" / "codex.exe",
                home() / "AppData" / "Local" / "Programs" / "codex" / "codex.exe",
            ]
        )
    else:
        rows.extend([Path("/opt/homebrew/bin/codex"), Path("/usr/local/bin/codex")])
    return tuple(rows)


def sqlite_ro_uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def run_hidden(cmd: list[str], timeout: int = 8) -> subprocess.CompletedProcess:
    kwargs = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
    }
    if IS_WINDOWS:
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run(cmd, **kwargs)


def read_cursor_keychain_token() -> str:
    if not IS_MAC:
        return ""
    try:
        proc = run_hidden(
            ["security", "find-generic-password", "-a", "cursor-user", "-s", "cursor-access-token", "-w"]
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    token = (proc.stdout or "").strip()
    if proc.returncode == 0 and token:
        return token
    return ""


def mac_chrome_safe_storage_password(account: str, service: str) -> str:
    if not IS_MAC:
        return ""
    try:
        proc = run_hidden(["security", "find-generic-password", "-w", "-a", account, "-s", service])
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def _dpapi_unprotect(data: bytes) -> bytes | None:
    if not IS_WINDOWS or not data:
        return None

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in = DATA_BLOB(len(data), ctypes.create_string_buffer(data, len(data)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    ):
        return None
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def windows_chrome_aes_key(root: Path) -> bytes | None:
    state_path = root / "Local State"
    if not state_path.exists():
        return None
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
        encrypted = base64.b64decode((payload.get("os_crypt") or {}).get("encrypted_key") or "")
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if encrypted.startswith(b"DPAPI"):
        encrypted = encrypted[5:]
    return _dpapi_unprotect(encrypted)


def _bcrypt_aes_gcm_decrypt(key: bytes, nonce: bytes, data: bytes) -> bytes | None:
    if not IS_WINDOWS or len(data) < 16:
        return None
    bcrypt = ctypes.windll.bcrypt
    aes = ctypes.c_void_p()
    key_handle = ctypes.c_void_p()
    status = bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(aes), "AES", None, 0)
    if status != 0:
        return None
    try:
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        status = bcrypt.BCryptSetProperty(aes, "ChainingMode", mode, ctypes.sizeof(mode), 0)
        if status != 0:
            return None
        status = bcrypt.BCryptGenerateSymmetricKey(aes, ctypes.byref(key_handle), None, 0, key, len(key), 0)
        if status != 0:
            return None
        cipher = data[:-16]
        tag = data[-16:]

        class BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.ULONG),
                ("dwInfoVersion", wintypes.ULONG),
                ("pbNonce", ctypes.POINTER(ctypes.c_char)),
                ("cbNonce", wintypes.ULONG),
                ("pbAuthData", ctypes.POINTER(ctypes.c_char)),
                ("cbAuthData", wintypes.ULONG),
                ("pbTag", ctypes.POINTER(ctypes.c_char)),
                ("cbTag", wintypes.ULONG),
                ("pbMacContext", ctypes.POINTER(ctypes.c_char)),
                ("cbMacContext", wintypes.ULONG),
                ("cbAAD", wintypes.ULONG),
                ("cbData", ctypes.c_ulonglong),
                ("dwFlags", wintypes.ULONG),
            ]

        nonce_buf = ctypes.create_string_buffer(nonce, len(nonce))
        tag_buf = ctypes.create_string_buffer(tag, len(tag))
        info = BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO()
        info.cbSize = ctypes.sizeof(info)
        info.dwInfoVersion = 1
        info.pbNonce = ctypes.cast(nonce_buf, ctypes.POINTER(ctypes.c_char))
        info.cbNonce = len(nonce)
        info.pbTag = ctypes.cast(tag_buf, ctypes.POINTER(ctypes.c_char))
        info.cbTag = len(tag)
        out = ctypes.create_string_buffer(len(cipher))
        out_len = wintypes.ULONG(0)
        status = bcrypt.BCryptDecrypt(
            key_handle,
            cipher,
            len(cipher),
            ctypes.byref(info),
            None,
            0,
            out,
            len(cipher),
            ctypes.byref(out_len),
            0,
        )
        if status != 0:
            return None
        return out.raw[: out_len.value]
    finally:
        if key_handle:
            bcrypt.BCryptDestroyKey(key_handle)
        bcrypt.BCryptCloseAlgorithmProvider(aes, 0)


def decrypt_windows_chrome_cookie(encrypted: bytes, key: bytes | None) -> str | None:
    if not encrypted or not key:
        return None
    if not (encrypted.startswith(b"v10") or encrypted.startswith(b"v11") or encrypted.startswith(b"v20")):
        try:
            return encrypted.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if len(encrypted) < 31:
        return None
    plain = _bcrypt_aes_gcm_decrypt(key, encrypted[3:15], encrypted[15:])
    if not plain:
        return None
    for candidate in (plain, plain[32:] if len(plain) > 32 else b""):
        try:
            text = candidate.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if text:
            return text
    return None


def list_antigravity_processes() -> list[tuple[int, str]]:
    found = []
    if IS_WINDOWS:
        command = (
            "Get-CimInstance Win32_Process | "
            "Where-Object { $_.CommandLine -and $_.CommandLine -match 'language_server' -and $_.CommandLine -match 'antigravity' } | "
            "ForEach-Object { '{0}`t{1}' -f $_.ProcessId, $_.CommandLine }"
        )
        try:
            proc = run_hidden(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                timeout=12,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        lines = (proc.stdout or "").splitlines()
        for line in lines:
            pid_text, _, cmdline = line.partition("\t")
            try:
                found.append((int(pid_text.strip()), cmdline.strip()))
            except ValueError:
                continue
        return found
    try:
        proc = run_hidden(["ps", "-ax", "-o", "pid=,command="])
    except (OSError, subprocess.TimeoutExpired):
        return []
    for line in (proc.stdout or "").splitlines():
        text = line.strip()
        if not text:
            continue
        pid_text, _, command = text.partition(" ")
        low = command.lower()
        if "language_server" not in low or "antigravity" not in low:
            continue
        try:
            found.append((int(pid_text), command))
        except ValueError:
            continue
    return found


def csrf_from_command(command: str) -> str:
    match = re.search(r"--csrf_token(?:=|\s+)(\S+)", command or "")
    return match.group(1).strip("\"'") if match else ""


def antigravity_csrf(pid: int, command: str = "") -> str:
    token = csrf_from_command(command)
    if token:
        return token
    if IS_WINDOWS:
        return ""
    try:
        proc = run_hidden(["ps", "eww", "-p", str(pid)])
    except (OSError, subprocess.TimeoutExpired):
        return ""
    match = re.search(r"ANTIGRAVITY_SERVER_CSRF_TOKEN=(\S+)", proc.stdout or "")
    return match.group(1) if match else ""


def antigravity_ports(pid: int) -> list[int]:
    ports = []
    if IS_WINDOWS:
        try:
            proc = run_hidden(["netstat", "-ano", "-p", "tcp"], timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            return []
        for line in (proc.stdout or "").splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[0].upper() != "TCP":
                continue
            if parts[-1] != str(pid) or parts[-2].upper() != "LISTENING":
                continue
            host, _, port_text = parts[1].rpartition(":")
            if host not in {"127.0.0.1", "0.0.0.0", "[::1]", "[::]"}:
                continue
            try:
                ports.append(int(port_text))
            except ValueError:
                continue
        return ports
    try:
        proc = run_hidden(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"])
    except (OSError, subprocess.TimeoutExpired):
        return []
    for line in (proc.stdout or "").splitlines():
        match = re.search(r"127\.0\.0\.1:(\d+)\s+\(LISTEN\)", line)
        if match:
            ports.append(int(match.group(1)))
    return ports


def find_codex_bin() -> str:
    for name in ("codex", "codex.cmd", "codex.exe"):
        found = shutil.which(name)
        if found:
            return found
    for path in codex_bin_candidates():
        if path.exists():
            return str(path)
    return ""


def port_in_use(port: int) -> bool:
    if IS_WINDOWS:
        try:
            proc = run_hidden(["netstat", "-ano", "-p", "tcp"])
        except (OSError, subprocess.TimeoutExpired):
            return False
        needle = f":{port} "
        return any(needle in line and "LISTENING" in line.upper() for line in (proc.stdout or "").splitlines())
    if shutil.which("lsof"):
        try:
            proc = run_hidden(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"])
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0 and bool((proc.stdout or "").strip())
    return False
