import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import asyncio
import time
from fastapi import Request, BackgroundTasks
from fastapi.responses import Response
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse, Play, Record, Pause
from config import (
    TWILIO_ACCOUNT_SID,
    TWILIO_AUTH_TOKEN,
    TWILIO_PHONE_NUMBER,
    NGROK_URL,
    supabase,
)
from calls.conversation import (
    create_session,
    get_session,
    save_session,
    process_response,
    finalize_call,
)
from calls.transcribe import transcribe_audio_url
from telemetry import stage, event
from calls.voice import text_to_speech

twilio_client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)


# ─── Step 1: Initiate call ───

def initiate_call(candidate_id: str) -> dict:
    """
    Fetch candidate details and place a Twilio call.
    Called by POST /call/initiate from HR dashboard.
    """
    try:
        result = supabase.table("candidates").select(
            "id, name, phone, job_id, status"
        ).eq("id", candidate_id).single().execute()

        candidate = result.data
        if not candidate:
            return {"status": "error", "message": "Candidate not found"}

        if candidate["status"] not in ["shortlisted"]:
            return {
                "status": "error",
                "message": f"Candidate status is '{candidate['status']}' - only shortlisted candidates can be called"
            }

        reserve_response = supabase.table("candidates").update(
            {"status": "calling"}
        ).eq("id", candidate_id).eq("status", "shortlisted").execute()

        if not (reserve_response.data or []):
            return {
                "status": "error",
                "message": "Candidate is already being called or is no longer shortlisted.",
            }

        phone = candidate["phone"].strip()
        if not phone.startswith("+"):
            phone = f"+91{phone}"

        try:
            call = twilio_client.calls.create(
                to=phone,
                from_=TWILIO_PHONE_NUMBER,
                url=f"{NGROK_URL}/call/webhook?candidate_id={candidate_id}&job_id={candidate['job_id']}",
                # candidate_id lets the status callback act even when no session
                # exists (no-answer / busy / failed, or a session lost on restart).
                status_callback=f"{NGROK_URL}/call/status?candidate_id={candidate_id}",
                status_callback_method="POST",
                status_callback_event=["completed"],
            )
        except Exception:
            supabase.table("candidates").update({"status": "shortlisted"}).eq("id", candidate_id).execute()
            raise

        supabase.table("candidates").update(
            {"status": "call_initiated"}
        ).eq("id", candidate_id).execute()

        print(f"[call_handler] Call initiated: {call.sid} -> {phone}")
        return {"status": "success", "call_sid": call.sid, "to": phone}

    except Exception as e:
        print(f"[call_handler] initiate_call error: {e}")
        return {"status": "error", "message": str(e)}


# ─── Step 2: Twilio webhook — call connected ───

async def handle_webhook(request: Request) -> Response:
    """
    Twilio hits this when the candidate picks up.
    Plays opening message and starts recording consent response.
    """
    params = dict(request.query_params)
    candidate_id = params.get("candidate_id")
    job_id = params.get("job_id")
    call_sid = (await request.form()).get("CallSid", "unknown")

    response = VoiceResponse()

    # Create conversation session (idempotent: a duplicate webhook delivery
    # returns the existing session instead of resetting it).
    try:
        await asyncio.to_thread(create_session, call_sid, candidate_id, job_id)
    except Exception as e:
        # Without candidate/job data the screening cannot run safely: apologise,
        # hang up, and leave the candidate for a human (see handle_status).
        print(f"[call_handler] create_session failed for {call_sid}: {e}")
        response.say("Sorry, we are unable to continue this call right now. "
                     "Our H R team will contact you. Goodbye.", voice="alice")
        response.hangup()
        return Response(content=str(response), media_type="application/xml")

    # Play opening message
    response.play(f"{NGROK_URL}/audio/calls/opening.mp3")

    # Record candidate's consent response
    response.record(
        action=f"{NGROK_URL}/call/recording?call_sid={call_sid}&state=consent",
        method="POST",
        max_length=10,
        timeout=5,
        play_beep=False,
        trim="trim-silence",
    )

    return Response(content=str(response), media_type="application/xml")


# ─── Step 3: Twilio recording callback ───

