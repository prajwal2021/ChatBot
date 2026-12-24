"""Send SMS through Twilio and build the pieces of a text message."""

import logging
from datetime import date, timedelta

import httpx

from app.config import (
    BASE_PATH,
    TWILIO_ACCOUNT_SID,
    TWILIO_AUTH_TOKEN,
    TWILIO_FROM,
    WEB_ORIGIN,
)

log = logging.getLogger(__name__)


def clock(n: int) -> str:
    """Time of half-hour slot boundary n, counted from 8:00 (0 -> "8:00")."""
    hour = (8 + n // 2 - 1) % 12 + 1
    return f"{hour}:{'30' if n % 2 else '00'}"


def span(week: str, first: int, last: int) -> str:
    """Describe a stretch, e.g. "Mon Dec 21, 9:00–12:00". Slots are day * 18 + n."""
    d = date.fromisoformat(week) + timedelta(days=first // 18)
    return f"{d:%a %b} {d.day}, {clock(first % 18)}–{clock(last % 18 + 1)}"


def link(path: str) -> str:
    """Full URL of a web app page."""
    return WEB_ORIGIN + BASE_PATH + path


def send_text(phone: str, body: str) -> None:
    """Text a 10-digit US number. Never raises: a failed text must not fail the request."""
    if not (TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM):
        log.info("text not sent (no Twilio keys) to %s: %s", phone, body)
        return
    try:
        r = httpx.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_ACCOUNT_SID}/Messages.json",
            auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN),
            data={"To": f"+1{phone}", "From": TWILIO_FROM, "Body": body},
            timeout=10,
        )
        r.raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        log.error("text to %s failed: %s", phone, e)
