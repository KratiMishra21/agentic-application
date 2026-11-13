import unittest
from unittest.mock import patch

from backend.calls import call_handler


class FakeResponse:
    def __init__(self, data=None):
        self.data = data if data is not None else []


class FakeTable:
    def __init__(self, parent):
        self.parent = parent
        self._result = None
        self._payload = None
        self._conditions = []

    def select(self, *_args, **_kwargs):
        self._result = "select"
        return self

    def eq(self, key, value):
        self._conditions.append((key, value))
        return self

    def single(self):
        return self

    def update(self, payload):
        self._payload = payload
        self._conditions = list(self._conditions)
        return self

    def execute(self):
        if self._payload is not None:
            if self._payload.get("status") == "calling":
                if self._conditions == [("id", self.parent.candidate_id), ("status", "shortlisted")]:
                    return FakeResponse([{"id": self.parent.candidate_id, "status": "calling"}])
                return FakeResponse([])
            if self._payload.get("status") == "call_initiated":
                return FakeResponse([{"id": self.parent.candidate_id, "status": "call_initiated"}])
            if self._payload.get("status") == "shortlisted":
                return FakeResponse([{"id": self.parent.candidate_id, "status": "shortlisted"}])
            return FakeResponse([])

        if self._result == "select":
            return FakeResponse({
                "id": self.parent.candidate_id,
                "name": "Jane Doe",
                "phone": "9999999999",
                "job_id": "job-1",
                "status": "shortlisted",
            })
        return FakeResponse([])


class FakeSupabase:
    def __init__(self):
        self.candidate_id = "cand-42"
        self.table_calls = []

    def table(self, name):
        self.table_calls.append(name)
        return FakeTable(self)


class FakeTwilioCalls:
    def __init__(self):
        self.created = []

    def create(self, **kwargs):
        self.created.append(kwargs)
        class FakeCall:
            sid = "call-123"
        return FakeCall()


class DuplicateCallGuardTests(unittest.TestCase):
    def test_initiate_call_reserves_candidate_once(self):
        fake_supabase = FakeSupabase()
        fake_twilio = FakeTwilioCalls()

        with patch.object(call_handler, "supabase", fake_supabase), \
             patch.object(call_handler, "twilio_client", type("TwilioClient", (), {"calls": fake_twilio})()):
            result = call_handler.initiate_call("cand-42")

        self.assertEqual(result["status"], "success")
        self.assertEqual(len(fake_twilio.created), 1)
        self.assertEqual(fake_twilio.created[0]["to"], "+919999999999")

    def test_initiate_call_skips_if_not_shortlisted(self):
        class NotShortlistedTable(FakeTable):
            def execute(self):
                if self._payload is not None:
                    return FakeResponse([])
                return FakeResponse({
                    "id": self.parent.candidate_id,
                    "name": "Jane Doe",
                    "phone": "9999999999",
                    "job_id": "job-1",
                    "status": "call_initiated",
                })

        class NotShortlistedSupabase(FakeSupabase):
            def table(self, name):
                return NotShortlistedTable(self)

        fake_supabase = NotShortlistedSupabase()
        fake_twilio = FakeTwilioCalls()

        with patch.object(call_handler, "supabase", fake_supabase), \
             patch.object(call_handler, "twilio_client", type("TwilioClient", (), {"calls": fake_twilio})()):
            result = call_handler.initiate_call("cand-42")

        self.assertEqual(result["status"], "error")
        self.assertEqual(fake_twilio.created, [])


if __name__ == "__main__":
    unittest.main()
