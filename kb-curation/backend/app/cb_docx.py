"""Read the chatbot's Word knowledge base into entries.

The document is a run of blocks, each opened by a line like
    If asked questions about <title>, answer with
Everything up to the next such line is that entry's text, kept in the app's line format: '## ' headings (bold one-line
paragraphs), '- ' bullets, '1. ' steps, 'a | b' table rows and [text](url) links."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import zipfile
from collections import OrderedDict
from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

OPENER = re.compile(r"^\s*If asked (?:questions )?about\s+(.+?)(?:,\s*answer with\b\s*:?\s*(.*))?$", re.I | re.S)
HEADING_MAX = 140


class DocError(Exception):
    pass


def _blocks(doc):
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


SKIP = {qn("w:pPr"), qn("w:del"), qn("w:moveFrom")}        # formatting, and text a tracked change removed


def _text(p: Paragraph) -> str:
    """Paragraph text with hyperlinks written as [text](url). Text inside any wrapper (tracked insertions, smart
    tags, content controls, fields) is kept: nothing the reader of the document sees may be dropped."""
    out: list[str] = []

    def walk(node) -> None:
        for el in node.iterchildren():
            if el.tag in SKIP:
                continue
            if el.tag == qn("w:r"):
                for x in el.iterchildren():
                    if x.tag == qn("w:t"):
                        out.append(x.text or "")
                    elif x.tag == qn("w:noBreakHyphen"):   # the hyphen in "K‑12" when typed as a non-breaking one
                        out.append("-")
                    elif x.tag == qn("w:tab"):
                        out.append("\t")
                    elif x.tag in (qn("w:br"), qn("w:cr")):
                        out.append("\n")
            elif el.tag == qn("w:hyperlink"):
                label = "".join(t.text or "" for t in el.iter(qn("w:t")))
                rid = el.get(qn("r:id"))
                url = p.part.rels[rid].target_ref if rid and rid in p.part.rels else ""
                core = label.strip()
                if url.startswith(("http://", "https://")) and core and core != url and "\n" not in core and ")" not in url and " " not in url:
                    lead, tail = label[:len(label) - len(label.lstrip())], label[len(label.rstrip()):]
                    out.append(f"{lead}[{core}]({url}){tail}")
                else:
                    out.append(label or url)
            else:
                walk(el)

    walk(p._p)
    return "".join(out).strip()


def _bold(p: Paragraph) -> bool:
    runs = [r for r in p.runs if r.text.strip()]
    return bool(runs) and all(r.bold or (r.bold is None and p.style is not None and p.style.font.bold) for r in runs)


def _list_kind(p: Paragraph, doc) -> str | None:
    """'bullet' or 'number' for a list paragraph, else None."""
    style = p.style.name if p.style is not None else ""
    ppr = p._p.pPr
    numpr = ppr.numPr if ppr is not None else None
    if numpr is None or numpr.numId is None or numpr.numId.val in (None, 0):
        return "number" if "List Number" in style else "bullet" if "List" in style else None   # the list comes from the style
    try:
        root = doc.part.numbering_part.element
        num = next(n for n in root.iter(qn("w:num")) if n.get(qn("w:numId")) == str(numpr.numId.val))
        abstract_id = num.find(qn("w:abstractNumId")).get(qn("w:val"))
        abstract = next(a for a in root.iter(qn("w:abstractNum")) if a.get(qn("w:abstractNumId")) == abstract_id)
        level = str(numpr.ilvl.val if numpr.ilvl is not None else 0)
        lvl = next(l for l in abstract.iter(qn("w:lvl")) if l.get(qn("w:ilvl")) == level)
        return "bullet" if lvl.find(qn("w:numFmt")).get(qn("w:val")) == "bullet" else "number"
    except (StopIteration, AttributeError, KeyError, NotImplementedError):
        return "number"


BREAK = " // "                                            # a new line inside a table cell (a table row is one line of text)


NBSP = "\u00a0"
NOT_A_ROW = "\u200b"                                      # (zero-width) starts a line of ordinary text that contains " | "


def _plain(line: str) -> str:
    """A line of ordinary text that happens to start like a list item or heading ("1. …" typed by hand, "- …") gets a
    non-breaking space after the marker, so it stays ordinary text and is not taken for a real list item."""
    m = re.match(r"^(\d+\.|-|#{2,3}) (.*)$", line, re.S)
    return f"{m.group(1)}{NBSP}{m.group(2)}" if m else line


def _table_lines(t: Table) -> list[str]:
    rows = []
    for row in t.rows:
        cells = []
        for c in row.cells:                               # a merged cell repeats once per column it covers, so rows stay the same width
            parts = [re.sub(r"[ \t]+", " ", x).strip() for p in c.paragraphs for x in _text(p).split("\n")]
            cells.append(BREAK.join(x for x in parts if x).replace(" | ", " / "))
        rows.append(cells)                                # empty rows too: the chatbot's reader counts them when it looks for the header row
    while rows and not any(rows[-1]):
        rows.pop()
    if not any(any(r) for r in rows):
        return []
    width = max(2, max(len(r) for r in rows))             # a one-column table gets an empty second column, so it is still written as a table
    return [" | ".join((r[c] if c < len(r) and r[c] else "—") for c in range(width)) for r in rows]


def clean_title(raw: str) -> str:
    t = re.sub(r"\s+", " ", raw.split("\n")[0]).strip().rstrip(".:,")
    return re.sub(r"^the\s+", "", t, flags=re.I)


def parse(data: bytes) -> list[dict]:
    """[{title, content, position, opener}] for every entry in the document, in document order. opener is the entry's
    first line exactly as written, so a document rebuilt from the entries reads the same."""
    try:
        doc = Document(BytesIO(data))
    except Exception as e:  # noqa: BLE001 - any failure here means "not a readable .docx"
        raise DocError("That file could not be read as a Word document (.docx).") from e
    entries: list[dict] = []
    lines: list[str] | None = None
    step = 0
    for b in _blocks(doc):
        if isinstance(b, Table):
            step = 0
            if lines is not None:
                rows = _table_lines(b)
                if rows and lines and " | " in lines[-1] and not lines[-1].startswith(NOT_A_ROW):
                    lines.append("")                          # an empty line keeps two tables in a row apart
                lines.extend(rows)
            continue
        text = _text(b)
        if not text:
            continue
        m = OPENER.match(text)
        if m and (_bold(b) or m.group(2) is not None):
            lines = []
            entries.append({"title": clean_title(m.group(1)), "lines": lines, "opener": re.sub(r"\s+", " ", text.split("\n")[0]).strip()})
            if (m.group(2) or "").strip():
                lines.extend(x.strip() for x in m.group(2).split("\n") if x.strip())
            step = 0
            continue
        if lines is None:
            continue                                      # text before the first entry (a cover note, say)
        kind = _list_kind(b, doc)
        first, *more = [x.strip() for x in text.split("\n") if x.strip()]   # a line break inside a paragraph: the rest follows, indented
        if kind == "number":
            step += 1
            lines.append(f"{step}. {first}")
            lines.extend("  " + x for x in more)             # indented: still part of this list item
        elif kind == "bullet":
            step = 0
            lines.append(f"- {first}")
            lines.extend("  " + x for x in more)
        else:
            step = 0
            lines.append(f"## {first}" if _bold(b) and not more and len(first) <= HEADING_MAX else _plain(first))
            lines.extend("  " + x for x in more)             # indented: the same paragraph, after a line break
        n = 1 + len(more)                                     # text with " | " in it is not a table row
        lines[-n:] = [(NOT_A_ROW + x if " | " in x else x) for x in lines[-n:]]
    out = [{"title": e["title"] or "Untitled", "content": "\n".join(e["lines"]).strip(), "position": i, "opener": e["opener"]}
           for i, e in enumerate(entries) if e["lines"] or e["title"]]
    if not out:
        raise DocError('No entries found. Each entry must start with a line like "If asked questions about <topic>, answer with".')
    return out


# ── the other way: a Word document the chatbot can read, built from entries ───────────────────────────────────────

LINK = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\((https?://[^)\s]+)\)")   # the label may hold one pair of brackets, as in [[1]](url)
STEP = re.compile(r"^(\d+)\. (.*)$")


def _add_text(par, text: str, bold: bool = False) -> None:
    """Write a line into a paragraph, turning [label](url) back into real hyperlinks (the chatbot reads the link
    target from the hyperlink, not from the text)."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement

    pos = 0
    for m in LINK.finditer(text):
        if m.start() > pos:
            par.add_run(text[pos:m.start()]).bold = bold or None
        rid = par.part.relate_to(m.group(2), RT.HYPERLINK, is_external=True)
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), rid)
        run = OxmlElement("w:r")
        t = OxmlElement("w:t")
        t.text = m.group(1)
        t.set(qn("xml:space"), "preserve")
        run.append(t)
        link.append(run)
        par._p.append(link)
        pos = m.end()
    if pos < len(text):
        par.add_run(text[pos:]).bold = bold or None


