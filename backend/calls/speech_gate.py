"""Speech gate: skip ASR on recordings that contain no speech.

Whisper invents text on silent or noise-only audio ("Thank you.", "Okay."); on 7
real-call recordings with no speech it produced words in 18 of 21 runs
(results/asr/asr_summary.json). Silero VAD (MIT, ONNX, CPU) is trained to separate
speech from background noise; parameters are the package defaults, not tuned on our
data. If the VAD itself fails, the gate fails open (the recording is transcribed).
"""
from __future__ import annotations

import threading

# numpy / scipy / torch are imported inside the functions: importing this module
# stays cheap, and nothing heavy loads when the gate is off.
_lock = threading.Lock()
_model = None


def _get_model():
    global _model
    with _lock:
        if _model is None:
            from silero_vad import load_silero_vad
            _model = load_silero_vad(onnx=True)
        return _model


def _read_mono_16k(path: str):
    import numpy as np
    from scipy.io import wavfile
    from scipy.signal import resample_poly
    sr, data = wavfile.read(path)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if data.dtype == np.int16:
        x = data.astype(np.float32) / 32768.0
    elif data.dtype == np.int32:
        x = data.astype(np.float32) / 2147483648.0
    elif data.dtype == np.uint8:
        x = (data.astype(np.float32) - 128.0) / 128.0
    else:
        x = data.astype(np.float32)
    if sr != 16000:
        g = np.gcd(sr, 16000)
        x = resample_poly(x, 16000 // g, sr // g).astype(np.float32)
    return x


def speech_seconds(path: str) -> float:
    """Seconds of detected speech in a wav file (Silero VAD defaults)."""
    import torch
    from silero_vad import get_speech_timestamps
    x = torch.from_numpy(_read_mono_16k(path))
    model = _get_model()
    with _lock:  # the ONNX wrapper keeps per-call state; serialise use
        ts = get_speech_timestamps(x, model, sampling_rate=16000)
    return sum(t["end"] - t["start"] for t in ts) / 16000.0


def warm_up_in_background() -> None:
    """Load the model at server start (importing torch + the model takes ~20 s, more
    than Twilio's 15 s webhook limit, so it must not happen inside a call)."""
    def _load():
        try:
            _get_model()
            print("[speech_gate] VAD model loaded")
        except Exception as e:
            print(f"[speech_gate] VAD unavailable, gate disabled: {e}")
    threading.Thread(target=_load, name="speech-gate-warmup", daemon=True).start()


def has_speech(path: str) -> bool:
    """False only when the VAD ran and found no speech. Fails open (True) if the
    model is not loaded yet or the VAD raises, so an answer is never dropped
    because of the gate itself."""
    if _model is None:
        return True
    try:
        return speech_seconds(path) > 0
    except Exception as e:
        print(f"[speech_gate] VAD failed, transcribing anyway: {e}")
        return True
