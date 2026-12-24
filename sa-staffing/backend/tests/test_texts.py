import logging

import httpx

from app import texts


def test_span():
    assert texts.span("2026-12-21", 2, 7) == "Mon Dec 21, 9:00–12:00"
    assert texts.span("2026-12-21", 18 + 10, 18 + 17) == "Tue Dec 22, 1:00–5:00"


def test_clock():
    assert [texts.clock(n) for n in (0, 1, 10, 18)] == ["8:00", "8:30", "1:00", "5:00"]


def test_link(monkeypatch):
    monkeypatch.setattr(texts, "WEB_ORIGIN", "https://x.ttu.edu")
    monkeypatch.setattr(texts, "BASE_PATH", "/sa")
    assert texts.link("/my-schedule") == "https://x.ttu.edu/sa/my-schedule"


def _no_post(*a, **k):
    raise AssertionError("httpx.post must not be called")


def test_no_keys_logs_only(monkeypatch, caplog):
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM"):
        monkeypatch.setattr(texts, k, "")
    monkeypatch.setattr(texts.httpx, "post", _no_post)
    with caplog.at_level(logging.INFO):
        texts.send_text("8065550101", "hi")
    assert "8065550101" in caplog.text


def _set_keys(monkeypatch):
    monkeypatch.setattr(texts, "TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setattr(texts, "TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setattr(texts, "TWILIO_FROM", "+18065550100")


def test_sends_with_keys(monkeypatch):
    _set_keys(monkeypatch)
    calls = []

    def fake_post(url, **kw):
        calls.append((url, kw))
        return httpx.Response(201, request=httpx.Request("POST", url))

    monkeypatch.setattr(texts.httpx, "post", fake_post)
    texts.send_text("8065550101", "hi")
    url, kw = calls[0]
    assert url == "https://api.twilio.com/2010-04-01/Accounts/AC1/Messages.json"
    assert kw["auth"] == ("AC1", "tok")
    assert kw["data"] == {"To": "+18065550101", "From": "+18065550100", "Body": "hi"}


def test_send_failure_logged(monkeypatch, caplog):
    _set_keys(monkeypatch)

    def boom(url, **kw):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(texts.httpx, "post", boom)
    texts.send_text("8065550101", "hi")
    assert any(r.levelno == logging.ERROR for r in caplog.records)

    caplog.clear()
    monkeypatch.setattr(
        texts.httpx,
        "post",
        lambda url, **kw: httpx.Response(400, request=httpx.Request("POST", url)),
    )
    texts.send_text("8065550101", "hi")
    assert any(r.levelno == logging.ERROR for r in caplog.records)
