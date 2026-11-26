"""Stage timing for the live system (D1).

    with stage("transcription", call_sid=sid, candidate_id=cid):
        ...

appends one JSON line per stage to TIMING_LOG (default backend/logs/timings.jsonl):
{"run_id", "stage", "start_utc", "duration_ms", "ok", ...ids}. Logging never raises
and never changes behaviour; set TIMING_LOG=off to disable.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

_PATH = os.getenv("TIMING_LOG", str(Path(__file__).resolve().parent / "logs" / "timings.jsonl"))
_LOCK = threading.Lock()
RUN_ID = os.getenv("TIMING_RUN_ID", uuid.uuid4().hex[:12])  # one id per server process


def _write(record: dict) -> None:
    if _PATH == "off":
        return
    try:
        Path(_PATH).parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, open(_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except Exception:
        pass


@contextmanager
def stage(name: str, **ids):
    start_wall = time.time()
    start = time.perf_counter()
    ok = True
    try:
        yield
    except BaseException:
        ok = False
        raise
    finally:
        _write({"run_id": RUN_ID, "stage": name, "ok": ok,
                "start_utc": datetime.fromtimestamp(start_wall, tz=timezone.utc).isoformat(),
                "duration_ms": round((time.perf_counter() - start) * 1000, 2), **ids})


def event(name: str, **fields) -> None:
    _write({"run_id": RUN_ID, "stage": name, "event": True,
            "start_utc": datetime.now(timezone.utc).isoformat(), **fields})
