import unittest
from unittest.mock import patch

from backend.calls import transcribe


class TranscriptionRetryTests(unittest.TestCase):
    def test_audio_url_retry_recovers_after_transient_failure(self):
        calls = {"count": 0}

        class FakeResponse:
            status_code = 200
            content = b"audio"

        def fake_get(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] < 3:
                raise RuntimeError("transient failure")
            return FakeResponse()

        with patch.object(transcribe.requests, "get", side_effect=fake_get), \
             patch.object(transcribe, "_transcribe_file", return_value="hello world") as mock_transcribe:
            text = transcribe.transcribe_audio_url("https://example.com/audio.wav", max_attempts=3)

        self.assertEqual(text, "hello world")
        self.assertEqual(calls["count"], 3)
        self.assertEqual(mock_transcribe.call_count, 1)

    def test_audio_url_retry_surrenders_after_budget(self):
        def fake_get(*args, **kwargs):
            raise RuntimeError("persistent failure")

        with patch.object(transcribe.requests, "get", side_effect=fake_get), \
             patch.object(transcribe, "_transcribe_file", return_value=""):
            text = transcribe.transcribe_audio_url("https://example.com/audio.wav", max_attempts=2)

        self.assertEqual(text, "")


if __name__ == "__main__":
    unittest.main()
