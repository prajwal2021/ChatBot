"""Offering a person, the hand-off's own limits, and the answer cache for full-KB answers."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


class FakeRedis:
    def __init__(self):
        self.d, self.ttl = {}, {}

    def incr(self, k):
        self.d[k] = int(self.d.get(k, 0)) + 1
        return self.d[k]

    def expire(self, k, s):
        self.ttl[k] = s

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v, ex=None):
        self.d[k], self.ttl[k] = v, ex


class OfferTests(unittest.TestCase):
    def test_wants_person(self):
        for m in ("Can I talk to a person?", "I want to speak with an advisor", "connect me to a real human please",
                  "live agent", "Can I speak to someone about my transcript?", "transfer me to an advisor"):
            self.assertTrue(main.wants_person(m), m)
        for m in ("What is a personal statement?", "Who is my advisor?", "How do I apply?"):
            self.assertFalse(main.wants_person(m), m)

    def test_offer_only_when_asked_for_and_needed(self):
        ask = lambda msg, on=True: main.ChatRequest(message=msg, offer_person=on)  # noqa: E731
        self.assertEqual(main._offer(ask("When is spring break?"), True), main.OFFER_MARKER)       # couldn't answer
        self.assertEqual(main._offer(ask("Can I talk to a person?"), False), main.OFFER_MARKER)    # asked for one
        self.assertEqual(main._offer(ask("When is spring break?"), False), "")                     # answered
        self.assertEqual(main._offer(ask("When is spring break?", on=False), True), "")            # other callers: plain text


class HandoffLimitTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.agent = next(iter(main.AGENTS))
        self.redis = FakeRedis()

    def _post(self, **extra):
        return self.client.post(f"/handoff/{self.agent}", json={"message": "Please help me with my transcript", **extra},
                                headers={"X-Real-IP": "10.1.2.3"})

    def test_honeypot_limit_and_keyed_visitor(self):
        sent = []
        with patch("ratelimit.r", self.redis), patch.object(main, "KB_CURATION_URL", "http://kbc"), \
             patch.object(main, "KB_CURATION_FEED_TOKEN", "k" * 40), \
             patch.object(main, "_send_handoff", side_effect=lambda a, p: (sent.append(p) or (200, {"ref": "K12-00001", "url": None}))):
            self.assertEqual(self._post(website="http://spam").json(), {"ref": None, "url": None})
            self.assertEqual(sent, [])                                            # a bot filled the hidden field: nothing kept
            for _ in range(main.HANDOFF_PER_HOUR):
                self.assertEqual(self._post().status_code, 200)
            self.assertEqual(self._post().status_code, 429)                       # its own limit, per hour
            import hashlib
            self.assertNotEqual(sent[0]["visitor"], hashlib.sha256(b"10.1.2.3").hexdigest()[:32])  # keyed, not a plain hash


class AnswerCacheTests(unittest.TestCase):
    def test_key_holds_kb_model_rules_and_normalized_question(self):
        agent = next(iter(main.AGENTS))
        with patch.dict(main._kb_hashes, {agent: "kbc:aaa"}, clear=False):
            a = main._answer_key(agent, "How do I apply?")
            self.assertEqual(a, main._answer_key(agent, "  how do i APPLY "))
            self.assertNotEqual(a, main._answer_key(agent, "How do I apply to grad school?"))
            with patch.dict(main._kb_hashes, {agent: "kbc:bbb"}, clear=False):
                self.assertNotEqual(a, main._answer_key(agent, "How do I apply?"))   # a new KB never serves an old answer
        with patch.dict(main._kb_hashes, {agent: ""}, clear=False):
            self.assertIsNone(main._answer_key(agent, "How do I apply?"))             # no known KB: no cache
        with patch.object(main, "FULL_KB_ANSWER_CACHE_HOURS", 0), patch.dict(main._kb_hashes, {agent: "kbc:aaa"}):
            self.assertIsNone(main._answer_key(agent, "How do I apply?"))

    def test_keep_and_read(self):
        r = FakeRedis()
        with patch("ratelimit.r", r):
            main._keep_answer("k", "Apply at apply.ttu.edu.")
            self.assertEqual(main._cached_answer("k"), "Apply at apply.ttu.edu.")
            self.assertEqual(r.ttl["k"], int(main.FULL_KB_ANSWER_CACHE_HOURS * 3600))
            self.assertIsNone(main._cached_answer(None))

    def test_audits_off_by_default(self):
        import os
        if "FULL_KB_AUDIT_SAMPLE_RATE" not in os.environ:
            self.assertEqual(main.FULL_KB_AUDIT_SAMPLE_RATE, 0)


if __name__ == "__main__":
    unittest.main()
