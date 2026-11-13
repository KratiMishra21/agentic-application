import unittest
from unittest.mock import patch

from backend.calls import conversation


class FakeResponse:
    def __init__(self, data=None):
        self.data = data


class FakeTable:
    def __init__(self, parent, rows):
        self.parent = parent
        self.rows = rows

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def single(self):
        return self

    def execute(self):
        return FakeResponse(self.rows)


class FakeSupabase:
    def __init__(self):
        self.data = {
            "candidate": {"id": "cand-1", "name": "Jane", "phone": "+919999999999"},
            "job": {"id": "job-1", "title": "Engineer", "questions": '["Tell me about yourself","What are your goals?"]', "budget": 500000},
        }

    def table(self, name):
        if name == "candidates":
            return FakeTable(self, self.data["candidate"])
        if name == "jobs":
            return FakeTable(self, self.data["job"])
        raise ValueError(f"Unknown table {name}")


class CallInvariantTests(unittest.TestCase):
    def setUp(self):
        conversation._sessions.clear()
        self.supabase = FakeSupabase()

    def test_create_session_does_not_leak_or_replace(self):
        with patch.object(conversation, "supabase", self.supabase):
            first = conversation.create_session("call-42", "cand-1", "job-1")
            second = conversation.create_session("call-42", "cand-2", "job-2")
        self.assertIs(first, second)
        self.assertEqual(len(conversation._sessions), 1)
        self.assertEqual(second["candidate_id"], "cand-1")

    def test_state_history_is_monotonic_and_turns_are_bounded(self):
        with patch.object(conversation, "supabase", self.supabase):
            session = conversation.create_session("call-43", "cand-1", "job-1")
            result = conversation.process_response("call-43", "yes")
            self.assertEqual(result["audio_file"], "salary_question")
            self.assertEqual(session["state"], "salary")

            result = conversation.process_response("call-43", "5 lakh")
            self.assertEqual(result["audio_file"], "transition_to_hr")
            self.assertEqual(session["state"], "hr_questions")

            order = session["state_history"]
            self.assertEqual(order, ["consent", "salary", "hr_questions"])
            self.assertLessEqual(session["turn_count"], 3)

    def test_salary_over_budget_prompt_is_only_once(self):
        with patch.object(conversation, "supabase", self.supabase):
            session = conversation.create_session("call-44", "cand-1", "job-1")
            conversation.process_response("call-44", "yes")
            result = conversation.process_response("call-44", "7 lakh")
            self.assertEqual(result["audio_file"], "salary_over_budget")
            self.assertEqual(session["state"], "salary_negotiation")
            self.assertEqual(session["negotiation_prompt_count"], 1)

            result = conversation.process_response("call-44", "yes")
            self.assertEqual(result["audio_file"], "transition_to_hr")
            self.assertEqual(session["state"], "hr_questions")

    def test_turn_cap_flags_for_human_review(self):
        with patch.object(conversation, "supabase", self.supabase):
            session = conversation.create_session("call-45", "cand-1", "job-1")
            session["state"] = "hr_questions"
            session["turn_count"] = conversation.MAX_CALL_TURNS
            result = conversation.process_response("call-45", "answer")

        self.assertEqual(result["action"], "end_call")
        self.assertEqual(result["state"], "done")
        self.assertEqual(session["state"], "done")


if __name__ == "__main__":
    unittest.main()
