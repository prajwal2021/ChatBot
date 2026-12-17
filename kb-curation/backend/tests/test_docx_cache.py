"""The chatbot's Word document is built once per distinct content and shared (release-check status, publish page,
chatbot feeds), so polling those pages no longer rebuilds a whole KB every few seconds."""
import threading
import time

from app import cb_docx

ITEMS = [{"entry_id": 1, "title": "Advising", "content": "## Contact\n- Call 806-555-0100", "position": 0},
         {"entry_id": 2, "title": "Tuition", "content": "Pay online.", "position": 1}]


def _counting(monkeypatch, delay=0.0):
    calls = []
    real = cb_docx._build

    def fake(items, bullets_as_steps=False):
        calls.append(1)
        time.sleep(delay)
        return real(items, bullets_as_steps)

    monkeypatch.setattr(cb_docx, "_build", fake)
    cb_docx._BUILT.clear()
    return calls


def test_same_items_are_built_once(monkeypatch):
    calls = _counting(monkeypatch)
    a = cb_docx.build([dict(i) for i in ITEMS], bullets_as_steps=True)
    b = cb_docx.build([dict(i) for i in ITEMS], bullets_as_steps=True)
    assert a == b and len(calls) == 1
    assert cb_docx.parse(a)                                    # still a document the chatbot's reader understands


def test_any_change_builds_again(monkeypatch):
    calls = _counting(monkeypatch)
    first = cb_docx.build(ITEMS, bullets_as_steps=True)
    changed = [dict(ITEMS[0]), {**ITEMS[1], "content": "Pay online or in person."}]
    second = cb_docx.build(changed, bullets_as_steps=True)
    cb_docx.build(ITEMS, bullets_as_steps=False)               # the option is part of what is built
    assert first != second and len(calls) == 3


def test_concurrent_requests_share_one_build(monkeypatch):
    calls = _counting(monkeypatch, delay=0.3)
    out = []
    threads = [threading.Thread(target=lambda: out.append(cb_docx.build(ITEMS, bullets_as_steps=True))) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1 and len(out) == 6 and len(set(out)) == 1


def test_a_failed_build_is_not_kept(monkeypatch):
    cb_docx._BUILT.clear()
    monkeypatch.setattr(cb_docx, "_build", lambda items, bullets_as_steps=False: (_ for _ in ()).throw(RuntimeError("boom")))
    try:
        cb_docx.build(ITEMS)
    except RuntimeError:
        pass
    assert not cb_docx._BUILT and not cb_docx._BUILDING
