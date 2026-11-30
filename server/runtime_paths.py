"""Resolve a runtime directory by proving it is writable."""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional


@dataclass(frozen=True)
class RuntimeLocation:
    path: Path
    source: str
    writable: bool


def _is_writable_directory(path: Path) -> bool:
    probe = path / (".write-probe-" + uuid.uuid4().hex)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="ascii")
        probe.unlink()
        return True
    except OSError:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def resolve_runtime_root(
    project_root: Path,
    environ: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
    temporary_root: Optional[Path] = None,
) -> RuntimeLocation:
    values = os.environ if environ is None else environ
    candidates = []
    explicit = str(values.get("TRAIL_RUNTIME") or "").strip()
    if explicit:
        candidates.append((Path(explicit).expanduser(), "environment"))
    candidates.append((project_root / ".runtime", "project"))
    user_home = Path.home() if home is None else home
    if sys.platform == "darwin":
        user_state = (
            user_home
            / "Library"
            / "Application Support"
            / "Trail True Graph"
            / "runtime"
        )
    else:
        user_state = (
            Path(values.get("XDG_STATE_HOME", user_home / ".local/state"))
            / "trail-true-graph"
        )
    candidates.append((user_state, "user_state"))
    fallback = (
        temporary_root
        if temporary_root is not None
        else Path(tempfile.gettempdir()) / "trail-true-graph-runtime"
    )
    candidates.append((fallback, "temporary"))

    seen = set()
    for path, source in candidates:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if _is_writable_directory(resolved):
            return RuntimeLocation(resolved, source, True)
    raise OSError("No writable runtime directory is available.")
