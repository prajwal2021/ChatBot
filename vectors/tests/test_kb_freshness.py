"""What the chatbot tells KB Curation about its knowledge base: the version it has loaded and when it checks next,
and that a reload drops the saved answers that came from the old version."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

import main


class KbFreshnessTests(unittest.TestCase):
    def setUp(self):
        main._kb_feed_version.clear()
        main._kb_checked_at.clear()
        main._kb_loading.clear()

    def _check(self, fed, version, stored_hash):
        cleared = []
        with patch.object(main, "_kb_curation_feed", return_value=(True, fed, "lms-kb.docx", version)), \
             patch.object(main, "run_ingestion_from_bytes", return_value=3) as ingest, \
             patch.object(main, "_clear_answer_cache", side_effect=cleared.append), \
             patch.object(main, "_save_kb_hashes"), patch.object(main, "_record_kb_update"), \
             patch.dict(main._kb_hashes, {"lms": stored_hash}, clear=False):
            asyncio.run(main._check_agent("lms", {"collection": "lms", "kb_url": ""}))
        return ingest.called, cleared

    def test_a_new_version_is_loaded_reported_and_clears_saved_answers(self):
        loaded, cleared = self._check(b"PK new", 7, "kbc:old")
        self.assertTrue(loaded)
        self.assertEqual(cleared, ["lms"])
        self.assertEqual(main._kb_feed_version["lms"], 7)
        self.assertIn("lms", main._kb_checked_at)
        self.assertNotIn("lms", main._kb_loading)

    def test_the_same_document_keeps_saved_answers(self):
        import hashlib
        fed = b"PK same"
        loaded, cleared = self._check(fed, 4, "kbc:" + hashlib.md5(fed).hexdigest())
        self.assertFalse(loaded)
        self.assertEqual(cleared, [])
        self.assertEqual(main._kb_feed_version["lms"], 4)

    def test_the_document_is_only_downloaded_when_the_version_changed(self):
        calls = []

        class R:
            def __init__(self, url):
                self.url, self.status_code = url, 200
                self.content = b"PK doc"

            def raise_for_status(self):
                pass

            def json(self):
                return {"enabled": True, "version": 5, "entries": 2}

        def get(url, **kw):
            calls.append(url.rsplit("/", 1)[-1])
            return R(url)

        with patch.object(main, "KB_CURATION_URL", "https://kbc"), patch.object(main, "KB_CURATION_FEED_TOKEN", "t"), \
             patch("requests.get", side_effect=get):
            self.assertEqual(main._kb_curation_feed("lms", 5), (True, None, "", 5))
            self.assertEqual(calls, ["lms"])                       # only the small status call
            on, data, _, version = main._kb_curation_feed("lms", 4)
            self.assertEqual((on, data, version), (True, b"PK doc", 5))
            self.assertEqual(calls, ["lms", "lms", "document"])

    def test_an_unchanged_version_loads_nothing_but_counts_as_a_check(self):
        main._kb_feed_version["lms"] = 5
        with patch.object(main, "_kb_curation_feed", return_value=(True, None, "", 5)) as feed, \
             patch.object(main, "run_ingestion_from_bytes") as ingest, \
             patch.dict(main._kb_hashes, {"lms": "kbc:abc"}, clear=False):
            asyncio.run(main._check_agent("lms", {"collection": "lms", "kb_url": ""}))
        feed.assert_called_once_with("lms", 5)
        self.assertFalse(ingest.called)
        self.assertIn("lms", main._kb_checked_at)

    def test_agents_lists_the_version_and_the_schedule(self):
        main._kb_feed_version["lms"] = 7
        with patch.object(main, "_next_kb_check", return_value="2026-12-10T03:00:00+00:00"):
            lms = next(a for a in main.list_agents() if a["id"] == "lms")
        self.assertEqual(lms["kb_version"], 7)
        self.assertEqual(lms["kb_next_check_at"], "2026-12-10T03:00:00+00:00")
        self.assertEqual(lms["kb_poll_minutes"], main.KB_POLL_MINUTES)
        self.assertFalse(lms["kb_loading"])


if __name__ == "__main__":
    unittest.main()