async def handle_recording(
    request: Request,
    background_tasks: BackgroundTasks
) -> Response:
    """
    Twilio hits this after each recording with the audio URL.
    Transcribes, processes response, plays next audio.
    """
    handler_started = time.perf_counter()
    form = await request.form()
    params = dict(request.query_params)

    call_sid = params.get("call_sid") or form.get("CallSid")
    recording_url = form.get("RecordingUrl", "")
    recording_sid = form.get("RecordingSid") or recording_url

    if recording_url:
        recording_url += ".wav"

    session = get_session(call_sid)
    if not session:
        response = VoiceResponse()
        response.play(f"{NGROK_URL}/audio/calls/closing.mp3")
        response.hangup()
        return Response(content=str(response), media_type="application/xml")

    # Duplicate delivery of the same recording: answer with the same TwiML and
    # do not advance the state machine a second time.
    processed = session.setdefault("processed_recordings", {})
    if recording_sid and recording_sid in processed:
        print(f"[call_handler] duplicate recording callback {recording_sid} ignored")
        cached = processed[recording_sid] or str(VoiceResponse())  # None = first delivery still running
        return Response(content=cached, media_type="application/xml")
    if recording_sid:
        processed[recording_sid] = None  # claim before any await so a concurrent duplicate cannot advance the FSM

    # Transcribe what candidate said. Blocking network I/O runs in a worker
    # thread so one call's transcription does not stall every other call.
    transcribed = ""
    if recording_url:
        await asyncio.sleep(1)  # small delay so Twilio finishes processing
        with stage("transcription", call_sid=call_sid, state=session.get("state")):
            transcribed = await asyncio.to_thread(transcribe_audio_url, recording_url)

    if not transcribed:
        transcribed = "unclear"

    # Process through state machine
    with stage("decision_logic", call_sid=call_sid):
        action = await asyncio.to_thread(process_response, call_sid, transcribed)

    response = VoiceResponse()

    if action["action"] == "end_call":
        response.play(f"{NGROK_URL}/audio/calls/{action['audio_file']}.mp3")
        response.pause(length=1)
        response.hangup()
        # Generate and save summary in background
        background_tasks.add_task(finalize_call, call_sid)

    elif action["action"] == "play_audio":
        response.play(f"{NGROK_URL}/audio/calls/{action['audio_file']}.mp3")
        response.record(
            action=f"{NGROK_URL}/call/recording?call_sid={call_sid}",
            method="POST",
            max_length=30,
            timeout=5,
            play_beep=False,
            trim="trim-silence",
        )

    elif action["action"] == "dynamic":
        # Generate fresh audio for dynamic text
        dynamic_text = action["dynamic_text"]
        # Unique per call and turn: Twilio may cache media by URL, so reusing
        # one filename per call could replay a previous prompt.
        filename = f"dynamic_{call_sid}_{session.get('turn_count', 0)}"
        with stage("tts_generation", call_sid=call_sid):
            audio_path = await asyncio.to_thread(text_to_speech, dynamic_text, filename)

        if audio_path:
            response.play(f"{NGROK_URL}{audio_path}")
        else:
            # Fallback to Twilio's built-in TTS if generation fails
            response.say(dynamic_text, voice="alice")

        response.record(
            action=f"{NGROK_URL}/call/recording?call_sid={call_sid}",
            method="POST",
            max_length=30,
            timeout=5,
            play_beep=False,
            trim="trim-silence",
        )

    twiml = str(response)
    if recording_sid:
        processed[recording_sid] = twiml
    if action["action"] != "end_call":
        await asyncio.to_thread(save_session, session)
    event("webhook_response", call_sid=call_sid, action=action["action"], state=action.get("state"),
          duration_ms=round((time.perf_counter() - handler_started) * 1000, 2),
          recording_duration_s=form.get("RecordingDuration"))
    return Response(content=twiml, media_type="application/xml")


# ─── Step 4: Call status callback ───

async def handle_status(request: Request) -> Response:
    """
    Twilio hits this when the call ends (status_callback_event=['completed'] is
    sent for every terminal status: completed, no-answer, busy, failed, canceled).

    - no-answer / busy / failed / canceled: no conversation took place. Count the
      attempt; retry later (back to 'shortlisted') or mark 'unreachable' after 2.
    - completed: if the conversation did not reach its end (hang-up mid-call, or
      the session was lost), finalize what exists and flag for a human.
    The candidate id comes from the callback URL, so this works even when no
    in-memory session exists.
    """
    form = await request.form()
    call_sid = form.get("CallSid")
    call_status = form.get("CallStatus")
    session = await asyncio.to_thread(get_session, call_sid)
    candidate_id = request.query_params.get("candidate_id") or (session or {}).get("candidate_id")

    print(f"[call_handler] Call {call_sid} ended with status: {call_status}")
    event("call_status", call_sid=call_sid, candidate_id=candidate_id, call_status=call_status,
          call_duration_s=form.get("CallDuration"), session_state=(session or {}).get("state"),
          turns=(session or {}).get("turn_count"))
    if not candidate_id:
        return Response(content="OK", media_type="text/plain")

    def _candidate():
        return supabase.table("candidates").select(
            "status, call_attempts"
        ).eq("id", candidate_id).single().execute().data or {}

    def _set(payload):
        supabase.table("candidates").update(payload).eq("id", candidate_id).execute()

    if call_status in ["no-answer", "busy", "failed", "canceled"]:
        candidate = await asyncio.to_thread(_candidate)
        # Only act on a call that is still in flight; never overwrite a final status.
        if candidate.get("status") in ("calling", "call_initiated"):
            attempts = (candidate.get("call_attempts") or 0) + 1
            new_status = "unreachable" if attempts >= 2 else "shortlisted"  # shortlisted = retry later
            await asyncio.to_thread(_set, {"status": new_status, "call_attempts": attempts})
        if session:
            await asyncio.to_thread(finalize_call, call_sid)

    elif call_status == "completed":
        if session:
            finished = session.get("state") in ("done", "closing")
            reason = None if finished else f"call ended during '{session.get('state')}' before the screening finished"
            await asyncio.to_thread(finalize_call, call_sid, reason)
        else:
            candidate = await asyncio.to_thread(_candidate)
            if candidate.get("status") in ("calling", "call_initiated"):
                # Answered call with no usable session (e.g. create_session failed,
                # or the server restarted and nothing was persisted).
                await asyncio.to_thread(_set, {"status": "pending_human_review"})

    return Response(content="OK", media_type="text/plain")
