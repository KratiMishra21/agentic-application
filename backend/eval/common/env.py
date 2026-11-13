from __future__ import annotations

import json
import os
import platform
import subprocess
from pathlib import Path

PACKAGE_NAMES = [
    "pypdf",
    "chromadb",
    "groq",
    "supabase",
    "python-dotenv",
    "fastapi",
    "uvicorn",
    "twilio",
    "elevenlabs",
    "openai-whisper",
    "pydub",
    "gtts",
    "apscheduler",
    "pytz",
    "numpy",
    "pandas",
    "scikit-learn",
    "onnxruntime",
    "PyMuPDF",
    "pytesseract",
    "Pillow",
]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _pkg_version(name: str) -> str:
    try:
        import importlib.metadata as metadata
        return metadata.version(name)
    except Exception:
        return "not-installed"


def git_commit() -> str:
    try:
        result = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(_repo_root()),
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return result.strip() or "unknown"
    except Exception:
        return "unknown"


def collect_env() -> dict:
    env = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "git_commit": git_commit(),
        "timestamp_utc": __import__("datetime").datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "package_versions": {name: _pkg_version(name) for name in PACKAGE_NAMES},
        "repo_root": str(_repo_root()),
    }
    return env


def write_env(path: str | os.PathLike[str] | None = None) -> dict:
    output = Path(path) if path else _repo_root() / "results" / "env.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = collect_env()
    output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload
