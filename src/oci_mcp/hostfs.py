"""Bounded, read-only filesystem helpers. Callers must resolve and authorize paths first."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from oci_mcp.errors import ToolFailure

_SECRET_LINE = re.compile(
    r"(?i)\b([\w.-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)[\w.-]*)"
    r"(\s*[=:]\s*)\S+"
)
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)
_PSEUDO_FS = {
    "proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2", "overlay", "squashfs",
    "securityfs", "debugfs", "tracefs", "pstore", "bpf", "configfs", "fusectl", "mqueue",
    "hugetlbfs", "autofs", "binfmt_misc", "nsfs", "ramfs", "9p", "drvfs",
}  # fmt: skip


def redact_text(text: str) -> str:
    text = _PEM.sub("[REDACTED PRIVATE KEY]", text)
    return _SECRET_LINE.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)


def disk_usage(path: Path) -> dict[str, Any]:
    usage = shutil.disk_usage(path)
    return {
        "path": str(path),
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "percent_used": round(usage.used / usage.total * 100, 1) if usage.total else 0.0,
    }


def list_mounts() -> list[dict[str, Any]]:
    mounts_file = Path("/proc/mounts")
    if not mounts_file.exists():
        raise ToolFailure("unsupported", "mount listing needs a Linux host")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for line in mounts_file.read_text().splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mountpoint, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype in _PSEUDO_FS or mountpoint in seen:
            continue
        seen.add(mountpoint)
        try:
            out.append({"device": device, "fstype": fstype, **disk_usage(Path(mountpoint))})
        except OSError:
            continue
    return out


def list_directory(path: Path, limit: int) -> dict[str, Any]:
    if not path.is_dir():
        raise ToolFailure("invalid_input", "path is not a directory")
    entries: list[dict[str, Any]] = []
    truncated = False
    with os.scandir(path) as it:
        for entry in sorted(it, key=lambda e: e.name.lower()):
            if len(entries) >= limit:
                truncated = True
                break
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            kind = "symlink" if entry.is_symlink() else "dir" if entry.is_dir() else "file"
            entries.append(
                {
                    "name": entry.name,
                    "type": kind,
                    "size_bytes": st.st_size,
                    "modified": int(st.st_mtime),
                }
            )
    return {"path": str(path), "entries": entries, "truncated": truncated}


def dir_size(path: Path, top_n: int, max_files: int) -> dict[str, Any]:
    if not path.is_dir():
        raise ToolFailure("invalid_input", "path is not a directory")
    sizes: dict[str, int] = {}
    total = 0
    scanned = 0
    truncated = False
    for root, dirs, files in os.walk(path, followlinks=False):
        rel = Path(root).relative_to(path)
        top = rel.parts[0] if rel.parts else None
        for name in files:
            scanned += 1
            if scanned > max_files:
                truncated = True
                dirs.clear()
                break
            try:
                size = os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
            total += size
            key = top if top else name
            sizes[key] = sizes.get(key, 0) + size
        if truncated:
            break
    largest = sorted(sizes.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    return {
        "path": str(path),
        "total_bytes": total,
        "files_scanned": min(scanned, max_files),
        "truncated": truncated,
        "largest": [{"name": n, "size_bytes": s} for n, s in largest],
    }


def search_files(path: Path, pattern: str, max_depth: int, limit: int) -> dict[str, Any]:
    if not path.is_dir():
        raise ToolFailure("invalid_input", "path is not a directory")
    pattern = pattern.lower()
    matches: list[str] = []
    base_depth = len(path.parts)
    truncated = False
    for root, dirs, files in os.walk(path, followlinks=False):
        if len(Path(root).parts) - base_depth >= max_depth:
            dirs.clear()
        for name in [*dirs, *files]:
            if fnmatch.fnmatch(name.lower(), pattern):
                if len(matches) >= limit:
                    truncated = True
                    break
                matches.append(os.path.join(root, name))
        if truncated:
            break
    return {"path": str(path), "pattern": pattern, "matches": matches, "truncated": truncated}


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return b"\x00" in fh.read(1024)
    except OSError:
        return True


def search_content(
    path: Path, text: str, file_glob: str, limit: int, max_file_bytes: int, max_files: int = 20000
) -> dict[str, Any]:
    if not path.is_dir():
        raise ToolFailure("invalid_input", "path is not a directory")
    needle = text.lower()
    hits: list[dict[str, Any]] = []
    scanned = 0
    truncated = False
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            if not fnmatch.fnmatch(name, file_glob):
                continue
            full = Path(root) / name
            if full.is_symlink():
                continue
            scanned += 1
            if scanned > max_files:
                truncated = True
                break
            try:
                if full.stat().st_size > max_file_bytes or _is_binary(full):
                    continue
                with full.open(encoding="utf-8", errors="replace") as fh:
                    for number, line in enumerate(fh, 1):
                        if needle in line.lower():
                            if len(hits) >= limit:
                                truncated = True
                                break
                            snippet = redact_text(line.rstrip("\n"))[:200]
                            hits.append({"path": str(full), "line": number, "text": snippet})
            except OSError:
                continue
            if truncated:
                break
        if truncated:
            break
    return {
        "path": str(path),
        "query": text,
        "hits": hits,
        "files_scanned": scanned,
        "truncated": truncated,
    }


def read_file(path: Path, max_bytes: int, offset: int) -> dict[str, Any]:
    if not path.is_file():
        raise ToolFailure("invalid_input", "path is not a regular file")
    if _is_binary(path):
        raise ToolFailure("invalid_input", "binary files are not supported")
    size = path.stat().st_size
    with path.open("rb") as fh:
        fh.seek(offset)
        data = fh.read(max_bytes)
    return {
        "path": str(path),
        "size_bytes": size,
        "offset": offset,
        "truncated": offset + len(data) < size,
        "content": redact_text(data.decode("utf-8", errors="replace")),
    }


def system_info() -> dict[str, Any]:
    import platform

    info: dict[str, Any] = {
        "hostname": platform.node(),
        "os": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
    }
    if hasattr(os, "getloadavg"):
        info["load_average"] = [round(x, 2) for x in os.getloadavg()]
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        values = {}
        for line in meminfo.read_text().splitlines():
            key, _, rest = line.partition(":")
            if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                values[key] = int(rest.split()[0]) * 1024
        info["memory_bytes"] = values
    uptime = Path("/proc/uptime")
    if uptime.exists():
        info["uptime_seconds"] = int(float(uptime.read_text().split()[0]))
    info["time_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return info
