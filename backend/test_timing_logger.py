import json
import os
import tempfile
import unittest

from backend.eval.common.timing import TimingLogger, timed_stage


class TimingLoggerTests(unittest.TestCase):
    def test_logger_writes_jsonl_fields(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "timings.jsonl")
            logger = TimingLogger(path)
            payload = logger.log(
                run_id="run-1",
                candidate_id="cand-1",
                stage="resume_extract",
                start=1700000000.0,
                duration_ms=42.5,
            )

            self.assertEqual(payload["run_id"], "run-1")
            self.assertEqual(payload["candidate_id"], "cand-1")
            self.assertEqual(payload["stage"], "resume_extract")
            self.assertEqual(payload["duration_ms"], 42.5)

            with open(path, "r", encoding="utf-8") as handle:
                row = json.loads(handle.readline())
            self.assertEqual(row["run_id"], "run-1")
            self.assertEqual(row["candidate_id"], "cand-1")
            self.assertIn("start", row)
            self.assertIn("timestamp_utc", row)

    def test_timed_stage_records_elapsed_ms(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "timings.jsonl")
            logger = TimingLogger(path)
            with timed_stage(logger, run_id="run-2", candidate_id="cand-2", stage="transcribe"):
                pass

            with open(path, "r", encoding="utf-8") as handle:
                row = json.loads(handle.readline())

            self.assertEqual(row["run_id"], "run-2")
            self.assertEqual(row["candidate_id"], "cand-2")
            self.assertEqual(row["stage"], "transcribe")
            self.assertGreaterEqual(row["duration_ms"], 0)


if __name__ == "__main__":
    unittest.main()
