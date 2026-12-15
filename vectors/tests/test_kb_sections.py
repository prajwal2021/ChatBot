"""The chatbot's traces name the KB Curation article and version behind an answer."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import kb_sections
from trace_emitter import build_trace


class KbSectionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(kb_sections, "_PATH", Path(self.tmp.name) / "kb_sections.json")
        self.p.start()
        kb_sections._state = None

    def tearDown(self):
        self.p.stop()
        kb_sections._state = None
        self.tmp.cleanup()

    def test_a_block_is_matched_to_its_article_whatever_the_spacing(self):
        kb_sections.store("k12", 7, [{"opener": "If asked questions about Refunds, answer with", "title": "Refunds",
                                      "entry_id": 3, "article_id": 12, "number": "KB0031001"}])
        self.assertEqual(kb_sections.article("k12", "If asked questions about  refunds, answer with:")["number"], "KB0031001")
        self.assertIsNone(kb_sections.article("k12", "Something else"))
        self.assertIsNone(kb_sections.article("lms", "If asked questions about Refunds, answer with"))
        self.assertEqual(kb_sections.version_label("k12"), "v7")
        kb_sections._state = None                              # read back from the file after a restart
        self.assertEqual(kb_sections.version("k12"), 7)
        kb_sections.clear("k12")
        self.assertIsNone(kb_sections.version_label("k12"))

    def test_the_trace_carries_the_version_and_the_articles(self):
        art = {"title": "Refunds", "entry_id": 3, "article_id": 12, "number": "KB0031001"}
        chunks = [{"chunk_id": "d_0", "source": "d", "text": "a", "qdrant_score": 0.9, "rank": 1, "section": "S", "article": art},
                  {"chunk_id": "d_1", "source": "d", "text": "b", "qdrant_score": 0.8, "rank": 2, "section": "S", "article": art},
                  {"chunk_id": "d_2", "source": "d", "text": "c", "qdrant_score": 0.7, "rank": 3}]
        t = build_trace("s", "k12", "q", {"chunks": chunks}, "answer", {}, "m", 1, 2, False, False, kb_version="v7")
        self.assertEqual((t["kb_version"], t["kb_source"]), ("v7", "kb_curation"))
        self.assertEqual(t["retrieval"]["articles"], [art])
        self.assertEqual(t["retrieval"]["chunks"][0]["article"]["number"], "KB0031001")
        self.assertIsNone(t["retrieval"]["chunks"][2]["article"])
        self.assertEqual(build_trace("s", "k12", "q", {"chunks": []}, "a", {}, "m", 1, 2, False, False)["kb_source"], "document")


if __name__ == "__main__":
    unittest.main()
