import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import time
import requests
import tempfile
from groq import Groq
from config import GROQ_API_KEY, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN
from calls.speech_gate import has_speech

_groq = Groq(api_key=GROQ_API_KEY)

# Skip ASR on recordings with no speech: Whisper otherwise invents text such as
# "Thank you." / "Okay." (see calls/speech_gate.py). SPEECH_GATE=off disables it.
SPEECH_GATE = os.getenv("SPEECH_GATE", "on").lower() != "off"

ASR_MODEL = "whisper-large-v3-turbo"
# Twilio waits about 15 s for a webhook response; the whole retry budget must
# finish well inside that, leaving time for the state machine and TTS.
TRANSCRIBE_DEADLINE_S = 9.0
DOWNLOAD_TIMEOUT_S = 4.0
ASR_TIMEOUT_S = 6.0


class TranscriptionError(RuntimeError):
    """The audio could not be downloaded or the ASR call failed (retryable)."""


def transcribe_audio_url(audio_url: str, max_attempts: int = 3,
                         deadline_s: float = TRANSCRIBE_DEADLINE_S) -> str:
    """
    Download audio from Twilio URL and transcribe using Groq Whisper API.

    Retries (bounded by max_attempts and deadline_s) only on download/API
    errors. A successful transcription that is empty (the candidate said
    nothing) is returned as "" at once, without retrying; so is a recording
    in which the speech gate finds no speech (ASR is not called).
    """
    started = time.monotonic()
    last_error = None
    for attempt in range(1, max_attempts + 1):
        tmp_path = None
        try:
            response = requests.get(
                audio_url,
                auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN),
                timeout=DOWNLOAD_TIMEOUT_S,
            )
            if response.status_code != 200:
                raise TranscriptionError(f"download failed with status {response.status_code}")

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(response.content)
                tmp_path = tmp.name

            if SPEECH_GATE and not has_speech(tmp_path):
                print("[transcribe] No speech detected; skipping ASR")
                return ""

            return _transcribe_file_or_raise(tmp_path, filename="recording.wav")

        except Exception as e:
            last_error = e
            print(f"[transcribe] Attempt {attempt}/{max_attempts} failed: {e}")
        finally:
            try:
                if tmp_path and os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except Exception:
                pass

        backoff = 0.5 * attempt
        if attempt < max_attempts and time.monotonic() - started + backoff < deadline_s:
            time.sleep(backoff)
        else:
            break

    print(f"[transcribe] Giving up after {attempt} attempt(s): {last_error}")
    return ""


def transcribe_audio_file(file_path: str) -> str:
    """Transcribe a local audio file using Groq Whisper API."""
    return _transcribe_file(file_path, filename=os.path.basename(file_path))


def _transcribe_file_or_raise(file_path: str, filename: str) -> str:
    try:
        with open(file_path, "rb") as f:
            result = _groq.audio.transcriptions.create(
                model=ASR_MODEL,
                file=(filename, f),
                response_format="text",
                language="en",
                timeout=ASR_TIMEOUT_S,
            )
    except Exception as e:
        raise TranscriptionError(f"Groq transcription error: {e}") from e
    text = result.strip() if isinstance(result, str) else result.text.strip()
    print(f"[transcribe] Transcribed: {text}")
    return text


def _transcribe_file(file_path: str, filename: str) -> str:
    """Core transcription function using Groq API ("" on failure)."""
    try:
        return _transcribe_file_or_raise(file_path, filename)
    except TranscriptionError as e:
        print(f"[transcribe] {e}")
        return ""


# ─── Quick test ───
if __name__ == "__main__":
    test_file = r"C:\Users\mishr\OneDrive\Desktop\AGENTIC-HR\public\audio\calls\opening.mp3"

    if os.path.exists(test_file):
        print("Testing transcription on: opening.mp3")
        text = transcribe_audio_file(test_file)
        print(f"\nResult: {text}")
    else:
        print("File not found")
