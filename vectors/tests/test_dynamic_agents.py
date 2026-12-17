"""Chatbots spun up in KB Curation: listed there, served here without a code change, never touching the built-in ones."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

import dynamic_agents
import main

CLA = {"key": "career-learning-academy", "display_name": "Career Learning Academy", "description": "Short career courses",
       "tagline": "Ask about career courses.", "greeting": "Hi! Ask me about the academy.",
       "guardrails": "You are the Career Learning Academy assistant for Texas Tech University. Only answer about it.",
       "scope_words": ["career", "academy", "courses", "bad word!"], "contact": {"phone": "806-555-0199", "other": "x"},
       "suggestions": ["What courses are offered?", "", "How do I enroll?"], "kb_chars": 900, "full_kb": True}


class Clean(unittest.TestCase):
    def setUp(self):
        self.before = dict(main.AGENTS)

    def tearDown(self):
        dynamic_agents.apply([])                                   # drop whatever a test added
        main.AGENTS.clear()
        main.AGENTS.update(self.before)


class ConfigTests(Clean):
    def test_an_entry_like_the_built_in_ones(self):
        cfg = dynamic_agents.config_for(CLA)
        self.assertEqual(cfg["collection"], "kbc_career_learning_academy")
        self.assertTrue(cfg["full_kb_context"] and not cfg["article_context"])
        self.assertEqual(cfg["suggestions"], ["What courses are offered?", "How do I enroll?"])
        self.assertEqual(cfg["contact"], {"phone": "806-555-0199"})
        self.assertEqual(cfg["scope_terms"], [r"\bcareer\b", r"\bacademy\b", r"\bcourses\b"])
        self.assertEqual((cfg["routing_terms"], cfg["refer_out"], cfg["dynamic"]), ([], False, True))
        large = dynamic_agents.config_for({**CLA, "full_kb": False})
        self.assertTrue(large["article_context"] and not large["full_kb_context"])

    def test_built_in_and_bad_keys_are_refused(self):
        for key in ("k12", "ttu-online", "lms", "../etc", "", "UPPER CASE", "x" * 41):
            self.assertIsNone(dynamic_agents.config_for({**CLA, "key": key}), key)

    def test_apply_adds_changes_and_removes_only_its_own(self):
        built_in = {k: dict(v) for k, v in main.AGENTS.items()}
        self.assertEqual(dynamic_agents.apply([CLA, {**CLA, "key": "k12", "display_name": "Hijack"}]), (["career-learning-academy"], [], []))
        self.assertIs(main.AGENTS, dynamic_agents.AGENTS)           # the same table the chat endpoints read
        self.assertEqual(main.AGENTS["k12"], built_in["k12"])        # a built-in chatbot is never replaced
        self.assertEqual(dynamic_agents.apply([CLA]), ([], [], []))
        self.assertEqual(dynamic_agents.apply([{**CLA, "greeting": "Hello"}]), ([], ["career-learning-academy"], []))
        self.assertEqual(dynamic_agents.apply([]), ([], [], ["career-learning-academy"]))
        self.assertNotIn("career-learning-academy", main.AGENTS)
        self.assertEqual(set(main.AGENTS), set(built_in))

    def test_saved_list_comes_back_after_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "agents.json"
            dynamic_agents.save(path, [CLA])
            dynamic_agents.apply([])
            self.assertEqual(dynamic_agents.load(path), ["career-learning-academy"])
            path.write_text("not json")
            self.assertEqual(dynamic_agents.load(path), [])          # a broken file is ignored, not fatal


class ServerTests(Clean):
    def setUp(self):
        super().setUp()
        self.client = TestClient(main.app)

    def _refresh(self, listed, status=200):
        resp = MagicMock(status_code=status)
        resp.json.return_value = {"agents": listed}
        resp.raise_for_status.side_effect = None if status < 400 else RuntimeError(status)
        with tempfile.TemporaryDirectory() as d, patch.object(main, "KB_CURATION_URL", "http://kbc"), \
             patch.object(main, "KB_CURATION_FEED_TOKEN", "t" * 40), patch.object(main, "_dynamic_agents_path", Path(d) / "a.json"), \
             patch("requests.get", return_value=resp) as get:
            main._refresh_dynamic_agents()
            saved = json.loads((Path(d) / "a.json").read_text()) if (Path(d) / "a.json").exists() else None
        self.assertEqual(get.call_args.args[0], "http://kbc/api/chatbot-feed")
        return saved

    def test_list_from_kb_curation_is_served(self):
        self.assertEqual(self._refresh([CLA]), [CLA])
        agents = {a["id"]: a for a in self.client.get("/agents").json()}
        a = agents["career-learning-academy"]
        self.assertEqual((a["display_name"], a["dynamic"], a["tagline"]), ("Career Learning Academy", True, "Ask about career courses."))
        self.assertEqual(a["suggestions"], ["What courses are offered?", "How do I enroll?"])
        self.assertFalse(agents["k12"]["dynamic"])

    def test_kb_curation_down_keeps_what_is_loaded(self):
        self._refresh([CLA])
        self.assertIsNone(self._refresh([], status=502))
        self.assertIn("career-learning-academy", main.AGENTS)
        self._refresh([], status=404)                               # an older KB Curation without the list: no change
        self.assertIn("career-learning-academy", main.AGENTS)

    def test_not_ready_until_its_knowledge_base_is_loaded(self):
        self._refresh([CLA])
        with patch.dict(main._kb_hashes, {}, clear=False), patch.object(main, "is_rate_limited", return_value=False), \
             patch.object(main, "_crisis_check", new=AsyncMock(return_value=False)), patch.object(main, "log_interaction"):
            main._kb_hashes.pop("career-learning-academy", None)
            r = self.client.post("/chat/career-learning-academy", json={"message": "What courses are offered?"})
            ready = next(a for a in self.client.get("/agents").json() if a["id"] == "career-learning-academy")["ready"]
        self.assertEqual(r.status_code, 200)
        self.assertIn("still being set up", r.text)
        self.assertIs(ready, False)
        with patch.dict(main._kb_hashes, {"career-learning-academy": "kbc:abc"}), patch.object(main, "is_rate_limited", return_value=False), \
             patch.object(main, "_crisis_check", new=AsyncMock(return_value=False)), patch.object(main, "log_interaction"), \
             patch.object(main, "add_turn"), patch.object(main, "get_history", return_value=[]):
            r = self.client.post("/chat/career-learning-academy", json={"message": "Hi there"})
        self.assertEqual(r.text, "Hi! Ask me about the academy.")                # its own greeting, not a whole-KB answer


if __name__ == "__main__":
    unittest.main()
