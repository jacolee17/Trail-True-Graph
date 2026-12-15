"""Lossless transparent gzip storage codec for Trail-True-Graph runtime artifacts.

Uses Python 3.12 standard library only (zero third-party dependencies).
Supports dual-format transparent reads (both legacy plain .json/.gpx/.kml and
compressed .gz files) while writing compact atomic gzip files by default.
"""

from __future__ import annotations

import gzip
import json
import os
import threading
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

GZIP_LEVEL = 6
GZIP_MAGIC = b"\x1f\x8b"


def is_gzip_bytes(raw: bytes) -> bool:
    """Return True if raw byte payload starts with the gzip magic header."""
    return len(raw) >= 2 and raw[:2] == GZIP_MAGIC


def strip_gz_suffix(name: str) -> str:
    """Strip a trailing '.gz' suffix (case-insensitive) if present."""
    if name.lower().endswith(".gz"):
        return name[:-3]
    return name


def json_stem(path: Path) -> str:
    """Extract logical stem from either '<stem>.json' or '<stem>.json.gz'."""
    name = path.name
    lower = name.lower()
    if lower.endswith(".json.gz"):
        return name[:-8]
    if lower.endswith(".json"):
        return name[:-5]
    return path.stem


def ensure_gz_path(path: Path) -> Path:
    """Return a Path guaranteed to end with '.gz'."""
    if path.name.lower().endswith(".gz"):
        return path
    return path.with_name(path.name + ".gz")


def plain_sibling_path(path: Path) -> Optional[Path]:
    """If path ends with '.gz', return the plain sibling path without '.gz'."""
    if path.name.lower().endswith(".gz"):
        return path.with_name(path.name[:-3])
    return None


def _resolve_existing_or_sibling(path: Path) -> Path:
    """Resolve an existing file at path, or fall back to its .gz / plain sibling."""
    if path.is_file():
        return path
    lower = path.name.lower()
    if lower.endswith(".gz"):
        sibling = path.with_name(path.name[:-3])
    else:
        sibling = path.with_name(path.name + ".gz")
    if sibling.is_file():
        return sibling
    return path


