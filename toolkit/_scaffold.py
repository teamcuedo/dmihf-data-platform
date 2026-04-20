"""
scripts/_scaffold.py — scaffold overlay renderer.

Walks templates/scaffold/common/ + templates/scaffold/<cloud>/ and produces a
list of (repo_path, bytes) tuples with {{placeholder}} substitutions applied.

Design rules
  - Binary files (detected via null-byte sniff) are copied verbatim (no substitution).
  - Text substitution is a simple {{dotted.path}} regex replace — no Jinja, no
    logic, no loops. If a placeholder doesn't resolve, we raise rather than
    silently emit {{...}} into the repo.
  - Overlay order: common first, then cloud-specific. Cloud files with the same
    relative path win.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# Defensive path bootstrap so this module is importable from anywhere.
_here = Path(__file__).resolve().parent
if str(_here) not in sys.path:
    sys.path.insert(0, str(_here))
if str(_here.parent) not in sys.path:
    sys.path.insert(0, str(_here.parent))

from _project import TOOLKIT_ROOT, flatten_context  # type: ignore  # noqa: E402

SCAFFOLD_ROOT = TOOLKIT_ROOT / "templates" / "scaffold"

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")


class ScaffoldError(Exception):
    pass


def _looks_binary(data: bytes) -> bool:
    # Treat files with any null byte in the first 4 KiB as binary.
    return b"\x00" in data[:4096]


def _render(text: str, ctx: dict[str, str], path_for_err: str) -> str:
    missing: list[str] = []

    def _sub(m: re.Match) -> str:
        key = m.group(1)
        if key in ctx:
            return ctx[key]
        missing.append(key)
        return m.group(0)

    rendered = _PLACEHOLDER.sub(_sub, text)
    if missing:
        raise ScaffoldError(
            f"{path_for_err}: unresolved placeholder(s): "
            + ", ".join(sorted(set(missing)))
        )
    return rendered


def _collect(src: Path, rel_base: str = "") -> list[tuple[str, Path]]:
    """Recursively list (rel_path, abs_path) under src."""
    out: list[tuple[str, Path]] = []
    if not src.exists():
        return out
    for p in sorted(src.rglob("*")):
        if p.is_file():
            rel = p.relative_to(src).as_posix()
            # Skip .gitkeep sentinels — they're meant to pre-populate empty
            # dirs in *this* repo, not leak placeholder documentation into
            # every generated project. The template's .gitkeep IS useful as
            # a directory marker though — we keep it but rename to a real
            # placeholder, see below.
            out.append((rel, p))
    return out


def build_scaffold(cfg: dict) -> list[tuple[str, bytes]]:
    """Render the full scaffold for this project. Returns [(repo_path, bytes), ...]."""
    ctx = flatten_context(cfg)
    scaffold_cloud_dir = cfg["_derived"]["scaffold_dirs"]

    layers = [
        ("common",            SCAFFOLD_ROOT / "common"),
        (scaffold_cloud_dir,  SCAFFOLD_ROOT / scaffold_cloud_dir),
    ]

    # Later layers override earlier: last write wins.
    merged: dict[str, tuple[str, Path]] = {}
    for layer_name, layer_dir in layers:
        for rel, src in _collect(layer_dir):
            merged[rel] = (layer_name, src)

    rendered: list[tuple[str, bytes]] = []
    for rel, (layer_name, src) in sorted(merged.items()):
        data = src.read_bytes()
        if _looks_binary(data):
            rendered.append((rel, data))
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            rendered.append((rel, data))
            continue
        try:
            out = _render(text, ctx, f"[{layer_name}]/{rel}")
        except ScaffoldError:
            raise
        rendered.append((rel, out.encode("utf-8")))
    return rendered


def scaffold_summary(files: list[tuple[str, bytes]]) -> dict:
    total_bytes = sum(len(b) for _, b in files)
    return {
        "file_count": len(files),
        "total_bytes": total_bytes,
        "paths": [rel for rel, _ in files],
    }
