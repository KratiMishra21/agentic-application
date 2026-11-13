import json
import os
import tempfile
import unittest

from backend.eval.common.cache import stable_hash, read_cache, write_cache
from backend.eval.common.io import read_json, write_json


class EvalCommonTests(unittest.TestCase):
    def test_stable_hash_is_deterministic(self):
        payload = {"a": 1, "b": [2, 3], "c": "x"}
        self.assertEqual(stable_hash(payload), stable_hash(payload))
        self.assertNotEqual(stable_hash(payload), stable_hash({"a": 1, "b": [3, 2]}))

    def test_cache_round_trip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            key = stable_hash({"resume_id": "r1"})
            written = write_cache(tmpdir, key, {"status": "ok"})
            self.assertTrue(os.path.exists(written))
            self.assertEqual(read_cache(tmpdir, key), {"status": "ok"})

    def test_json_round_trip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "out.json")
            write_json(path, {"x": 1})
            self.assertEqual(read_json(path), {"x": 1})


if __name__ == "__main__":
    unittest.main()