def opener_of(it: dict) -> str:
    """The line an entry's block opens with in the document."""
    return (it.get("opener") or f"If asked questions about {it['title']}, answer with").strip()


# Building a whole KB as Word takes 7-17 s of CPU (TTU Online, Dec 2026), and the release-check status, the publish page
# and the chatbot feeds all ask for the same few documents every few seconds. Each document is built once per distinct
# content and shared; callers asking for one that is being built wait for it instead of building it again.
_BUILT: OrderedDict[str, bytes] = OrderedDict()
_BUILT_MAX = 8
_BUILDING: dict[str, threading.Lock] = {}
_BUILT_LOCK = threading.Lock()


def _build_key(items: list[dict], bullets_as_steps: bool) -> str:
    raw = json.dumps([items, bullets_as_steps], sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def build(items: list[dict], bullets_as_steps: bool = False) -> bytes:
    """The Word document for these items (see _build), reused while the items are unchanged."""
    key = _build_key(items, bullets_as_steps)
    with _BUILT_LOCK:
        if key in _BUILT:
            _BUILT.move_to_end(key)
            return _BUILT[key]
        lock = _BUILDING.setdefault(key, threading.Lock())
    with lock:
        with _BUILT_LOCK:
            if key in _BUILT:                                 # another caller built it while this one waited
                return _BUILT[key]
        try:
            data = _build(items, bullets_as_steps)
            with _BUILT_LOCK:
                _BUILT[key] = data
                while len(_BUILT) > _BUILT_MAX:
                    _BUILT.popitem(last=False)
        finally:
            with _BUILT_LOCK:
                _BUILDING.pop(key, None)
    return data


def _build(items: list[dict], bullets_as_steps: bool = False) -> bytes:
    """A Word document shaped like the chatbot's own: each entry opens with its "If asked questions about …" line, then
    its text as bold headings, list paragraphs, tables and hyperlinks. items: [{title, content, opener?}].
    bullets_as_steps reproduces how the chatbot has read the original document (its bullets carry Word numbering, which
    the chatbot's reader labels "Step N:"); off, bullets stay bullets."""
    doc = Document()
    for it in items:
        opener = opener_of(it)
        _add_text(doc.add_paragraph(), opener, bold=True)
        lines = (it.get("content") or "").split("\n")
        i = 0
        last = None                                           # the list paragraph a following indented line belongs to
        while i < len(lines):
            raw, ln = lines[i], lines[i].strip()
            if not ln:
                i += 1
                continue
            text_line = ln.startswith(NOT_A_ROW) or raw.startswith("  " + NOT_A_ROW)
            ln = ln.replace(NOT_A_ROW, "")
            if raw.startswith("  ") and last is not None and (text_line or " | " not in ln):
                last.add_run().add_break()
                _add_text(last, ln)
                i += 1
                continue
            if " | " in ln and not text_line:                 # a run of table rows
                rows = []
                while i < len(lines) and " | " in lines[i] and NOT_A_ROW not in lines[i]:
                    rows.append([c.strip() for c in lines[i].split(" | ")])
                    i += 1
                if not rows:                                  # looked like a row but is not one (e.g. a zero-width space in it): plain text
                    _add_text(doc.add_paragraph(), ln)
                    i += 1
                    continue
                width = max(len(r) for r in rows)
                table = doc.add_table(rows=len(rows), cols=width)
                for r, row in enumerate(rows):
                    for c in range(width):
                        cell = table.cell(r, c)
                        parts = (row[c] if c < len(row) and row[c] != "—" else "").split(BREAK)
                        _add_text(cell.paragraphs[0], parts[0])
                        for extra in parts[1:]:
                            _add_text(cell.add_paragraph(), extra)
                last = None
                continue
            i += 1
            step = STEP.match(ln)
            last = None
            if ln.startswith(("## ", "### ")):
                _add_text(doc.add_paragraph(), ln.split(" ", 1)[1], bold=True)
            elif ln.startswith("- "):
                last = doc.add_paragraph(style="List Number" if bullets_as_steps else "List Bullet")
                _add_text(last, ln[2:])
            elif step:
                last = doc.add_paragraph(style="List Number")
                _add_text(last, step.group(2))
            else:
                last = doc.add_paragraph()
                _add_text(last, ln)
    buf = BytesIO()
    doc.save(buf)
    return _stable(buf.getvalue())


def _stable(data: bytes) -> bytes:
    """The same Word file with its inner timestamps fixed, so the same content always gives the same bytes. The live
    chatbot decides whether its knowledge base changed by hashing this file; with real timestamps it reloaded every check."""
    out = BytesIO()
    with zipfile.ZipFile(BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = info.external_attr
            dst.writestr(fixed, src.read(info.filename))
    return out.getvalue()
