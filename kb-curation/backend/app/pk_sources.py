"""Personal KB sources beyond uploaded text: web pages and Google Docs by link, scanned PDFs and pictures (read with
OCR), and a short AI summary of each source. personal.process calls these.

Fetching a link is done carefully, because the server sits inside the university network: only http(s) on the usual
ports, never an address inside the network (private, loopback, link-local…), checked again at every redirect, with
a size cap and a timeout. A page that needs a sign-in says so instead of saving a login screen.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import subprocess
import tempfile
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlsplit

import httpx

from . import ai

MAX_FETCH = 15 * 1024 * 1024       # bytes read from one link
MAX_OCR_PAGES = 150
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".gif"}
Progress = Callable[[str, int, int], None]        # (stage, done, total)


class FetchError(Exception):
    pass


# ── links ─────────────────────────────────────────────────────────────────────

GOOGLE = re.compile(r"^https://docs\.google\.com/(document|spreadsheets|presentation)/d/([\w-]{20,})")


def export_url(url: str) -> str:
    """A Google Docs, Sheets or Slides link becomes its plain-text export (works when it's shared by link)."""
    m = GOOGLE.match(url)
    if not m:
        return url
    kind, doc = m.groups()
    fmt = {"document": "txt", "spreadsheets": "csv", "presentation": "txt"}[kind]
    return f"https://docs.google.com/{kind}/d/{doc}/export?format={fmt}"


def _public(host: str, port: int) -> None:
    """Refuse a host that resolves to any address inside a network: the server must not be used to reach them."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise FetchError(f"Can't find the site {host}. Check the address.")
    for *_, addr in infos:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast:
            raise FetchError("That address is inside a private network, so it can't be added from here.")


def check_url(url: str) -> str:
    url = url.strip()
    if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) and not re.match(r"^https?://", url, re.I):
        raise FetchError("Only web links (https://…) can be added.")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise FetchError("That isn't a web address. Paste a link that starts with https://")
    if p.port not in (None, 80, 443):
        raise FetchError("Only links on the usual web ports can be added.")
    if p.username or p.password:
        raise FetchError("Leave the user name and password out of the link.")
    return url


def fetch(url: str) -> tuple[bytes, str, str]:
    """(body, content type, final address). Follows up to five redirects, checking each one."""
    url = check_url(url)
    with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=False,
                      headers={"User-Agent": "KB-Curation-PersonalKB/1.0 (+reads a page someone added to their knowledge base)"}) as c:
        for _ in range(6):
            p = urlsplit(url)
            _public(p.hostname, p.port or (443 if p.scheme == "https" else 80))
            try:
                with c.stream("GET", url) as r:
                    if r.is_redirect:
                        url = check_url(urljoin(url, r.headers.get("location", "")))
                        continue
                    if r.status_code in (401, 403):
                        raise FetchError("That page needs a sign-in, so it can't be read from here. Download it and upload the file instead."
                                         + (" For a Google file, share it as “Anyone with the link”." if "google.com" in url else ""))
                    if r.status_code == 404:
                        raise FetchError("That page doesn't exist (404). Check the link.")
                    if r.status_code >= 400:
                        raise FetchError(f"The site answered with an error ({r.status_code}). Try again later.")
                    body = bytearray()
                    for piece in r.iter_bytes():
                        body.extend(piece)
                        if len(body) > MAX_FETCH:
                            raise FetchError("That page is larger than 15 MB.")
                    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    return bytes(body), ctype, url
            except httpx.TimeoutException:
                raise FetchError("The site took too long to answer. Try again later.")
            except httpx.HTTPError as e:
                raise FetchError(f"Couldn't reach the site ({type(e).__name__}).")
    raise FetchError("The link redirects too many times.")


def page_text(html: bytes, url: str) -> tuple[str, str]:
    """(title, readable text) of a web page: the main content, without menus, scripts and footers where it can tell."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    title = (soup.title.string if soup.title and soup.title.string else "") or urlsplit(url).hostname or url
    for t in soup(["script", "style", "noscript", "svg", "iframe", "form", "nav", "footer", "header", "aside"]):
        t.decompose()
    main = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"}) or soup.body or soup
    lines = []
    for el in main.find_all(["h1", "h2", "h3", "h4", "p", "li", "td", "th", "pre", "blockquote", "dt", "dd"]):
        t = re.sub(r"\s+", " ", el.get_text(" ")).strip()
        if t and (not lines or t != lines[-1]):
            lines.append(("#" * int(el.name[1]) + " " + t) if el.name in ("h1", "h2", "h3", "h4") else t)
    text = "\n\n".join(lines) or main.get_text("\n")
    return re.sub(r"\s+", " ", title).strip()[:200], text


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ── OCR ───────────────────────────────────────────────────────────────────────

def _tesseract(image: Path) -> str:
    r = subprocess.run(["tesseract", str(image), "stdout", "-l", "eng", "--psm", "3"], capture_output=True, timeout=180)
    if r.returncode != 0:
        raise FetchError("The picture could not be read.")
    return r.stdout.decode("utf-8", "replace")


def ocr_image(path: Path, progress: Progress | None = None) -> str:
    if progress:
        progress("Reading the text in the picture", 0, 1)
    try:
        return _tesseract(path)
    except FileNotFoundError:
        raise FetchError("Pictures can't be read on this server yet (no OCR installed).")


def ocr_pdf(path: Path, progress: Progress | None = None) -> str:
    """The text of a scanned PDF: each page made into a picture and read, page by page."""
    try:
        pages = int(re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(path)], capture_output=True, timeout=60).stdout.decode())[1])
    except (TypeError, ValueError, FileNotFoundError, subprocess.SubprocessError):
        pages = 1
    if pages > MAX_OCR_PAGES:
        raise FetchError(f"This scanned PDF has {pages} pages; up to {MAX_OCR_PAGES} can be read. Split it and upload the parts.")
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for n in range(1, pages + 1):
            if progress:
                progress("Reading scanned pages", n - 1, pages)
            try:
                subprocess.run(["pdftoppm", "-r", "200", "-gray", "-png", "-f", str(n), "-l", str(n), str(path), f"{tmp}/p"],
                               capture_output=True, timeout=180, check=True)
            except FileNotFoundError:
                raise FetchError("Scanned PDFs can't be read on this server yet (no OCR installed).")
            except subprocess.SubprocessError:
                continue
            for img in sorted(Path(tmp).glob("p-*.png")):
                out.append(f"Page {n}\n{_tesseract(img).strip()}")
                img.unlink()
    if progress:
        progress("Reading scanned pages", pages, pages)
    return "\n\n".join(out)


# ── summary ───────────────────────────────────────────────────────────────────

SUMMARY = ("Summarize this document for someone deciding whether it answers their question. Two or three plain sentences: what "
           "it is, what it covers, and its date or version if it has one. No preamble.")


def summarize(title: str, text: str) -> str:
    """A short summary by the small model, or "" when the AI is off or fails (it's optional)."""
    if not ai.enabled() or len(text.strip()) < 200:
        return ""
    try:
        return ai.ask(SUMMARY, [{"role": "user", "content": f"Title: {title}\n\n{text[:14000]}"}], kind="small", max_tokens=300,
                      timeout=45, area="personal").strip()[:1200]
    except Exception:                                          # noqa: BLE001
        return ""
