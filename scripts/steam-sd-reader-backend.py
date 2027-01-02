#!/usr/bin/env python3
"""Backend for the Omarchy Steam SD Reader shell plugin.

Detects removable SD cards and USB drives containing Steam game libraries
(both Steam Deck root-level ``steamapps/`` and desktop ``SteamLibrary/steamapps/``),
parses ``appmanifest_*.acf`` files for exact titles/AppIDs/sizes, maintains a
persistent multi-card catalog, integrates with Steam's ``libraryfolders.vdf``,
and provides a zero-polling event watcher over ``/proc/self/mountinfo`` and
``udevadm monitor``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1

# Well-known Steam runtime/tool AppIDs and title prefixes to optionally hide
# from the user's game list (Steam installs Proton, Steam Linux Runtime, and
# Steamworks Common Redistributables as appmanifests alongside real games).
KNOWN_RUNTIME_APPIDS = {
    "228980",   # Steamworks Common Redistributables
    "1070560",  # Steam Linux Runtime 1.0 (scout)
    "1391110",  # Steam Linux Runtime 2.0 (soldier)
    "1628350",  # Steam Linux Runtime 3.0 (sniper)
    "2347770",  # Steam Linux Runtime 4.0 (medic)
    "1493710",  # Proton Experimental
    "2180100",  # Proton Hotfix
    "2230260",  # Proton Next
    "1887720",  # Proton 7.0
    "2348590",  # Proton 8.0
    "2805730",  # Proton 9.0
    "3658110",  # Proton 10.0
    "1420170",  # Proton 5.13
    "1580130",  # Proton 6.3
    "1113280",  # Proton 4.11
    "1245040",  # Proton 5.0
    "858280",   # Proton 3.7
    "961940",   # Proton 3.16
    "1054830",  # Proton 4.2
    "1826330",  # Proton EasyAntiCheat Runtime
    "1161040",  # Proton BattlEye Runtime
}

RUNTIME_NAME_PATTERNS = (
    re.compile(r"^Proton\b", re.IGNORECASE),
    re.compile(r"^Steam Linux Runtime\b", re.IGNORECASE),
    re.compile(r"^Steamworks Common Redistributables$", re.IGNORECASE),
    re.compile(r"^GE-Proton\b", re.IGNORECASE),
)

EXACT_SYSTEM_MOUNTS = {
    "/",
    "/boot",
    "/efi",
    "/etc",
    "/home",
    "/nix",
    "/opt",
    "/proc",
    "/root",
    "/snap",
    "/sys",
    "/tmp",
    "/usr",
    "/var",
}

SYSTEM_MOUNT_PREFIXES = (
    "/boot",
    "/efi",
    "/proc",
    "/snap",
    "/sys",
    "/var",
)


# ---------------------------------------------------------------------------
# Valve KeyValues (VDF / ACF) Parser & Serializer
# ---------------------------------------------------------------------------

class VdfParseError(ValueError):
    """Raised when a VDF/ACF document cannot be parsed."""


def _tokenize_vdf(text: str) -> list[tuple[str, str]]:
    """Tokenize Valve KeyValues text into (kind, value) tokens."""
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "{":
            tokens.append(("LBRACE", "{"))
            i += 1
            continue
        if ch == "}":
            tokens.append(("RBRACE", "}"))
            i += 1
            continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "n":
                        buf.append("\n")
                    elif nxt == "t":
                        buf.append("\t")
                    elif nxt in ('"', "\\"):
                        buf.append(nxt)
                    else:
                        buf.append("\\" + nxt)
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    break
                buf.append(c)
                i += 1
            else:
                raise VdfParseError("Unterminated quoted string in VDF")
            tokens.append(("STRING", "".join(buf)))
            continue
        # Unquoted token
        start = i
        while i < n and text[i] not in ' \t\r\n{}"':
            i += 1
        tokens.append(("STRING", text[start:i]))
    return tokens


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve KeyValues (ACF/VDF) text into nested Python dicts."""
    tokens = _tokenize_vdf(text)
    pos = 0
    total = len(tokens)

    def parse_block(expect_rbrace: bool) -> dict[str, Any]:
        nonlocal pos
        result: dict[str, Any] = {}
        while pos < total:
            kind, val = tokens[pos]
            if kind == "RBRACE":
                if not expect_rbrace:
                    raise VdfParseError("Unexpected '}' at top level")
                pos += 1
                return result
            if kind != "STRING":
                raise VdfParseError(f"Expected key string, got {kind}")
            key = val
            pos += 1
            if pos >= total:
                raise VdfParseError(f"Missing value for key '{key}'")
            val_kind, val_str = tokens[pos]
            if val_kind == "LBRACE":
                pos += 1
                result[key] = parse_block(expect_rbrace=True)
            elif val_kind == "STRING":
                pos += 1
                result[key] = val_str
            else:
                raise VdfParseError(f"Unexpected token {val_kind} after key '{key}'")
        if expect_rbrace:
            raise VdfParseError("Unexpected end of input inside block")
        return result

    return parse_block(expect_rbrace=False)


