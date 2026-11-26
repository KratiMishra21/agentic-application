import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import json
import re
from config import supabase, groq_client, GROQ_LLM_MODEL
from calls.decision import classify_reply, YES, NO
from calls.salary import parse_salary
from calls import persistence
from telemetry import stage

# ─── In-memory call sessions ───
# Keyed by Twilio CallSid
# In production this would be Redis — for prototype, memory is fine
_sessions = {}

STATE_ORDER = {
    "consent": 0,
    "salary": 1,
    "salary_negotiation": 2,
    "hr_questions": 3,
    "closing": 4,
    "done": 5,
}


def create_session(call_sid: str, candidate_id: str, job_id: str):
    """Create a new call session when a call connects."""
    if call_sid in _sessions:
        return _sessions[call_sid]

    # Fetch candidate info
    candidate = supabase.table("candidates").select(
        "id, name, phone"
    ).eq("id", candidate_id).single().execute().data

    # Fetch job info including custom questions and budget
    job = supabase.table("jobs").select(
        "id, title, questions, budget"
    ).eq("id", job_id).single().execute().data

    # Parse questions from JSON string
    questions = []
    if job and job.get("questions"):
        try:
            questions = json.loads(job["questions"])
        except Exception:
            questions = []

    _sessions[call_sid] = {
        "call_sid": call_sid,
        "candidate_id": candidate_id,
        "candidate_name": candidate.get("name", "Candidate") if candidate else "Candidate",
        "job_id": job_id,
        "job_title": job.get("title", "") if job else "",
        "budget": job.get("budget", 0) if job else 0,
        "questions": questions,
        "current_question_index": 0,
        "state": "consent",           # current state in the conversation flow
        "state_history": ["consent"],
        "turn_count": 0,
        "negotiation_prompt_count": 0,
        "transcript": [],             # list of {"question": ..., "answer": ...}
        "salary_answer": None,
        "salary_accepted": None,
    }

    print(f"[conversation] Session created for {call_sid} — candidate: {candidate_id}")
    persistence.save(_sessions[call_sid])
    return _sessions[call_sid]


def get_session(call_sid: str) -> dict | None:
    session = _sessions.get(call_sid)
    if session is None and call_sid:
        # Server restarted mid-call: resume from the persisted copy if there is one.
        restored = persistence.load(call_sid)
        if restored:
            restored["restored_after_restart"] = True
            session = _sessions.setdefault(call_sid, restored)
            print(f"[conversation] Session restored from Supabase for {call_sid}")
    return session


def save_session(session: dict) -> None:
    persistence.save(session)


def end_session(call_sid: str):
    """Remove session from memory after call ends."""
    if call_sid in _sessions:
        del _sessions[call_sid]
        print(f"[conversation] Session ended: {call_sid}")
    persistence.mark_ended(call_sid)


MAX_CALL_TURNS = 12
# Unclear answers are re-asked at most this many times per state; after that the
# call ends and the candidate is flagged for a human instead of guessing.
MAX_CLARIFICATIONS = 1

CLARIFY_PROMPTS = {
    "consent": "Sorry, I didn't catch that. Do you consent to proceed with this screening? Please say yes or no.",
    "salary": "I'm sorry, I didn't catch that. Could you please tell me your expected annual salary, for example, eight lakhs per annum?",
    "salary_negotiation": "Sorry, I didn't catch that. Would you be open to aligning with the company's budget range? Please say yes or no.",
}

# ─── State machine ───
# States: consent → salary → salary_negotiation → hr_questions → closing → done

def _transition_state(session: dict, next_state: str):
    """Track state progression without allowing backward movement in the call flow."""
    current_state = session.get("state")
    if current_state and next_state in STATE_ORDER and current_state in STATE_ORDER:
        current_order = STATE_ORDER[current_state]
        next_order = STATE_ORDER[next_state]
        if next_order < current_order and next_state != current_state:
            raise ValueError(f"Illegal state transition from {current_state} to {next_state}")
    session["state"] = next_state
    session.setdefault("state_history", []).append(next_state)


def _clarify_or_escalate(session: dict, state: str) -> dict:
    """Re-ask an unclear answer once; on the next unclear answer end the call
    and flag the candidate for human review."""
    counts = session.setdefault("clarifications", {})
    counts[state] = counts.get(state, 0) + 1
    if counts[state] > MAX_CLARIFICATIONS:
        _transition_state(session, "done")
        session["needs_human_review"] = f"unclear answer in {state}"
        _update_candidate_status(session, "pending_human_review")
        return {"action": "end_call", "audio_file": "closing", "state": "done"}
    return {"action": "dynamic", "dynamic_text": CLARIFY_PROMPTS[state], "state": state}


