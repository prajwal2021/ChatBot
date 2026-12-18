"""The answer evaluator: full-KB answers are scored against the whole KB, the bots' own "not in the KB" phrasing
counts as not answered, and only checkable facts (numbers, links, emails, phones) count as possibly made up."""
import unittest

from evaluator import _extract_specific_terms, evaluate_response, says_not_answered

KB = """Tuition is $1,800.00 per course. Call 1-800-692-6877 or email k12@ttu.edu.
Apply at https://www.depts.ttu.edu/k12/apply/ before July 15."""


class EvaluatorTests(unittest.TestCase):
    def test_full_kb_answer_gets_a_real_score(self):
        answer = "Each course costs $1,800 and you can apply at https://www.depts.ttu.edu/k12/apply/?utm=x."
        e = evaluate_response("How much is a course?", answer, None, False, context_text=KB)
        assert e["context"] == "full_kb"
        assert e["answered"] is True
        assert e["flags"]["no_chunks_retrieved"] is False          # no retrieval step in full-KB mode
        assert e["flags"]["low_retrieval_confidence"] is False
        assert e["flags"]["hallucination_risk"] is False
        assert e["score"] == 1.0


    def test_a_number_not_in_the_kb_is_flagged(self):
        e = evaluate_response("How much?", "Each course costs $2,400 per semester at Texas Tech K-12.", None, False,
                              context_text=KB)
        assert e["flags"]["hallucination_risk"] is True
        assert e["score"] < 1.0


    def test_phone_numbers_compare_by_digits(self):
        e = evaluate_response("Phone?", "Call (800) 692-6877 for help with Gifted/Talented courses.", None, False,
                              context_text=KB)
        assert e["flags"]["hallucination_risk"] is False            # names and capitalised words aren't checked


    def test_the_bots_no_answer_phrasing_counts_as_not_answered(self):
        for text in ("The available information does not specify the SAT testing dates for 2027.",
                     "I cannot confirm from the available official information whether fifth grade is self-paced.",
                     "That is not covered in the available information, so please contact K-12 support."):
            assert says_not_answered(text), text
            e = evaluate_response("q", text, None, False, context_text=KB)
            assert e["answered"] is False and e["flags"]["fallback_triggered"] is True
        assert not says_not_answered("Tuition is $1,800 per course; the available information lists three payment plans.")


    def test_retrieved_chunks_still_work(self):
        e = evaluate_response("Cost?", "It is $1,800 per course.", [{"text": KB, "qdrant_score": 0.9}], False)
        assert e["context"] == "retrieved" and e["flags"]["hallucination_risk"] is False


    def test_terms(self):
        t = _extract_specific_terms("Pay $1,200.00 (or 15%) by 2027; see https://a.edu/x?y=1. Call 806.742.1234.")
        assert "806.742" not in t and "1234" not in t
        assert {"1200", "15%", "2027", "https://a.edu/x", "tel:8067421234"} <= t


class TraceExportFeedbackTests(unittest.TestCase):
    def test_trace_export_attaches_feedback(self):
        """Thumbs up/down saved on the log record reach the trace through its log id."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import logger
        import trace_export

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "traces" / "k12").mkdir(parents=True)
            (root / "logs").mkdir()
            (root / "traces" / "k12" / "2026-12-14.jsonl").write_text(
                json.dumps({"trace_id": "t1", "log_id": "L1"}) + "\n"
                + json.dumps({"trace_id": "t2", "log_id": "L2"}) + "\n")
            (root / "logs" / "2026-12-15.jsonl").write_text(
                json.dumps({"log_id": "L2", "feedback": {"type": "thumbs_down", "text": None}}) + "\n")
            with patch.object(trace_export, "TRACE_DIR", root / "traces"), patch.object(logger, "_LOGS_DIR", root / "logs"):
                traces = trace_export._read_traces("k12", "2026-12-14")
        self.assertIsNone(traces[0].get("feedback"))
        self.assertEqual(traces[1]["feedback"], "thumbs_down")

    def test_trace_export_serves_chatbots_added_later(self):
        """A chatbot added from KB Curation is readable while it exists, and after it is removed while its traces
        are still here; anything else (unknown, or a path) is refused."""
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from fastapi import HTTPException

        import trace_export
        from agents_config import AGENTS

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "old-bot").mkdir()
            with patch.object(trace_export, "TRACE_DIR", root), patch.dict(AGENTS, {"career-learning-academy": {"dynamic": True}}):
                self.assertEqual(trace_export._validated_agent("k12"), "k12")
                self.assertEqual(trace_export._validated_agent("career-learning-academy"), "career-learning-academy")
                self.assertEqual(trace_export._validated_agent("old-bot"), "old-bot")
                for bad in ("nobody", "../logs", "Old-Bot", ""):
                    with self.assertRaises(HTTPException):
                        trace_export._validated_agent(bad)
