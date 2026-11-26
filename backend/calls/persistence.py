"""Optional persistence of call sessions to Supabase (table `call_sessions`).

Sessions live in memory for speed; every state change is also written to
Supabase so that a server restart mid-call can resume the conversation from
the last completed turn instead of dropping it.

SQL to create the table (run once in the Supabase SQL editor):

    create table if not exists public.call_sessions (
        call_sid      text primary key,
        candidate_id  text not null,
        job_id        text,
        state         text not null,
        data          jsonb not null,
        updated_at    timestamptz not null default now(),
        ended         boolean not null default false
    );
    create index if not exists call_sessions_candidate_idx on public.call_sessions (candidate_id);

If the table does not exist (or Supabase is unavailable) persistence switches
itself off after the first failure and the system behaves exactly as the
in-memory prototype did; the failure is logged once.
"""
from __future__ import annotations

import json
import os

from config import supabase

TABLE = "call_sessions"
_enabled = os.getenv("PERSIST_CALL_SESSIONS", "1") != "0"
_disabled_reason: str | None = None


def enabled() -> bool:
    return _enabled and _disabled_reason is None


def _disable(error: Exception) -> None:
    global _disabled_reason
    _disabled_reason = str(error)
    print(f"[persistence] disabled after error: {error}")


def save(session: dict) -> None:
    if not enabled():
        return
    try:
        supabase.table(TABLE).upsert({
            "call_sid": session["call_sid"],
            "candidate_id": session["candidate_id"],
            "job_id": session.get("job_id"),
            "state": session.get("state"),
            "data": json.loads(json.dumps(session, default=str)),
            "ended": False,
        }).execute()
    except Exception as e:  # never let persistence break a live call
        _disable(e)


def load(call_sid: str) -> dict | None:
    if not enabled():
        return None
    try:
        rows = supabase.table(TABLE).select("data, ended").eq("call_sid", call_sid).execute().data or []
    except Exception as e:
        _disable(e)
        return None
    if not rows or rows[0].get("ended"):
        return None
    data = rows[0]["data"]
    return json.loads(data) if isinstance(data, str) else data


def mark_ended(call_sid: str) -> None:
    if not enabled():
        return
    try:
        supabase.table(TABLE).update({"ended": True}).eq("call_sid", call_sid).execute()
    except Exception as e:
        _disable(e)