def _atomic_write_bytes(target: Path, payload: bytes) -> Path:
    """Atomically write bytes to target using a thread-unique sibling temp file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(payload)
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target


def _decompress_bytes(raw: bytes, source_label: Any) -> bytes:
    if not is_gzip_bytes(raw):
        return raw
    try:
        return gzip.decompress(raw)
    except (OSError, EOFError, zlib.error) as err:
        raise OSError(f"Failed to decompress gzip payload ({source_label}): {err}") from err


def resolve_json_path(directory: Path, stem: str) -> Optional[Path]:
    """Resolve '<stem>.json.gz' (preferred) or legacy '<stem>.json' inside directory."""
    if not directory or not stem:
        return None
    gz_path = directory / f"{stem}.json.gz"
    if gz_path.is_file():
        return gz_path
    plain_path = directory / f"{stem}.json"
    if plain_path.is_file():
        return plain_path
    return None


def resolve_any_path(directory: Path, name: str) -> Optional[Path]:
    """Safely resolve a filename (exact, .gz variant, or plain variant) inside directory."""
    raw = str(name or "").strip()
    if not raw or "/" in raw or "\\" in raw or raw in {".", ".."}:
        return None
    root_resolved = directory.resolve()
    candidates: List[str] = [raw]
    if raw.lower().endswith(".gz"):
        candidates.append(raw[:-3])
    else:
        candidates.append(raw + ".gz")
    for cand_name in candidates:
        candidate = (directory / cand_name).resolve()
        try:
            candidate.relative_to(root_resolved)
        except ValueError:
            return None
        if candidate.is_file():
            return candidate
    return None


def write_json_gz(
    path: Path,
    data: Any,
    *,
    compresslevel: int = GZIP_LEVEL,
    remove_plain_sibling: bool = True,
) -> Path:
    """Atomically write compact UTF-8 JSON compressed with gzip to '<path>.gz'."""
    target = ensure_gz_path(Path(path))
    raw_bytes = json.dumps(
        data,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    compressed = gzip.compress(raw_bytes, compresslevel=compresslevel, mtime=0)
    _atomic_write_bytes(target, compressed)
    if remove_plain_sibling:
        plain = plain_sibling_path(target)
        if plain is not None and plain.is_file():
            try:
                plain.unlink()
            except OSError:
                pass
    return target


def read_json_auto(path: Path) -> Any:
    """Read JSON transparently from either plain '.json' or compressed '.json.gz'."""
    resolved = _resolve_existing_or_sibling(Path(path))
    raw = resolved.read_bytes()
    decoded = _decompress_bytes(raw, resolved)
    return json.loads(decoded.decode("utf-8"))


def write_text_gz(
    path: Path,
    text: str,
    *,
    compresslevel: int = GZIP_LEVEL,
    remove_plain_sibling: bool = True,
) -> Path:
    """Atomically write UTF-8 text compressed with gzip to '<path>.gz'."""
    target = ensure_gz_path(Path(path))
    compressed = gzip.compress(
        text.encode("utf-8"),
        compresslevel=compresslevel,
        mtime=0,
    )
    _atomic_write_bytes(target, compressed)
    if remove_plain_sibling:
        plain = plain_sibling_path(target)
        if plain is not None and plain.is_file():
            try:
                plain.unlink()
            except OSError:
                pass
    return target


def read_bytes_auto(path: Path, *, decompress_gz: bool = True) -> bytes:
    """Read raw or decompressed bytes from a file (supporting .gz/plain fallback)."""
    resolved = _resolve_existing_or_sibling(Path(path))
    raw = resolved.read_bytes()
    if decompress_gz:
        return _decompress_bytes(raw, resolved)
    return raw


def read_text_auto(path: Path) -> str:
    """Read UTF-8 text transparently from either plain or gzip-compressed files."""
    return read_bytes_auto(path, decompress_gz=True).decode("utf-8")


def iter_json_files(directory: Path, *, reverse: bool = False) -> List[Tuple[str, Path]]:
    """List unique logical (stem, path) JSON entries in directory, preferring .json.gz."""
    if not directory.is_dir():
        return []
    by_stem: Dict[str, Path] = {}
    try:
        for entry in directory.iterdir():
            if not entry.is_file():
                continue
            name = entry.name
            if name.startswith(".") or name.endswith(".tmp"):
                continue
            lower = name.lower()
            if lower.endswith(".json.gz"):
                stem = name[:-8]
                by_stem[stem] = entry
            elif lower.endswith(".json"):
                stem = name[:-5]
                by_stem.setdefault(stem, entry)
    except OSError:
        return []
    stems = sorted(by_stem.keys(), reverse=reverse)
    return [(s, by_stem[s]) for s in stems]


def dir_storage_stats(directory: Path, *, json_only: bool = False) -> Tuple[int, int]:
    """Return (logical_file_count, total_disk_bytes) across plain and .gz files."""
    if not directory.is_dir():
        return 0, 0
    total_bytes = 0
    logical_keys: set = set()
    try:
        for entry in directory.rglob("*"):
            if not entry.is_file():
                continue
            name = entry.name
            if name.startswith(".") or name.endswith(".tmp"):
                continue
            lower = name.lower()
            if json_only and not (lower.endswith(".json") or lower.endswith(".json.gz")):
                continue
            rel = str(entry.relative_to(directory))
            logical_keys.add(strip_gz_suffix(rel))
            try:
                total_bytes += entry.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return len(logical_keys), total_bytes


def count_compressed_json_files(directory: Path) -> Tuple[int, int]:
    """Return (gz_json_count, plain_json_count) directly inside directory."""
    if not directory.is_dir():
        return 0, 0
    gz_cnt = 0
    plain_cnt = 0
    try:
        for entry in directory.iterdir():
            if not entry.is_file():
                continue
            name = entry.name
            if name.startswith(".") or name.endswith(".tmp"):
                continue
            lower = name.lower()
            if lower.endswith(".json.gz"):
                gz_cnt += 1
            elif lower.endswith(".json"):
                plain_cnt += 1
    except OSError:
        pass
    return gz_cnt, plain_cnt