def process_response(call_sid: str, transcribed_text: str) -> dict:
    """
    Process candidate's transcribed response and return next action.

    Returns dict:
    {
        "action": "play_audio" | "end_call",
        "audio_file": "filename_without_extension",
        "dynamic_text": "text to generate audio for dynamically" (optional),
        "state": "new state name"
    }
    """
    session = get_session(call_sid)
    if not session:
        return {"action": "end_call", "audio_file": "closing"}

    if session.get("turn_count", 0) >= MAX_CALL_TURNS and session.get("state") not in ["done", "closing"]:
        session["state"] = "done"
        # Recorded on the session too, so the final summary write keeps this
        # status instead of overwriting it with interviewed/rejected.
        session["needs_human_review"] = "turn limit reached"
        _update_candidate_status(session, "pending_human_review")
        return {"action": "end_call", "audio_file": "closing", "state": "done"}

    state = session["state"]
    session["turn_count"] = session.get("turn_count", 0) + 1

    print(f"[conversation] State: {state} | Response: {transcribed_text}")

    # ── STATE: consent ──
    if state == "consent":
        session["transcript"].append({
            "question": "Do you consent to proceed?",
            "answer": transcribed_text
        })
        reply = classify_reply(transcribed_text)
        if reply == YES:
            session["consent_given"] = True
            _transition_state(session, "salary")
            return {"action": "play_audio", "audio_file": "salary_question", "state": "salary"}
        if reply == NO:
            session["consent_given"] = False
            _transition_state(session, "done")
            return {"action": "end_call", "audio_file": "consent_declined", "state": "done"}
        return _clarify_or_escalate(session, "consent")

    # ── STATE: salary ──
    elif state == "salary":
        session["transcript"].append({
            "question": "What is your expected annual salary in lakhs?",
            "answer": transcribed_text
        })
        parsed = parse_salary(transcribed_text)
        if parsed.needs_clarification:
            return _clarify_or_escalate(session, "salary")

        salary = parsed.annual_inr
        session["salary_answer"] = salary
        session["salary_confidence"] = parsed.confidence
        budget = session["budget"]
        print(f"[conversation] salary={salary} ({parsed.reason}, {parsed.confidence}) | budget={budget}")

        if not budget:
            # Job has no usable budget: record the expectation, continue the
            # interview, and let a human make the salary decision.
            session["needs_human_review"] = "job budget missing"
            _transition_state(session, "hr_questions")
            return {
                "action": "play_audio",
                "audio_file": "transition_to_hr",
                "state": "hr_questions"
            }
        if salary <= budget:
            # Salary within budget — proceed to HR questions
            _transition_state(session, "hr_questions")
            session["salary_accepted"] = True
            return {
                "action": "play_audio",
                "audio_file": "transition_to_hr",
                "state": "hr_questions"
            }
        else:
            # Salary over budget — negotiate once per call
            session["negotiation_prompt_count"] = session.get("negotiation_prompt_count", 0) + 1
            if session["negotiation_prompt_count"] > 1:
                session["state"] = "done"
                session["salary_accepted"] = False
                _update_candidate_status(session, "rejected")
                return {
                    "action": "end_call",
                    "audio_file": "salary_rejected",
                    "state": "done"
                }
            _transition_state(session, "salary_negotiation")
            return {
                "action": "play_audio",
                "audio_file": "salary_over_budget",
                "state": "salary_negotiation"
            }

    # ── STATE: salary_negotiation ──
    elif state == "salary_negotiation":
        session["transcript"].append({
            "question": "Would you be open to the company budget?",
            "answer": transcribed_text
        })
        reply = classify_reply(transcribed_text)

        if reply == YES:
            _transition_state(session, "hr_questions")
            session["salary_accepted"] = True
            return {
                "action": "play_audio",
                "audio_file": "transition_to_hr",
                "state": "hr_questions"
            }
        elif reply != NO:
            return _clarify_or_escalate(session, "salary_negotiation")
        else:
            _transition_state(session, "done")
            session["salary_accepted"] = False
            _update_candidate_status(session, "rejected")
            return {
                "action": "end_call",
                "audio_file": "salary_rejected",
                "state": "done"
            }

    # ── STATE: hr_questions ──
    elif state == "hr_questions":
        questions = session["questions"]
        idx = session["current_question_index"]

        # Save answer to previous question if there was one
        if idx > 0 and idx <= len(questions):
            session["transcript"].append({
                "question": questions[idx - 1],
                "answer": transcribed_text
            })

        # Check if more questions remain
        if idx < len(questions):
            session["current_question_index"] += 1
            return {
                "action": "dynamic",
                "dynamic_text": questions[idx],
                "state": "hr_questions"
            }
        else:
            # All questions done
            _transition_state(session, "closing")
            return {
                "action": "end_call",
                "audio_file": "closing",
                "state": "done"
            }

    return {"action": "end_call", "audio_file": "closing", "state": "done"}


