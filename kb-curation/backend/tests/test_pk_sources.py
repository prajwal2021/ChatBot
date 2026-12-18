"""Personal KB sources: links (safe fetching, Google exports, readable page text, refresh only when changed), OCR for
pictures and scanned PDFs, progress, tags."""
from __future__ import annotations

import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from conftest import needs_db


def test_links_never_reach_inside_the_network(monkeypatch) -> None:
    from app import pk_sources as ps

    for bad in ("ftp://x.org/a", "https://user:pw@x.org/", "https://x.org:8443/"):
        with pytest.raises(ps.FetchError):
            ps.check_url(bad)
    assert ps.check_url("www.ttu.edu/a") == "https://www.ttu.edu/a"
    for ip in ("127.0.0.1", "10.1.2.3", "192.168.0.9", "169.254.169.254", "::1", "172.16.5.5", "100.64.0.1"):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, ip=ip, **k: [(None, None, None, "", (ip, 443))])
        with pytest.raises(ps.FetchError, match="private network"):
            ps._public("internal.example", 443)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, "", ("129.118.1.1", 443))])
    ps._public("www.ttu.edu", 443)                                           # a public address is fine


def test_google_exports_and_page_text() -> None:
    from app import pk_sources as ps

    assert ps.export_url("https://docs.google.com/document/d/1rISnzSY-HCacj7mYCcKiIsxANkBmIVp_oc0x8WPTZBg/edit?usp=sharing") \
        == "https://docs.google.com/document/d/1rISnzSY-HCacj7mYCcKiIsxANkBmIVp_oc0x8WPTZBg/export?format=txt"
    assert ps.export_url("https://docs.google.com/spreadsheets/d/abcdefghijklmnopqrstuvwxyz/edit#gid=0").endswith("export?format=csv")
    assert ps.export_url("https://www.ttu.edu/a") == "https://www.ttu.edu/a"
    html = b"""<html><head><title> Late work  policy </title><script>x()</script></head><body><nav>Home | About</nav>
      <main><h1>Late work</h1><p>Up to   72 hours late.</p><ul><li>10% per day</li></ul></main><footer>(c) TTU</footer></body></html>"""
    title, text = ps.page_text(html, "https://x.org/p")
    assert title == "Late work policy"
    assert text == "# Late work\n\nUp to 72 hours late.\n\n10% per day"                # no menu, script or footer


TOOLS = shutil.which("tesseract") and shutil.which("pdftoppm")


def _text_pdf(path: Path, words: str) -> None:
    """A one-page PDF with big text, written by hand (no PDF library needed)."""
    stream = f"BT /F1 24 Tf 40 700 Td ({words}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


@pytest.mark.skipif(not TOOLS, reason="needs tesseract and pdftoppm (OCR)")
def test_pictures_and_scanned_pdfs_are_read(tmp_path) -> None:
    from app import personal as pk

    _text_pdf(tmp_path / "t.pdf", "Extensions are capped at seven days")
    subprocess.run(["pdftoppm", "-r", "150", "-png", "-singlefile", str(tmp_path / "t.pdf"), str(tmp_path / "page")], check=True)
    seen, ocr = [], []
    text = pk.read_file(tmp_path / "page.png", "scan.png", lambda *a: seen.append(a), ocr)
    assert "capped at seven days" in text.lower() and ocr == [True] and seen
    if shutil.which("sips"):                                                  # macOS: a picture-only PDF, as a scanner makes
        subprocess.run(["sips", "-s", "format", "pdf", str(tmp_path / "page.png"), "--out", str(tmp_path / "scan.pdf")], capture_output=True, check=True)
        seen, ocr = [], []
        text = pk.read_file(tmp_path / "scan.pdf", "scan.pdf", lambda *a: seen.append(a), ocr)
        assert "capped at seven days" in text.lower() and ocr == [True]
        assert ("Reading scanned pages", 1, 1) in seen                       # page-by-page progress
    assert "Extensions" in pk.read_file(tmp_path / "t.pdf", "t.pdf")         # a PDF with text is read as text, no OCR


