"""The release check: KB Curation loads a candidate KB document and asks test questions against it, answered the way
a live full-KB answer is, without touching the live index."""
from __future__ import annotations

import io
import unittest
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient

import main

TOKEN = "t" * 40


def _doc(*paragraphs: str) -> bytes:
    d = Document()
    for p in paragraphs:
        d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def _fake_answer(question, passages, **kw):
    seen = " ".join(p["text"] for p in passages)
    yield "Refunds take 10 business days." if "10 business days" in seen else "The available information does not specify that."


class ReleaseCheckTests(unittest.TestCase):
    def setUp(self):
        main._GATE_KBS.clear()
        self.client = TestClient(main.app)
        self.agent = next(iter(main.AGENTS))
        self.doc = _doc("If asked questions about Refunds, answer with:", "Refunds take 10 business days after approval.")

    def _post_kb(self, data, token=TOKEN):
        return self.client.post(f"/release-check/{self.agent}/kb?filename=kb.docx", content=data, headers={"X-Feed-Token": token})

    def test_passages_come_from_the_document_without_an_index(self):
        with patch.object(main, "get_client", side_effect=AssertionError("the index must not be touched")):
            passages = main.gate_passages(self.doc, "kb.docx")
        self.assertTrue(passages)
        self.assertIn("10 business days", " ".join(p["text"] for p in passages))

    def test_token_is_required(self):
        with patch.object(main, "KB_CURATION_FEED_TOKEN", TOKEN):
            self.assertEqual(self._post_kb(self.doc, token="wrong").status_code, 401)
        with patch.object(main, "KB_CURATION_FEED_TOKEN", ""):
            self.assertEqual(self._post_kb(self.doc).status_code, 401)   # no token configured: closed

    def test_load_then_answer_from_the_candidate(self):
        with patch.object(main, "KB_CURATION_FEED_TOKEN", TOKEN), patch.object(main, "stream_answer", _fake_answer), \
             patch.object(main, "log_interaction", side_effect=AssertionError("no logs")), \
             patch.object(main, "add_turn", side_effect=AssertionError("no sessions")):
            r = self._post_kb(self.doc)
            self.assertEqual(r.status_code, 200)
            kb = r.json()["kb"]
            self.assertEqual(self._post_kb(self.doc).json()["kb"], kb)          # same document, same key
            a = self.client.post(f"/release-check/{self.agent}/answer", json={"kb": kb, "question": "How long do refunds take?"},
                                 headers={"X-Feed-Token": TOKEN}).json()
            self.assertEqual(a["answer"], "Refunds take 10 business days.")
            self.assertTrue(a["answered"])
            other = self._post_kb(_doc("If asked questions about Parking, answer with:", "Parking is free.")).json()["kb"]
            b = self.client.post(f"/release-check/{self.agent}/answer", json={"kb": other, "question": "How long do refunds take?"},
                                 headers={"X-Feed-Token": TOKEN}).json()
            self.assertFalse(b["answered"])
            gone = self.client.post(f"/release-check/{self.agent}/answer", json={"kb": "0" * 64, "question": "x"},
                                    headers={"X-Feed-Token": TOKEN})
            self.assertEqual(gone.status_code, 404)

    def test_only_the_last_few_documents_are_kept(self):
        with patch.object(main, "KB_CURATION_FEED_TOKEN", TOKEN):
            for i in range(main._GATE_KEEP + 2):
                self._post_kb(_doc(f"Version {i} text."))
        self.assertEqual(len(main._GATE_KBS), main._GATE_KEEP)


if __name__ == "__main__":
    unittest.main()