def finalize_call(call_sid: str, reason: str | None = None):
    """
    Called when call ends. Generates summary and updates Supabase.

    Idempotent: the session is removed from memory atomically first, so a
    status callback and the post-call background task cannot both finalize it.
    `reason` marks calls that ended before the flow finished (hang-up, lost
    session) so they go to a human instead of being scored as complete.
    """
    session = _sessions.pop(call_sid, None) or persistence.load(call_sid)
    if not session:
        return
    persistence.mark_ended(call_sid)

    if reason:
        session["needs_human_review"] = reason

    transcript = session["transcript"]
    if not transcript:
        if reason:
            _update_candidate_status(session, "pending_human_review")
        return

    if session.get("consent_given") is False:
        # No interview took place; no LLM report is needed.
        summary = (f"{session['candidate_name']} declined consent to the automated screening call. "
                   "No interview was conducted.")
    else:
        with stage("summary_generation", call_sid=call_sid, candidate_id=session.get("candidate_id")):
            summary = _generate_summary(session)
    with stage("summary_db_write", call_sid=call_sid, candidate_id=session.get("candidate_id")):
        _save_summary(session, summary)


# ─── Helpers ───
# The legacy _is_yes and _extract_salary were replaced by calls/decision.py and
# calls/salary.py. The originals remain in git at commit 5d280df and are measured
# by backend/eval/decision and backend/eval/salary.


def _salary_lines(session: dict) -> tuple[str, str]:
    salary = session.get("salary_answer")
    salary_text = f"₹{salary:,}" if isinstance(salary, int) else "Not provided"
    accepted = session.get("salary_accepted")
    within = {True: "Yes", False: "No"}.get(accepted, "Not determined")
    return salary_text, within


def _generate_summary(session: dict) -> str:
    """Generate structured summary using Groq with bounded retries and human fallback."""
    transcript_text = "\n".join([
        f"Q: {item['question']}\nA: {item['answer']}"
        for item in session["transcript"]
    ])
    salary_text, within_budget = _salary_lines(session)

    prompt = f"""You are a senior HR interviewer writing a professional candidate evaluation report.

Candidate Name: {session['candidate_name']}
Position Applied For: {session['job_title']}
Annual Salary Expected: {salary_text}
Salary Within Budget: {within_budget}

Interview Transcript:
{transcript_text}

Write a detailed, professional candidate evaluation report with the following sections. Each section must be a well-written paragraph of 3-4 sentences. Do not use bullet points. Write in third person (refer to the candidate by name).

**Salary & Compensation Alignment**
Discuss the candidate's salary expectation, whether it aligns with the allocated budget, and any negotiation context if applicable.

**Interview Performance & Key Responses**
Summarize how the candidate responded to each question. Highlight specific answers they gave, quoting or paraphrasing their actual responses from the transcript. Evaluate the depth and relevance of their answers.

**Motivation & Career Trajectory**
Assess the candidate's reason for leaving their current role, their stated career goals, and whether their ambitions align with what this position offers.

**Communication & Professionalism**
Evaluate the clarity, confidence, and professionalism of the candidate's communication throughout the interview. Note any standout moments or concerns.

**Overall Recommendation**
Provide a clear hiring recommendation with justification based on all of the above. State whether the candidate should be moved to the next round, put on hold, or rejected, and why.

Write only the report. No preamble, no thinking tags, no meta-commentary. Output must be clean professional text only."""

    for attempt in range(1, 3):
        try:
            response = groq_client.chat.completions.create(
                model=GROQ_LLM_MODEL,
                messages=[
                    {"role": "system", "content": "You are a professional HR assistant."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=600,
                temperature=0.3,
                extra_body={"reasoning_effort": "none"}
            )
            summary = response.choices[0].message.content.strip()
            summary = re.sub(r'<think>.*?</think>', '', summary, flags=re.DOTALL).strip()
            if summary:
                return summary
        except Exception as e:
            print(f"[conversation] Summary generation failed (attempt {attempt}/2): {e}")

    print("[conversation] Summary generation failed after retry budget; flagging for human review.")
    return "Summary could not be generated. Flagged for human review."


def _update_candidate_status(session: dict, status: str):
    """Update candidate status in Supabase."""
    try:
        supabase.table("candidates").update(
            {"status": status}
        ).eq("id", session["candidate_id"]).execute()
    except Exception as e:
        print(f"[conversation] Failed to update status: {e}")


def _save_summary(session: dict, summary: str):
    """Save call summary and update final status in Supabase."""
    try:
        salary_accepted = session.get("salary_accepted")
        if session.get("needs_human_review") or "Flagged for human review" in summary:
            final_status = "pending_human_review"
        elif session.get("consent_given") is False:
            final_status = "consent_declined"
        else:
            final_status = "interviewed" if salary_accepted else "rejected"

        supabase.table("candidates").update({
            "status": final_status,
            "call_summary": summary,
        }).eq("id", session["candidate_id"]).execute()

        print(f"[conversation] Summary saved for candidate {session['candidate_id']} with status {final_status}")
    except Exception as e:
        print(f"[conversation] Failed to save summary: {e}")