@needs_db
def test_add_a_link_refresh_it_and_tag_it(env, monkeypatch, tmp_path) -> None:
    from fastapi.testclient import TestClient

    from app import personal as pk, pk_sources as ps
    from app.db import get_db
    from app.main import app
    from app.models import PkChunk, PkSource, User
    from app.users import current_user

    s = env[0]
    pat = User(name="Pat", password_hash="x", personal_kb=True)
    s.add(pat)
    s.commit()

    class Same:                                                               # the worker's session is the test session
        def __getattr__(self, name):
            return (lambda: None) if name == "close" else getattr(s, name)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(pk, "SessionLocal", Same)
    monkeypatch.setattr(pk, "start", pk.process)
    monkeypatch.setattr(pk, "DATA_DIR", tmp_path)
    page = {"html": b"<html><head><title>Advising FAQ</title></head><body><main><p>Advising opens at 8 am.</p></main></body></html>"}
    fetched = []

    def fake_fetch(url):
        fetched.append(url)
        if page["html"] is None:
            raise ps.FetchError("The site took too long to answer. Try again later.")
        return page["html"], "text/html", url
    monkeypatch.setattr(ps, "fetch", fake_fetch)
    app.dependency_overrides[get_db] = lambda: s
    app.dependency_overrides[current_user] = lambda: pat
    c = TestClient(app)
    try:
        pid = c.post("/api/personal/projects", json={"name": "Advising"}).json()["id"]
        P = f"/api/personal/projects/{pid}"
        r = c.post(f"{P}/sources/link", json={"url": "advising.ttu.edu/faq"})
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        src = s.get(PkSource, sid)
        assert src.kind == "web" and src.url == "https://advising.ttu.edu/faq" and src.title == "Advising FAQ" and src.status == "ready"
        assert "8 am" in src.text and src.chunks == 1 and src.checked_at and src.progress == {}
        assert c.post(f"{P}/sources/link", json={"url": "https://advising.ttu.edu/faq"}).status_code == 400   # already there
        assert c.post(f"{P}/sources/link", json={"url": "ftp://x"}).status_code == 400

        # read again: same page keeps its passages; a changed page is indexed again
        first = s.scalar(pk.select(PkChunk.id).where(PkChunk.source_id == sid))
        c.post(f"{P}/sources/{sid}/refresh")
        assert s.scalar(pk.select(PkChunk.id).where(PkChunk.source_id == sid)) == first
        page["html"] = b"<html><body><main><p>Advising opens at 9 am now.</p></main></body></html>"
        c.post(f"{P}/sources/{sid}/refresh")
        s.refresh(src)
        assert "9 am" in src.text and s.scalar(pk.select(PkChunk.id).where(PkChunk.source_id == sid)) != first
        # the site is down: the page keeps working and says why it's out of date
        page["html"] = None
        c.post(f"{P}/sources/{sid}/refresh")
        s.refresh(src)
        assert src.status == "ready" and "too long" in src.error and src.chunks == 1
        # a Google Doc is fetched through its text export
        c.post(f"{P}/sources/link", json={"url": "https://docs.google.com/document/d/abcdefghijklmnopqrstuvwxyz12/edit"})
        assert fetched[-1].endswith("/export?format=txt")

        # tags: cleaned, unique, kept
        r = c.put(f"{P}/sources/{sid}", json={"tags": [" FAQ ", "advising", "FAQ", ""]})
        assert r.json()["tags"] == ["FAQ", "advising"] and r.json()["url"] == "https://advising.ttu.edu/faq"
        assert c.post(f"{P}/sources/{s.scalar(pk.select(PkSource.id).where(PkSource.kind == 'web', PkSource.id != sid))}/refresh").status_code == 200
        # due again: only the Google Doc, which was added while the site was down and has never been read
        assert pk.refresh_due() == 1
    finally:
        app.dependency_overrides.clear()
