from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def stable_hash(data: Any) -> str:
    """Return a deterministic hash for an input payload."""
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_path(base_dir: str | Path, key: str, suffix: str = ".json") -> Path:
    """Create a cache path under a deterministic key tree."""
    root = Path(base_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{key[:2]}" / f"{key}{suffix}"


def write_cache(base_dir: str | Path, key: str, payload: Any, suffix: str = ".json") -> Path:
    target = cache_path(base_dir, key, suffix=suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, sort_keys=True, indent=2), encoding="utf-8")
    return target


def read_cache(base_dir: str | Path, key: str, suffix: str = ".json") -> Any | None:
    target = cache_path(base_dir, key, suffix=suffix)
    if not target.exists():
        return None
    return json.loads(target.read_text(encoding="utf-8"))