def _escape_vdf_string(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def dump_vdf(data: dict[str, Any], indent: int = 0) -> str:
    """Serialize nested dicts back into canonical Steam Valve KeyValues format."""
    lines: list[str] = []
    prefix = "\t" * indent
    for key, value in data.items():
        ekey = _escape_vdf_string(key)
        if isinstance(value, dict):
            lines.append(f'{prefix}"{ekey}"')
            lines.append(f"{prefix}{{")
            inner = dump_vdf(value, indent + 1)
            if inner:
                lines.append(inner)
            lines.append(f"{prefix}}}")
        else:
            evalue = _escape_vdf_string("" if value is None else str(value))
            lines.append(f'{prefix}"{ekey}"\t\t"{evalue}"')
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Paths, Storage & Atomic Persistence
# ---------------------------------------------------------------------------

def default_state_dir() -> Path:
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state) if xdg_state else Path.home() / ".local" / "state"
    return base / "omarchy" / "steam-sd-reader"


def default_catalog_path() -> Path:
    override = os.environ.get("OMARCHY_STEAM_SD_READER_CATALOG", "").strip()
    if override:
        return Path(override)
    return default_state_dir() / "catalog.json"


def legacy_sdscanner_path() -> Path:
    xdg_config = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_config) if xdg_config else Path.home() / ".config"
    return base / "sdscannersave.json"


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_catalog(catalog_path: Path, import_legacy: bool = True) -> dict[str, Any]:
    if catalog_path.is_file():
        try:
            data = json.loads(catalog_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("cards"), dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass

    catalog: dict[str, Any] = {"schemaVersion": SCHEMA_VERSION, "cards": {}}
    if import_legacy:
        legacy = legacy_sdscanner_path()
        if legacy.is_file():
            try:
                raw_cards = json.loads(legacy.read_text(encoding="utf-8"))
                if isinstance(raw_cards, list):
                    for idx, item in enumerate(raw_cards):
                        if not isinstance(item, dict):
                            continue
                        uuid = str(item.get("uuid") or "").strip()
                        if not uuid:
                            continue
                        games = []
                        for g in item.get("games") or []:
                            if isinstance(g, dict) and g.get("name"):
                                games.append({
                                    "appId": "",
                                    "name": str(g["name"]),
                                    "sizeBytes": 0,
                                    "installDir": str(g["name"]),
                                    "isRuntime": False,
                                    "source": "legacy",
                                })
                        catalog["cards"][uuid] = {
                            "uuid": uuid,
                            "name": str(item.get("name") or f"SD Card {idx + 1}"),
                            "customName": True,
                            "label": "",
                            "fstype": "",
                            "model": "",
                            "transport": "mmc",
                            "libraryRelPath": ".",
                            "totalBytes": 0,
                            "freeBytes": 0,
                            "lastSeen": 0,
                            "games": games,
                        }
            except (OSError, json.JSONDecodeError):
                pass
    return catalog


def save_catalog(catalog_path: Path, catalog: dict[str, Any]) -> None:
    catalog["schemaVersion"] = SCHEMA_VERSION
    atomic_write_text(catalog_path, json.dumps(catalog, indent=2, sort_keys=True) + "\n")


# ---------------------------------------------------------------------------
# Steam Installation & libraryfolders.vdf Integration
# ---------------------------------------------------------------------------

def candidate_steam_vdf_paths() -> list[Path]:
    override = os.environ.get("OMARCHY_STEAM_VDF_PATH", "").strip()
    if override:
        return [Path(override)]
    home = Path.home()
    return [
        home / ".local" / "share" / "Steam" / "steamapps" / "libraryfolders.vdf",
        home / ".steam" / "steam" / "steamapps" / "libraryfolders.vdf",
        home / ".steam" / "root" / "steamapps" / "libraryfolders.vdf",
        home / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "Steam" / "steamapps" / "libraryfolders.vdf",
    ]


def find_steam_vdf() -> Path | None:
    seen: set[Path] = set()
    for path in candidate_steam_vdf_paths():
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in seen:
            continue
        seen.add(resolved)
        if path.is_file():
            return path
    return None


def _normalize_path(path_str: str) -> str:
    if not path_str:
        return ""
    try:
        return os.path.realpath(path_str).rstrip("/") or "/"
    except OSError:
        return path_str.rstrip("/") or "/"


def _libraryfolders_section(parsed: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    for key, val in parsed.items():
        if key.lower() == "libraryfolders" and isinstance(val, dict):
            return key, val
    return None, None


def read_steam_library_paths(vdf_path: Path | None) -> list[str]:
    if not vdf_path or not vdf_path.is_file():
        return []
    try:
        parsed = parse_vdf(vdf_path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, VdfParseError):
        return []
    _, root = _libraryfolders_section(parsed)
    if root is None:
        return []
    paths: list[str] = []
    for key, entry in root.items():
        if not key.isdigit():
            continue
        if isinstance(entry, dict):
            raw_path = str(entry.get("path") or "").strip()
            if raw_path:
                paths.append(_normalize_path(raw_path))
        elif isinstance(entry, str) and entry.strip():
            paths.append(_normalize_path(entry.strip()))
    return paths


def ensure_card_libraryfolder_vdf(library_root: Path, label: str, content_id: str) -> None:
    """Create ``libraryfolder.vdf`` on the card root if Steam hasn't created one."""
    marker = library_root / "libraryfolder.vdf"
    if marker.is_file():
        return
    doc = {
        "libraryfolder": {
            "contentid": content_id,
            "label": label,
        }
    }
    try:
        atomic_write_text(marker, dump_vdf(doc) + "\n")
    except OSError:
        # Card may be read-only; linking in libraryfolders.vdf can still work.
        pass


def _deterministic_content_id(uuid: str) -> str:
    # Positive 63-bit integer string matching Steam's numeric contentid format.
    val = 0
    for ch in uuid:
        val = (val * 131 + ord(ch)) & 0x7FFFFFFFFFFFFFFF
    return str(val or 1)


def link_steam_library(
    library_root: Path,
    label: str = "",
    uuid: str = "",
    apps: dict[str, str] | None = None,
    total_bytes: int = 0,
    vdf_path: Path | None = None,
) -> dict[str, Any]:
    """Register ``library_root`` in Steam's ``libraryfolders.vdf`` safely."""
    target_vdf = vdf_path or find_steam_vdf()
    if not target_vdf or not target_vdf.is_file():
        return {"ok": False, "error": "Steam libraryfolders.vdf not found. Launch Steam once first."}

    norm_target = _normalize_path(str(library_root))
    if not library_root.is_dir() or _find_child_dir_ci(library_root, "steamapps") is None:
        return {"ok": False, "error": f"No steamapps directory at {library_root}"}

    raw_text = target_vdf.read_text(encoding="utf-8-sig", errors="replace")
    parsed = parse_vdf(raw_text)
    _, root = _libraryfolders_section(parsed)
    if root is None:
        return {"ok": False, "error": "Unexpected libraryfolders.vdf structure"}

    # Check if already registered
    numeric_keys: list[int] = []
    for key, entry in root.items():
        if not key.isdigit():
            continue
        numeric_keys.append(int(key))
        existing_path = entry.get("path", "") if isinstance(entry, dict) else str(entry)
        if _normalize_path(existing_path) == norm_target:
            return {"ok": True, "alreadyLinked": True, "path": norm_target, "vdf": str(target_vdf)}

    # Backup before writing
    backup_path = target_vdf.with_suffix(".vdf.omarchy-steam-sd-reader.bak")
    if not backup_path.exists():
        shutil.copy2(target_vdf, backup_path)

    # Read existing contentid from card's libraryfolder.vdf if present
    content_id = _deterministic_content_id(uuid or norm_target)
    card_vdf = library_root / "libraryfolder.vdf"
    if card_vdf.is_file():
        try:
            card_doc = parse_vdf(card_vdf.read_text(encoding="utf-8-sig", errors="replace"))
            lf = card_doc.get("libraryfolder")
            if isinstance(lf, dict) and lf.get("contentid"):
                content_id = str(lf["contentid"])
        except (OSError, VdfParseError):
            pass
    else:
        ensure_card_libraryfolder_vdf(library_root, label, content_id)

    next_index = str(max(numeric_keys, default=0) + 1)
    root[next_index] = {
        "path": str(library_root),
        "label": label,
        "contentid": content_id,
        "totalsize": str(max(0, int(total_bytes))),
        "update_clean_bytes_tally": "0",
        "time_last_update_verified": "0",
        "apps": apps or {},
    }

    atomic_write_text(target_vdf, dump_vdf(parsed) + "\n")
    return {
        "ok": True,
        "alreadyLinked": False,
        "index": next_index,
        "path": norm_target,
        "vdf": str(target_vdf),
        "backup": str(backup_path),
    }


def unlink_steam_library(library_root: Path, vdf_path: Path | None = None) -> dict[str, Any]:
    """Remove ``library_root`` from Steam's ``libraryfolders.vdf`` (never touches index 0)."""
    target_vdf = vdf_path or find_steam_vdf()
    if not target_vdf or not target_vdf.is_file():
        return {"ok": False, "error": "Steam libraryfolders.vdf not found"}

    norm_target = _normalize_path(str(library_root))
    raw_text = target_vdf.read_text(encoding="utf-8-sig", errors="replace")
    parsed = parse_vdf(raw_text)
    section_key, root = _libraryfolders_section(parsed)
    if section_key is None or root is None:
        return {"ok": False, "error": "Unexpected libraryfolders.vdf structure"}

    new_root: dict[str, Any] = {}
    removed = False
    numeric_entries: list[tuple[int, Any]] = []
    other_entries: list[tuple[str, Any]] = []

    for key, entry in root.items():
        if key.isdigit():
            idx = int(key)
            existing_path = entry.get("path", "") if isinstance(entry, dict) else str(entry)
            if idx != 0 and _normalize_path(existing_path) == norm_target:
                removed = True
                continue
            numeric_entries.append((idx, entry))
        else:
            other_entries.append((key, entry))

    if not removed:
        return {"ok": True, "removed": False, "path": norm_target}

    backup_path = target_vdf.with_suffix(".vdf.omarchy-steam-sd-reader.bak")
    if not backup_path.exists():
        shutil.copy2(target_vdf, backup_path)

    numeric_entries.sort(key=lambda pair: pair[0])
    for new_idx, (_, entry) in enumerate(numeric_entries):
        new_root[str(new_idx)] = entry
    for key, entry in other_entries:
        new_root[key] = entry

    parsed[section_key] = new_root
    atomic_write_text(target_vdf, dump_vdf(parsed) + "\n")
    return {"ok": True, "removed": True, "path": norm_target, "vdf": str(target_vdf)}


# ---------------------------------------------------------------------------
# Block Device Discovery & Steam Library Scanning
# ---------------------------------------------------------------------------

@dataclass
class BlockDevice:
    name: str
    path: str
    uuid: str
    label: str
    fstype: str
    mountpoint: str
    removable: bool
    hotplug: bool
    transport: str
    dev_type: str
    size_bytes: int
    model: str
    mountpoints: tuple[str, ...] = ()


def _as_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return str(val or "").strip().lower() in ("1", "true", "yes")


def _extract_mountpoints(node: dict[str, Any]) -> tuple[str, ...]:
    found: list[str] = []
    mp = node.get("mountpoint")
    if isinstance(mp, str) and mp.strip():
        found.append(mp.strip())
    mps = node.get("mountpoints")
    if isinstance(mps, list):
        for candidate in mps:
            if isinstance(candidate, str) and candidate.strip():
                val = candidate.strip()
                if val not in found:
                    found.append(val)
    return tuple(found)


def _extract_mountpoint(node: dict[str, Any]) -> str:
    mps = _extract_mountpoints(node)
    return mps[0] if mps else ""


def flatten_lsblk_devices(lsblk_json: dict[str, Any]) -> list[BlockDevice]:
    """Flatten ``lsblk --json`` tree, propagating parent transport/model/removable flags."""
    devices: list[BlockDevice] = []

    def walk(
        node: dict[str, Any],
        parent_tran: str = "",
        parent_rm: bool = False,
        parent_hotplug: bool = False,
        parent_model: str = "",
    ) -> None:
        name = str(node.get("name") or node.get("kname") or "").strip()
        dev_path = str(node.get("path") or (f"/dev/{name}" if name else "")).strip()
        tran = str(node.get("tran") or "").strip().lower() or parent_tran
        rm = _as_bool(node.get("rm")) or parent_rm
        hotplug = _as_bool(node.get("hotplug")) or parent_hotplug
        model = str(node.get("model") or "").strip() or parent_model
        dev_type = str(node.get("type") or "").strip().lower()
        uuid = str(node.get("uuid") or "").strip()
        label = str(node.get("label") or "").strip()
        fstype = str(node.get("fstype") or "").strip()
        mountpoints = _extract_mountpoints(node)
        mountpoint = mountpoints[0] if mountpoints else ""
        try:
            size_bytes = int(node.get("size") or 0)
        except (TypeError, ValueError):
            size_bytes = 0

        children = node.get("children") or []
        if children:
            for child in children:
                if isinstance(child, dict):
                    walk(child, tran, rm, hotplug, model)
            # Also include whole-disk filesystems if directly mounted/formatted without partitions
            if not fstype and not mountpoint:
                return

        devices.append(
            BlockDevice(
                name=name,
                path=dev_path,
                uuid=uuid,
                label=label,
                fstype=fstype,
                mountpoint=mountpoint,
                removable=rm,
                hotplug=hotplug,
                transport=tran,
                dev_type=dev_type,
                size_bytes=size_bytes,
                model=model,
                mountpoints=mountpoints,
            )
        )

    for top in lsblk_json.get("blockdevices") or []:
        if isinstance(top, dict):
            walk(top)
    return devices


def is_system_mount(mountpoint: str) -> bool:
    if not mountpoint:
        return False
    norm = mountpoint.rstrip("/") or "/"
    if norm in EXACT_SYSTEM_MOUNTS:
        return True
    for prefix in SYSTEM_MOUNT_PREFIXES:
        if norm.startswith(prefix + "/"):
            return True
    return False


def is_candidate_removable_device(dev: BlockDevice, include_usb: bool = True) -> bool:
    """Return True if ``dev`` is an SD card or (optionally) a USB removable drive."""
    if dev.dev_type in ("loop", "rom", "zram", "lvm", "raid"):
        return False
    if dev.fstype.lower() in ("swap", "squashfs", "iso9660", "crypto_luks"):
        return False
    all_mps = dev.mountpoints if dev.mountpoints else ((dev.mountpoint,) if dev.mountpoint else ())
    if any(is_system_mount(mp) for mp in all_mps):
        return False

    is_mmc = dev.name.startswith("mmcblk") or dev.transport in ("mmc", "sd")
    if is_mmc:
        # Exclude eMMC boot partitions (mmcblk0boot0 / rpmb)
        if "boot" in dev.name or "rpmb" in dev.name:
            return False
        return True

    if include_usb:
        if dev.transport == "usb":
            return True
        if (dev.removable or dev.hotplug) and dev.transport not in ("nvme", "sata", "ata", "sas"):
            return True

    return False


def query_lsblk() -> list[BlockDevice]:
    cmd = [
        "lsblk",
        "--json",
        "-b",
        "-o",
        "NAME,KNAME,PATH,UUID,LABEL,FSTYPE,MOUNTPOINT,MOUNTPOINTS,RM,TRAN,TYPE,SIZE,MODEL,HOTPLUG",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return []
    return flatten_lsblk_devices(data)


def _find_child_dir_ci(parent: Path, target_lower: str) -> Path | None:
    direct = parent / target_lower
    if direct.is_dir():
        return direct
    try:
        for entry in parent.iterdir():
            if entry.name.lower() == target_lower and entry.is_dir():
                return entry
    except OSError:
        return None
    return None


def locate_steam_library_root(mount_path: Path) -> Path | None:
    """Find the Steam library root inside a mounted SD card / removable drive.

    Checks (case-insensitively for Windows-formatted cards):
      1. ``<mount>/steamapps`` (Steam Deck / SteamOS native SD card layout)
      2. ``<mount>/SteamLibrary/steamapps`` (desktop Steam layout)
      3. ``<mount>/Steam/steamapps`` (common custom layout)
    """
    if _find_child_dir_ci(mount_path, "steamapps") is not None:
        return mount_path
    for subdir_name in ("steamlibrary", "steam"):
        sub = _find_child_dir_ci(mount_path, subdir_name)
        if sub is not None and _find_child_dir_ci(sub, "steamapps") is not None:
            return sub
    return None


def is_runtime_tool(app_id: str, name: str) -> bool:
    if app_id and app_id in KNOWN_RUNTIME_APPIDS:
        return True
    for pat in RUNTIME_NAME_PATTERNS:
        if pat.search(name):
            return True
    return False


def scan_steam_library(library_root: Path) -> list[dict[str, Any]]:
    """Scan ``library_root/steamapps`` using ``appmanifest_*.acf`` with ``common/`` fallback."""
    steamapps = _find_child_dir_ci(library_root, "steamapps")
    if steamapps is None:
        return []

    games: list[dict[str, Any]] = []
    seen_install_dirs: set[str] = set()

    try:
        entries = sorted(steamapps.iterdir(), key=lambda p: p.name)
    except OSError:
        return []

    for entry in entries:
        if not (entry.is_file() and entry.name.startswith("appmanifest_") and entry.name.endswith(".acf")):
            continue
        try:
            parsed = parse_vdf(entry.read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, VdfParseError):
            continue
        app_state = parsed.get("AppState")
        if not isinstance(app_state, dict):
            continue
        app_id = str(app_state.get("appid") or "").strip()
        name = str(app_state.get("name") or "").strip()
        install_dir = str(app_state.get("installdir") or "").strip()
        if not name:
            name = install_dir or f"App {app_id}"
        try:
            size_bytes = int(app_state.get("SizeOnDisk") or 0)
        except (TypeError, ValueError):
            size_bytes = 0
        try:
            last_updated = int(app_state.get("LastUpdated") or 0)
        except (TypeError, ValueError):
            last_updated = 0
        try:
            state_flags = int(app_state.get("StateFlags") or 0)
        except (TypeError, ValueError):
            state_flags = 0

        if install_dir:
            seen_install_dirs.add(install_dir.lower())

        games.append({
            "appId": app_id,
            "name": name,
            "sizeBytes": max(0, size_bytes),
            "installDir": install_dir,
            "lastUpdated": last_updated,
            "stateFlags": state_flags,
            "isRuntime": is_runtime_tool(app_id, name),
            "source": "acf",
        })

    # Fallback: include folders in steamapps/common not accounted for by any ACF manifest
    # (mirrors SteamDeck_SD_Card_Scanner's folder-based discovery for partial/copied installs).
    common_dir = _find_child_dir_ci(steamapps, "common")
    if common_dir is not None:
        try:
            for folder in sorted(common_dir.iterdir(), key=lambda p: p.name.lower()):
                if not folder.is_dir():
                    continue
                if folder.name.lower() in seen_install_dirs:
                    continue
                games.append({
                    "appId": "",
                    "name": folder.name,
                    "sizeBytes": 0,
                    "installDir": folder.name,
                    "lastUpdated": 0,
                    "stateFlags": 0,
                    "isRuntime": is_runtime_tool("", folder.name),
                    "source": "common",
                })
        except OSError:
            pass

    games.sort(key=lambda g: g["name"].lower())
    return games


def get_disk_usage(mountpoint: str) -> tuple[int, int]:
    try:
        st = os.statvfs(mountpoint)
        total = int(st.f_blocks) * int(st.f_frsize)
        free = int(st.f_bavail) * int(st.f_frsize)
        return total, free
    except OSError:
        return 0, 0


def default_card_name(dev: BlockDevice, existing_count: int) -> str:
    if dev.label:
        return dev.label
    if dev.model:
        return dev.model
    return f"SD Card {existing_count + 1}"


def scan_and_build_snapshot(
    catalog_path: Path,
    include_usb: bool = True,
    auto_link_steam: bool = False,
    devices: list[BlockDevice] | None = None,
    vdf_path: Path | None = None,
) -> dict[str, Any]:
    """Scan removable devices, update the persistent catalog, and return a UI snapshot."""
    catalog = load_catalog(catalog_path)
    cards_map: dict[str, dict[str, Any]] = catalog.setdefault("cards", {})
    all_devices = query_lsblk() if devices is None else devices

    resolved_vdf = vdf_path if vdf_path is not None else find_steam_vdf()
    linked_paths = set(read_steam_library_paths(resolved_vdf))

    now = int(time.time())
    mounted_uuids: dict[str, dict[str, Any]] = {}
    unmounted_candidates: list[dict[str, Any]] = []
    catalog_dirty = False

    for dev in all_devices:
        if not is_candidate_removable_device(dev, include_usb=include_usb):
            continue

        # Unmounted formatted partition (e.g., freshly inserted SD card awaiting mount)
        if not dev.mountpoint:
            if dev.fstype and dev.path:
                existing = cards_map.get(dev.uuid) if dev.uuid else None
                unmounted_candidates.append({
                    "device": dev.path,
                    "name": dev.name,
                    "uuid": dev.uuid,
                    "label": existing.get("name") if existing else (dev.label or dev.model or dev.name),
                    "fstype": dev.fstype,
                    "sizeBytes": dev.size_bytes,
                    "transport": dev.transport or ("mmc" if dev.name.startswith("mmcblk") else "usb"),
                    "knownCard": existing is not None,
                })
            continue

        mount_path = Path(dev.mountpoint)
        library_root = locate_steam_library_root(mount_path)
        if library_root is None:
            continue

        card_uuid = dev.uuid or f"path:{_normalize_path(dev.mountpoint)}"
        games = scan_steam_library(library_root)
        total_bytes, free_bytes = get_disk_usage(dev.mountpoint)
        if total_bytes == 0:
            total_bytes = dev.size_bytes

        try:
            rel_path = os.path.relpath(str(library_root), str(mount_path))
        except ValueError:
            rel_path = "."

        existing = cards_map.get(card_uuid)
        if existing:
            card_name = existing.get("name") or default_card_name(dev, len(cards_map))
            custom_name = bool(existing.get("customName", False))
        else:
            card_name = default_card_name(dev, len(cards_map))
            custom_name = False

        norm_lib = _normalize_path(str(library_root))
        if auto_link_steam and resolved_vdf and norm_lib not in linked_paths:
            apps_map = {g["appId"]: str(g["sizeBytes"]) for g in games if g.get("appId")}
            res = link_steam_library(
                library_root=library_root,
                label=card_name,
                uuid=card_uuid,
                apps=apps_map,
                total_bytes=total_bytes,
                vdf_path=resolved_vdf,
            )
            if res.get("ok"):
                linked_paths.add(norm_lib)

        record = {
            "uuid": card_uuid,
            "name": card_name,
            "customName": custom_name,
            "label": dev.label,
            "fstype": dev.fstype,
            "model": dev.model,
            "transport": dev.transport or ("mmc" if dev.name.startswith("mmcblk") else "usb"),
            "libraryRelPath": rel_path,
            "totalBytes": total_bytes,
            "freeBytes": free_bytes,
            "lastSeen": now,
            "games": games,
        }
        cards_map[card_uuid] = record
        catalog_dirty = True

        mounted_uuids[card_uuid] = {
            "device": dev.path,
            "mountpoint": dev.mountpoint,
            "libraryPath": str(library_root),
            "steamLinked": norm_lib in linked_paths,
        }

    if catalog_dirty or not catalog_path.is_file():
        save_catalog(catalog_path, catalog)

    cards_out: list[dict[str, Any]] = []
    for uuid, record in cards_map.items():
        live = mounted_uuids.get(uuid)
        mounted = live is not None
        cards_out.append({
            "uuid": uuid,
            "name": record.get("name") or "SD Card",
            "customName": bool(record.get("customName", False)),
            "label": record.get("label") or "",
            "fstype": record.get("fstype") or "",
            "model": record.get("model") or "",
            "transport": record.get("transport") or "mmc",
            "mounted": mounted,
            "device": live["device"] if live else "",
            "mountpoint": live["mountpoint"] if live else "",
            "libraryPath": live["libraryPath"] if live else "",
            "steamLinked": live["steamLinked"] if live else False,
            "totalBytes": int(record.get("totalBytes") or 0),
            "freeBytes": int(record.get("freeBytes") or 0),
            "lastSeen": int(record.get("lastSeen") or 0),
            "games": record.get("games") or [],
        })

    # Mounted cards first, then most recently seen, then alphabetical
    cards_out.sort(key=lambda c: (not c["mounted"], -c["lastSeen"], c["name"].lower()))

    return {
        "event": "snapshot",
        "timestamp": now,
        "steamInstalled": resolved_vdf is not None,
        "steamVdfPath": str(resolved_vdf) if resolved_vdf else "",
        "cards": cards_out,
        "unmountedCandidates": unmounted_candidates,
    }


# ---------------------------------------------------------------------------
# Device Actions (Mount / Eject / Rename / Forget / Link / Unlink)
# ---------------------------------------------------------------------------

def _run_udisksctl(args: list[str]) -> dict[str, Any]:
    if not shutil.which("udisksctl"):
        return {"ok": False, "error": "udisksctl is not installed (install udisks2)"}
    proc = subprocess.run(
        ["udisksctl", *args, "--no-user-interaction"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "udisksctl failed").strip()
        return {"ok": False, "error": msg}
    return {"ok": True, "output": proc.stdout.strip()}


VALID_DEVICE_PATH_RE = re.compile(r"^/dev/[A-Za-z0-9_/-]+$")


def _is_valid_device_path(device: str) -> bool:
    if not device or not VALID_DEVICE_PATH_RE.fullmatch(device):
        return False
    parts = device.split("/")
    return ".." not in parts and "." not in parts


def cmd_mount(device: str) -> dict[str, Any]:
    if not _is_valid_device_path(device):
        return {"ok": False, "error": "Invalid block device path"}
    return _run_udisksctl(["mount", "-b", device])


def cmd_eject(device: str) -> dict[str, Any]:
    if not _is_valid_device_path(device):
        return {"ok": False, "error": "Invalid block device path"}
    res = _run_udisksctl(["unmount", "-b", device])
    return res


def cmd_rename(catalog_path: Path, uuid: str, new_name: str) -> dict[str, Any]:
    cleaned = new_name.strip()
    if not uuid or not cleaned:
        return {"ok": False, "error": "Card UUID and name are required"}
    catalog = load_catalog(catalog_path)
    card = catalog.get("cards", {}).get(uuid)
    if not card:
        return {"ok": False, "error": f"Card {uuid} not found in catalog"}
    card["name"] = cleaned[:80]
    card["customName"] = True
    save_catalog(catalog_path, catalog)
    return {"ok": True, "uuid": uuid, "name": card["name"]}


def cmd_forget(catalog_path: Path, uuid: str) -> dict[str, Any]:
    if not uuid:
        return {"ok": False, "error": "Card UUID is required"}
    catalog = load_catalog(catalog_path)
    cards = catalog.get("cards", {})
    if uuid not in cards:
        return {"ok": False, "error": f"Card {uuid} not found in catalog"}
    del cards[uuid]
    save_catalog(catalog_path, catalog)
    return {"ok": True, "uuid": uuid}


# ---------------------------------------------------------------------------
# Zero-Polling Event Watcher (/proc/self/mountinfo + udevadm monitor)
# ---------------------------------------------------------------------------

def _set_pdeathsig_term() -> None:
    """Ensure child processes (udevadm monitor) receive SIGTERM if parent dies."""
    try:
        import ctypes
        PR_SET_PDEATHSIG = 1
        libc = ctypes.CDLL("libc.so.6")
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:
        pass


class _StopWatcher(BaseException):
    """Internal control-flow exception so SIGTERM/SIGINT interrupts poll() immediately."""


def run_watcher(catalog_path: Path, include_usb: bool, auto_link_steam: bool) -> int:
    """Emit snapshots immediately on startup and whenever block/mount state changes."""

    def handle_signal(_signum: int, _frame: Any) -> None:
        raise _StopWatcher()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    def emit_snapshot() -> None:
        snap = scan_and_build_snapshot(
            catalog_path=catalog_path,
            include_usb=include_usb,
            auto_link_steam=auto_link_steam,
        )
        sys.stdout.write(json.dumps(snap, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    poller = select.poll()
    mountinfo_fh = None
    udev_proc = None

    try:
        emit_snapshot()

        try:
            mountinfo_fh = open("/proc/self/mountinfo", "r", encoding="utf-8")
            mountinfo_fh.read()
            poller.register(mountinfo_fh.fileno(), select.POLLPRI | select.POLLERR)
        except OSError:
            mountinfo_fh = None

        if shutil.which("udevadm"):
            try:
                udev_proc = subprocess.Popen(
                    ["udevadm", "monitor", "--udev", "--subsystem-match=block"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                    preexec_fn=_set_pdeathsig_term,
                )
                if udev_proc.stdout is not None:
                    poller.register(udev_proc.stdout.fileno(), select.POLLIN)
            except OSError:
                udev_proc = None

        pending_rescan_at: float | None = None
        debounce_sec = 0.35

        while True:
            timeout_ms = -1
            if pending_rescan_at is not None:
                remaining = pending_rescan_at - time.monotonic()
                if remaining <= 0:
                    pending_rescan_at = None
                    emit_snapshot()
                    continue
                timeout_ms = max(10, int(remaining * 1000))

            try:
                events = poller.poll(timeout_ms)
            except InterruptedError:
                continue

            triggered = False
            for fd, _mask in events:
                if mountinfo_fh is not None and fd == mountinfo_fh.fileno():
                    try:
                        mountinfo_fh.seek(0)
                        mountinfo_fh.read()
                    except OSError:
                        pass
                    triggered = True
                elif udev_proc is not None and udev_proc.stdout is not None and fd == udev_proc.stdout.fileno():
                    line = udev_proc.stdout.readline()
                    if not line:
                        poller.unregister(fd)
                        udev_proc = None
                    elif "UDEV" in line and any(tok in line for tok in (" add ", " remove ", " change ")):
                        triggered = True

            if triggered:
                pending_rescan_at = time.monotonic() + debounce_sec
    except _StopWatcher:
        pass
    finally:
        if mountinfo_fh is not None:
            try:
                mountinfo_fh.close()
            except OSError:
                pass
        if udev_proc is not None:
            try:
                udev_proc.terminate()
                udev_proc.wait(timeout=2)
            except Exception:
                try:
                    udev_proc.kill()
                except Exception:
                    pass

    return 0


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Omarchy Steam SD Reader backend")
    parser.add_argument("--catalog", type=Path, default=default_catalog_path())
    parser.add_argument("--no-usb", action="store_true", help="Only inspect mmcblk/SD slots")
    parser.add_argument("--auto-link", action="store_true", help="Auto-register detected Steam SD cards in libraryfolders.vdf")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("scan", help="Scan once and print JSON snapshot")
    sub.add_parser("watch", help="Stream JSON snapshots on mount/udev changes")

    p_mount = sub.add_parser("mount", help="Mount a removable partition via udisksctl")
    p_mount.add_argument("device")

    p_eject = sub.add_parser("eject", help="Safely unmount a removable partition via udisksctl")
    p_eject.add_argument("device")

    p_rename = sub.add_parser("rename", help="Rename a cataloged card")
    p_rename.add_argument("uuid")
    p_rename.add_argument("name")

    p_forget = sub.add_parser("forget", help="Remove a card from the catalog")
    p_forget.add_argument("uuid")

    p_link = sub.add_parser("link", help="Link a mounted card's Steam library in libraryfolders.vdf")
    p_link.add_argument("uuid")

    p_unlink = sub.add_parser("unlink", help="Unlink a mounted card's Steam library from libraryfolders.vdf")
    p_unlink.add_argument("uuid")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    include_usb = not args.no_usb

    if args.command == "scan":
        snap = scan_and_build_snapshot(
            catalog_path=args.catalog,
            include_usb=include_usb,
            auto_link_steam=args.auto_link,
        )
        print(json.dumps(snap, separators=(",", ":")))
        return 0

    if args.command == "watch":
        return run_watcher(
            catalog_path=args.catalog,
            include_usb=include_usb,
            auto_link_steam=args.auto_link,
        )

    if args.command == "mount":
        res = cmd_mount(args.device)
        print(json.dumps(res, separators=(",", ":")))
        return 0 if res.get("ok") else 1

    if args.command == "eject":
        res = cmd_eject(args.device)
        print(json.dumps(res, separators=(",", ":")))
        return 0 if res.get("ok") else 1

    if args.command == "rename":
        res = cmd_rename(args.catalog, args.uuid, args.name)
        print(json.dumps(res, separators=(",", ":")))
        return 0 if res.get("ok") else 1

    if args.command == "forget":
        res = cmd_forget(args.catalog, args.uuid)
        print(json.dumps(res, separators=(",", ":")))
        return 0 if res.get("ok") else 1

    if args.command in ("link", "unlink"):
        snap = scan_and_build_snapshot(catalog_path=args.catalog, include_usb=include_usb)
        card = next((c for c in snap["cards"] if c["uuid"] == args.uuid), None)
        if not card or not card.get("mounted") or not card.get("libraryPath"):
            res = {"ok": False, "error": "Card must be mounted to modify Steam libraryfolders.vdf"}
        elif args.command == "link":
            apps_map = {g["appId"]: str(g["sizeBytes"]) for g in card.get("games") or [] if g.get("appId")}
            res = link_steam_library(
                library_root=Path(card["libraryPath"]),
                label=card["name"],
                uuid=card["uuid"],
                apps=apps_map,
                total_bytes=int(card.get("totalBytes") or 0),
            )
        else:
            res = unlink_steam_library(Path(card["libraryPath"]))
        print(json.dumps(res, separators=(",", ":")))
        return 0 if res.get("ok") else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
