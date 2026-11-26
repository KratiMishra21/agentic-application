-- C6: session persistence for HireMind calls. Run once in the Supabase SQL editor.
-- Read by backend/calls/persistence.py; if absent, the system falls back to in-memory sessions.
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
