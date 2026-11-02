"""Letters bundles: a folder of ready-made files (dealer PDFs) the Email tool can
attach BY NAME from a column — Alteryx's "attachment from field".

Designer read `<Output folder>/<dealer>.pdf` straight off the author's disk. The
browser app has no disk, so the folder is uploaded once (many files, or a zip)
and kept server-side as a bundle; the Email tool then resolves each record's
attachment column against the bundle's name index.

Speed: the index is an in-memory dict keyed on every spelling a column might
carry — basename, lower-cased, whitespace-collapsed, Render's sanitised form
(`&` -> `_`), with and without extension — so 10,000 records resolve in a few
milliseconds with no directory listing per record.

Ownership reuses datasets_meta (bundle ids share the dataset id shape), so RLS,
admin visibility and audit work exactly as for datasets.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

ALLOWED_EXT = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".png", ".jpg", ".jpeg",
               ".html", ".htm", ".txt", ".pptx", ".zip"}
MAX_FILES = 50_000
MAX_BYTES = 4 * 1024 ** 3          # 4 GB per bundle

_lock = threading.Lock()
_INDEX: dict[str, dict[str, str]] = {}      # bid -> {lookup key -> stored file name}
_META: dict[str, dict[str, Any]] = {}       # bid -> {name, files, bytes}


def bundle_root(data_dir: Path) -> Path:
    return data_dir / "bundles"


def _safe_name(name: str) -> str:
    """A stored file name: the basename only, with path separators and control
    characters removed, so a zip entry can never escape the bundle folder."""
    base = re.sub(r"[\\/]+", "/", str(name)).rstrip("/").split("/")[-1]
    base = re.sub(r"[\x00-\x1f]", "", base).strip()
    return base[:200] or "file"


def norm_keys(name: str) -> list[str]:
    """Every spelling under which a column value should find this file."""
    base = re.sub(r"[\\/]+", "/", str(name or "")).rstrip("/").split("/")[-1].strip()
    base = re.sub(r"\s+", " ", base)
    low = base.lower()
    keys = {low}
    # Render / Alteryx sanitise punctuation to '_' when naming output files
    keys.add(re.sub(r"[^\w\-. ()]", "_", low))
    stem, ext = os.path.splitext(low)
    if ext:
        keys.add(stem)
        keys.add(re.sub(r"[^\w\-. ()]", "_", stem))
    return [k for k in keys if k]


def _load(data_dir: Path, bid: str) -> None:
    if bid in _INDEX:
        return
    root = bundle_root(data_dir) / bid
    meta_p = root / "index.json"
    if not meta_p.exists():
        raise KeyError(bid)
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    idx: dict[str, str] = {}
    for fname in meta["files"]:
        for k in norm_keys(fname):
            idx.setdefault(k, fname)
    with _lock:
        _INDEX[bid] = idx
        _META[bid] = {"name": meta.get("name", bid), "files": len(meta["files"]),
                      "bytes": int(meta.get("bytes", 0)), "sample": meta["files"][:8]}


def _save(data_dir: Path, bid: str, name: str, files: list[str], nbytes: int) -> None:
    root = bundle_root(data_dir) / bid
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.json").write_text(json.dumps({"name": name, "files": sorted(files), "bytes": nbytes}),
                                     encoding="utf-8")
    with _lock:
        _INDEX.pop(bid, None)
        _META.pop(bid, None)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def add_files(data_dir: Path, bid: str, name: str, items: list[tuple[str, Any]]) -> dict[str, Any]:
    """Add (filename, binary stream) pairs to a bundle (created if new). A .zip
    item is expanded. Returns the bundle summary."""
    root = bundle_root(data_dir) / bid
    fdir = root / "files"
    fdir.mkdir(parents=True, exist_ok=True)
    existing: list[str] = []
    nbytes = 0
    if (root / "index.json").exists():
        meta = json.loads((root / "index.json").read_text(encoding="utf-8"))
        existing, nbytes, name = list(meta["files"]), int(meta.get("bytes", 0)), meta.get("name") or name
    have = set(existing)

    def _store(fname: str, data: bytes) -> None:
        nonlocal nbytes
        fname = _safe_name(fname)
        ext = os.path.splitext(fname)[1].lower()
        if ext not in ALLOWED_EXT or ext == ".zip":
            return
        if len(have) >= MAX_FILES or nbytes + len(data) > MAX_BYTES:
            raise ValueError(f"bundle limit reached ({MAX_FILES} files / {MAX_BYTES // 1024 ** 3} GB)")
        (fdir / fname).write_bytes(data)
        if fname not in have:
            have.add(fname)
            existing.append(fname)
        nbytes += len(data)

    for fname, stream in items:
        data = stream.read() if hasattr(stream, "read") else bytes(stream)
        if data[:2] == b"PK" and fname.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for zi in z.infolist():
                    if zi.is_dir() or "__MACOSX" in zi.filename or zi.filename.startswith("."):
                        continue
                    _store(zi.filename, z.read(zi))
        else:
            _store(fname, data)
    _save(data_dir, bid, name, existing, nbytes)
    _load(data_dir, bid)
    return summary(data_dir, bid)


def files(data_dir: Path, bid: str) -> list[str]:
    """Every stored file name of a bundle (KeyError when it does not exist)."""
    meta_p = bundle_root(data_dir) / bid / "index.json"
    if not meta_p.exists():
        raise KeyError(bid)
    return list(json.loads(meta_p.read_text(encoding="utf-8"))["files"])


def summary(data_dir: Path, bid: str) -> dict[str, Any]:
    _load(data_dir, bid)
    return {"id": bid, **_META[bid]}


def list_all(data_dir: Path) -> list[str]:
    root = bundle_root(data_dir)
    if not root.exists():
        return []
    return [p.name for p in root.iterdir() if (p / "index.json").exists()]


def resolve(data_dir: Path, bid: str, value: Any, default_ext: str = ".pdf") -> "Path | None":
    """The stored file for a column value (a path, a file name, or a name without
    extension), or None. O(1)."""
    _load(data_dir, bid)
    idx = _INDEX[bid]
    v = str(value or "").strip()
    if not v:
        return None
    for k in norm_keys(v):
        hit = idx.get(k)
        if hit:
            return bundle_root(data_dir) / bid / "files" / hit
    if default_ext and not os.path.splitext(v)[1]:
        for k in norm_keys(v + default_ext):
            hit = idx.get(k)
            if hit:
                return bundle_root(data_dir) / bid / "files" / hit
    return None


def delete(data_dir: Path, bid: str) -> bool:
    root = bundle_root(data_dir) / bid
    with _lock:
        _INDEX.pop(bid, None)
        _META.pop(bid, None)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
        return True
    return False
