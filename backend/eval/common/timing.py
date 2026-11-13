from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


class TimingLogger:
    """Serialize timing events to JSONL for resume/call evaluation traces."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, *, run_id: str, candidate_id: str | None, stage: str, start: float, duration_ms: float, **extra: Any) -> dict:
        payload = {
            "run_id": run_id,
            "candidate_id": candidate_id,
            "stage": stage,
            "start": datetime.fromtimestamp(start, tz=timezone.utc).isoformat(),
            "duration_ms": round(float(duration_ms), 3),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
        payload.update(extra)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")
        return payload


@contextmanager
def timed_stage(logger: TimingLogger, *, run_id: str, candidate_id: str | None, stage: str, **extra: Any) -> Iterator[dict]:
    """Context manager that logs a stage start + completion duration to JSONL."""
    start = time.time()
    payload = {"run_id": run_id, "candidate_id": candidate_id, "stage": stage, "start_time": start}
    payload.update(extra)
    try:
        yield payload
    finally:
        duration_ms = (time.time() - start) * 1000.0
        logger.log(run_id=run_id, candidate_id=candidate_id, stage=stage, start=start, duration_ms=duration_ms, **extra)
