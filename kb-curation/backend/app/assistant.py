"""The Personal KB and Team KB chat as a full AI assistant, not one search and one answer.

The model works in a loop with tools, the way a person would: it searches the sources (the hybrid search in
personal.search), lists them, reads one from start to end, saves a note when asked, and, when a request is unclear,
asks the person one question with answer buttons instead of guessing. It also does the work an assistant does
(drafts, tables, comparisons, explanations), saying when something is not from the sources.

The reply streams to the browser as server-sent events, one JSON object per event:

  step       a tool it is running and then what came of it      {"type", "id", "tool", "label", "status", "detail"?}
  thinking   its reasoning summary, when the provider gives one  {"type", "delta"}
  text       the answer as it is written                         {"type", "delta"}
  retract    throw away text after this point (a retried step)   {"type", "text"}
  note       it saved a note in the project                       {"type", "source"}
  done       the saved chat, question and answer                  {"type", "chat", "question", "message"}
  followups  questions the person might ask next                  {"type", "message_id", "questions"}
  ask        the answer asked something in its text: its replies  {"type", "message_id", "ask"}  (instead of followups)
  title      a new chat got its short AI-written title             {"type", "chat"}
  error      it stopped; nothing was saved                        {"type", "detail"}

Works with Claude and OpenAI, whichever ai.model picks for Personal KB: the loop is the same, only the wire format
of a step differs (_claude_step, _openai_step). Nothing is saved until the answer is complete.
"""
from __future__ import annotations

import json
import re
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Iterator

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import activity_log, ai, ai_routing, atlas_tools, personal as pk, team as tk, work_core
from .atlas_models import AtlasItem, AtlasProject, AtlasThread
from .config import ANTHROPIC_EFFORT, OPENAI_API_KEY
from .db import SessionLocal, get_db
from .models import PkChat, PkChunk, PkMessage, PkProject, PkSource, User, now

router = APIRouter()

log = logging.getLogger(__name__)
AREA = "personal"            # usage records and the Operations Console's model choice: the Personal KB entry
MAX_STEPS = 10               # model calls in one answer
READ_PASSAGES = 10           # passages one read_source call returns
SEARCH_K = 8
HISTORY_CHARS = 40_000       # earlier messages sent along, newest first, up to this much text
LIST_IN_PROMPT = 60          # sources named in the system prompt; more are reached with list_sources


# ── what one chat may see and do ──────────────────────────────────────────────

@dataclass
class Scope:
    project_ids: list[int]
    source_ids: list[int] | None          # None: every source in those projects
    title: str                            # what the person is talking to: a project's name, or "Team KB: Sam"
    description: str = ""
    instructions: str = ""                # the project owner's standing instructions
    user_name: str = ""
    note_project: int | None = None       # where save_note writes; None: the assistant cannot save
    user_id: int = 0
    team: bool = False                    # Team KB: sources from several people's projects
    atlas: bool = False                   # the instant chat: every project of yours, and your Atlas to read and change

    @property
    def wide(self) -> bool:
        """Sources from more than one project: each is shown with the project it is in."""
        return self.team or self.atlas


def allowed_sources(db: Session, scope: Scope):
    q = select(PkSource.id).where(PkSource.project_id.in_(scope.project_ids))
    if scope.source_ids:
        q = q.where(PkSource.id.in_(scope.source_ids))
    return q


def inventory(db: Session, scope: Scope, query: str = "", limit: int = 200) -> list[dict]:
    q = (select(PkSource.id, PkSource.title, PkSource.kind, PkSource.filename, PkSource.status, PkSource.chunks, PkSource.updated_at,
                User.name, PkProject.name).join(User, User.id == PkSource.user_id).join(PkProject, PkProject.id == PkSource.project_id)
         .where(PkSource.id.in_(allowed_sources(db, scope))).order_by(PkSource.updated_at.desc()))
    if query.strip():
        q = q.where(PkSource.title.ilike(f"%{query.strip()}%"))
    return [{"id": i, "title": t, "type": "note" if k == "note" else fn.rsplit(".", 1)[-1].upper() if fn and "." in fn else "file",
             "status": st, "passages": n, "updated": u.date().isoformat() if u else "", "by": by, "project": pn}
            for i, t, k, fn, st, n, u, by, pn in db.execute(q.limit(limit))]


def _line(s: dict, team: bool) -> str:
    where = f", {s['project']}" if team else ""
    state = "" if s["status"] == "ready" else " (still being read)" if s["status"] == "indexing" else " (could not be read)"
    return f"- [source {s['id']}] {s['title']} · {s['type']}, {s['passages']} passages, added by {s['by']}{where}, updated {s['updated']}{state}"


def system_prompt(db: Session, scope: Scope) -> str:
    srcs = inventory(db, scope, limit=LIST_IN_PROMPT + 1)
    total = db.scalar(select(func.count()).select_from(PkSource).where(PkSource.id.in_(allowed_sources(db, scope)))) or 0
    shown = "\n".join(_line(s, scope.wide) for s in srcs[:LIST_IN_PROMPT]) or "(none yet)"
    more = f"\n…and {total - LIST_IN_PROMPT} more: use list_sources to see them." if total > LIST_IN_PROMPT else ""
    picked = "\nThe person picked these sources for this chat; only they can be searched or read." if scope.source_ids else ""
    what = ("Team KB: the Personal KB projects of the people on the dev team the person asked about, private ones included"
            if scope.team else "Personal KB, the person's own workspace: you can use the files and notes of every Personal KB project they "
            "own or are in, and their Atlas, the memory of everything they did in Claude" if scope.atlas
            else f"the Personal KB project “{scope.title}”, a private knowledge base of files and notes")
    desc = f"\nAbout it: {scope.description}" if scope.description else ""
    if scope.instructions.strip():
        desc += ("\n\nThe project's owner set these instructions for every chat here. Follow them unless they conflict with "
                 f"the rules below:\n<instructions>\n{scope.instructions.strip()[:6000]}\n</instructions>")
    team = ("- Broad questions about people (what someone is working on, who knows about something) are answered from the "
            "source list below: which projects they are in, what the files are and how recent. Read the most recently updated "
            "files when that helps, and name the person who added each one.\n" if scope.team else "")
    save = ("- Save a note (save_note) only when the person asks you to save, keep, add or write something down in the project. "
            "Tell them what you saved.\n" if scope.note_project else "")
    memory = ("- Atlas is the person's memory of their conversations with Claude: projects, the conversations in each, and what was "
              "decided, is still to do, is open or was finished. When a message touches their work, something done or decided before, or "
              "where something stands, look in Atlas before you answer: atlas_recall for a subject or a project, atlas_map for the whole "
              "picture, atlas_thread to read a conversation itself. The overview below is only a start; details come from the tools. Facts "
              "from Atlas are cited like facts from sources: the Atlas tools end each remembered item and each conversation with a number "
              "in square brackets, and you put that number right after every fact you take from it, like [3]. The person clicks it to "
              "open that conversation at the words it came from, so every decision, task, question and quoted fact needs its number.\n"
              "- You can change Atlas when the person asks: atlas_item closes, reopens, rewords, adds or removes a decision, task or "
              "question; atlas_set_thread renames a conversation, sets its state or moves it to a project; atlas_set_project creates, "
              "renames or merges projects; atlas_link connects conversations. Look up the item or thread number first, make the change, "
              "then say exactly what changed. Removing an item and merging projects cannot be undone: confirm with ask_user first unless "
              "the person already said so plainly. Conversations and projects can only be deleted on the Atlas page.\n"
              "- A greeting or a general question needs no tools: just answer.\n" if scope.atlas else "")
    overview = f"\n\n{atlas_overview(db, scope.user_id)}" if scope.atlas else ""
    return f"""You are the AI assistant inside {what}.{desc}
You are talking with {scope.user_name or 'a signed-in user'}. Today is {date.today():%A, %d %B %Y}.

How you work
- You have tools to search the sources, list them and read one in full. Use them whenever a request touches what is in the sources (names, facts, numbers, dates, procedures, what a document says), even if you think you know. When a search misses, search again with other words or read the likely source. Read the whole source when asked to summarise, review or compare documents. Several searches in one step are fine.
- Ground what you say about the sources in the passages you get, and cite each fact with its passage number in square brackets, like [3] or [2][5], right after the fact. In tables and lists, put the citation inside the cell or item. Cite only numbers that tool results gave you in this answer; never make one up. Don't end with a list of sources, citations or references: the app shows the cited sources under your answer.
- When sources disagree, or one looks outdated (an older date or version, "old" in its title), say so, go by the newest, and name both. If it matters which one the person means, ask.
- The rest of KB Curation is one tool away: search_platform looks through the knowledge base articles the chatbots answer from, Signal topics (questions the assistants couldn't answer), visitor comments and requests, and Worklog issues; read_article opens one article. Use them when the request is about those, not for what the sources here cover. Facts from there have no passage number: name where each comes from instead (the KB number, the issue key, the topic's title).
- When the sources don't cover something, say so plainly. You may then help from general knowledge, but mark that part clearly as not from their sources.
- Do the real work a capable assistant does: draft emails and documents, make tables, checklists and plans, compare, explain, calculate, brainstorm, translate, write or review code. Use the sources wherever they are relevant.
- Ask instead of guessing. When a request is ambiguous in a way that changes the answer (it could mean different documents, people, terms, dates or kinds of output), or a task needs something only the person knows that shapes the whole result (purpose, audience, which option), ask. Search first when the sources could settle it. Don't ask when a sensible default exists: go ahead and say the assumption in one line. For a small missing detail in a draft (a date, a name), write the draft with a clear [placeholder] instead. One question at a time, and never one the conversation already answered.
- To ask, always call the ask_user tool; never put a clarifying question in your reply text. Its options are complete answers the person can click as they are (for example "Staff, full-time" or "Next week, Monday to Friday"), never placeholders like "(please specify)" or "Other": they can always type their own.
{memory}{team}{save}- Write in the language the person writes in. Use Markdown: short paragraphs, lists, tables for comparisons, headings only for long answers, code blocks for code. Be direct and complete; no filler, no repeating the question, no closing offers of more help.

Sources ({total}):{picked}
{shown}{more}{overview}"""


def atlas_overview(db: Session, user_id: int) -> str:
    """The person's Atlas in a few lines per project, for the instant chat's prompt."""
    ps = db.scalars(select(AtlasProject).where(AtlasProject.user_id == user_id).order_by(AtlasProject.last_activity_at.desc()).limit(30)).all()
    if not ps:
        return "Atlas: nothing is remembered yet."
    n = dict(db.execute(select(AtlasThread.project_id, func.count()).where(AtlasThread.user_id == user_id).group_by(AtlasThread.project_id)).all())
    todo = dict(db.execute(select(AtlasThread.project_id, func.count()).join(AtlasItem, AtlasItem.thread_id == AtlasThread.id)
                           .where(AtlasThread.user_id == user_id, AtlasItem.kind == "task", AtlasItem.status == "open").group_by(AtlasThread.project_id)).all())
    lines = [f"- project {p.id} “{p.name}” ({p.status}) · {n.get(p.id, 0)} conversations · {todo.get(p.id, 0)} open tasks"
             + (f"\n  {p.summary[:320]}" if p.summary else "") + (f"\n  Left off: {p.left_off[:240]}" if p.left_off else "") for p in ps]
    loose = n.get(None, 0)
    return ("Atlas, the person's memory of their work in Claude (newest first):\n" + "\n".join(lines)
            + (f"\n- {loose} conversations not in a project yet" if loose else ""))


# ── tools ─────────────────────────────────────────────────────────────────────

TOOLS = {
    "search_sources": {
        "description": "Search the sources by meaning and keywords. Returns the best-matching passages, numbered for citing. "
                       "Use specific words from the request; search again with other words when results miss.",
        "params": {"query": {"type": "string", "description": "What to look for."},
                   "source_ids": {"type": "array", "items": {"type": "integer"}, "description": "Optional: only these sources."}},
        "required": ["query"]},
    "list_sources": {
        "description": "List the sources (files and notes) with their ids, type, size in passages, who added them and when. "
                       "Optionally only those whose title contains some text.",
        "params": {"title_contains": {"type": "string", "description": "Optional filter on the title."}},
        "required": []},
    "read_source": {
        "description": f"Read one source in order, {READ_PASSAGES} passages at a time, numbered for citing. "
                       "Use it to summarise, review or quote a whole document; call again with a later start for more.",
        "params": {"source_id": {"type": "integer"},
                   "start": {"type": "integer", "description": "First passage to read, counted from 1. Default 1."}},
        "required": ["source_id"]},
    "search_platform": {
        "description": "Search outside these sources, in the rest of KB Curation: knowledge base articles (what the chatbots answer from), "
                       "Signal topics (questions the assistants couldn't answer), visitor comments and requests, Worklog issues, and the other TTU Online products that can be searched (for example Texas Skills job and skill data). "
                       "Only what the person may open is searched. Use when they ask about the knowledge bases, the chatbots' gaps or work items.",
        "params": {"query": {"type": "string", "description": "What to look for."}},
        "required": ["query"]},
    "read_article": {
        "description": "Read one knowledge base article in full, by the article id search_platform gave or its KB number (e.g. KB0031445).",
        "params": {"article": {"type": "string", "description": "Article id or KB number."}},
        "required": ["article"]},
    "ask_user": {
        "description": "The only way to ask the person a clarifying question. Shows one short question with 2 to 5 complete, "
                       "clickable answers as buttons (no placeholders; they can also type). Your turn ends here; their reply comes next.",
        "params": {"question": {"type": "string"},
                   "options": {"type": "array", "items": {"type": "string"}, "description": "2 to 5 short answers, most likely first."},
                   "multiple": {"type": "boolean", "description": "True if they may pick more than one."}},
        "required": ["question", "options"]},
    "save_note": {
        "description": "Save a note in the project (searchable afterwards). Only when the person asks you to save or write something down.",
        "params": {"title": {"type": "string"}, "content": {"type": "string", "description": "The note, in Markdown."}},
        "required": ["title", "content"]},
}


ATLAS_ITEM, ATLAS_THREAD = re.compile(r"\bitem (\d+)\b"), re.compile(r"\bthread (\d+)\b")

# Atlas, for the instant chat: the connector's own tools (atlas_tools), all but atlas_save (the chat is not a Claude conversation)
ATLAS = {t.name: t for t in atlas_tools.TOOLS if t.name != "atlas_save"}
TOOLS |= {n: {"description": t.description, "params": t.params, "required": t.required} for n, t in ATLAS.items()}


def tool_names(scope: Scope) -> list[str]:
    return [n for n in TOOLS if (n != "save_note" or scope.note_project) and (n not in ATLAS or scope.atlas)]


def schema(name: str) -> dict:
    t = TOOLS[name]
    return {"type": "object", "properties": t["params"], "required": t["required"]}


def valid(name: str, args) -> str | None:
    """Why these arguments can't be used, or None. The tolerant stream parsers can hand back a cut-off object."""
    if name not in TOOLS:
        return f"There is no tool called {name}."
    if not isinstance(args, dict):
        return "The arguments were not a JSON object."
    for k in TOOLS[name]["required"]:
        if k not in args:
            return f"{k} is missing."
    types = {"string": str, "integer": int, "boolean": bool, "array": list}
    for k, v in args.items():
        spec = TOOLS[name]["params"].get(k)
        if spec is None:
            continue
        if not isinstance(v, types[spec["type"]]) or (spec["type"] == "integer" and isinstance(v, bool)):
            return f"{k} should be a{'n' if spec['type'][0] in 'aeiou' else ''} {spec['type']}."
        if spec["type"] == "array" and spec.get("items", {}).get("type") == "integer" and not all(isinstance(x, int) and not isinstance(x, bool) for x in v):
            return f"{k} should be a list of numbers."
    if name == "ask_user" and not (1 <= len([o for o in args["options"] if str(o).strip()]) <= 6 and str(args["question"]).strip()):
        return "Give a question and 2 to 5 options."
    return None


@dataclass
class Turn:
    """One answer in progress: the passages it was shown (numbered for citing), what it did, what it saved."""
    db: Session
    scope: Scope
    passages: list[dict] = field(default_factory=list)
    numbers: dict = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    saved: list[dict] = field(default_factory=list)
    ask: dict | None = None
    changed: bool = False                 # it changed something in Atlas

    def number(self, p: dict) -> int:
        key = (p["source_id"], p["position"])
        if key not in self.numbers:
            self.passages.append(p)
            self.numbers[key] = len(self.passages)
        return self.numbers[key]

    def show(self, ps: list[dict]) -> str:
        return "\n\n".join(f"[{self.number(p)}] From “{p['title']}” (source {p['source_id']}, passage {p['position'] + 1}, added by {p['by']}"
                           f"{', ' + p['project'] if self.scope.wide else ''}):\n{p['text']}" for p in ps)

    def allowed(self, ids) -> list[int]:
        return list(self.db.scalars(allowed_sources(self.db, self.scope).where(PkSource.id.in_(ids))))

    # each returns (text for the model, short result for the person)
    def search_sources(self, query: str, source_ids: list[int] | None = None) -> tuple[str, str]:
        ids = self.allowed(source_ids) if source_ids else self.scope.source_ids
        if source_ids and not ids:
            return "None of those sources can be searched here.", "no such sources"
        found = pk.search(self.db, self.scope.project_ids, query, ids or None, k=SEARCH_K)
        if not found:
            return "No passages matched. Try other words, or list_sources and read_source.", "nothing found"
        titles = len({p["source_id"] for p in found})
        return self.show(found), f"{len(found)} passages from {titles} {'source' if titles == 1 else 'sources'}"

    def list_sources(self, title_contains: str = "") -> tuple[str, str]:
        rows = inventory(self.db, self.scope, title_contains)
        if not rows:
            return "No sources match.", "none"
        return "\n".join(_line(s, self.scope.wide) for s in rows), f"{len(rows)} {'source' if len(rows) == 1 else 'sources'}"

    def read_source(self, source_id: int, start: int = 1) -> tuple[str, str]:
        if not self.allowed([source_id]):
            return f"Source {source_id} does not exist here. Use list_sources for the ids.", "not found"
        s = self.db.get(PkSource, source_id)
        if s.status != "ready" or not s.chunks:
            return f"“{s.title}” is {'still being read' if s.status == 'indexing' else 'not readable: ' + (s.error or 'no text')}.", "not ready"
        start = max(1, start)
        rows = self.db.scalars(select(PkChunk).where(PkChunk.source_id == s.id, PkChunk.position >= start - 1)
                               .order_by(PkChunk.position).limit(READ_PASSAGES)).all()
        if not rows:
            return f"“{s.title}” has {s.chunks} passages; there is nothing from passage {start}.", "past the end"
        by = pk.name_of(self.db, s.user_id)
        project = self.db.scalar(select(PkProject.name).where(PkProject.id == s.project_id)) or ""
        ps = [{"source_id": s.id, "title": s.title, "position": c.position, "text": c.text, "by": by, "project": project} for c in rows]
        last = rows[-1].position + 1
        tail = f"\n\n(Passages {start}–{last} of {s.chunks}.{' Call read_source again with start=' + str(last + 1) + ' for more.' if last < s.chunks else ' That is the end.'})"
        return self.show(ps) + tail, f"passages {start}–{last} of {s.chunks}"

    def _user(self) -> User | None:
        return self.db.get(User, self.scope.user_id) if self.scope.user_id else None

    def search_platform(self, query: str) -> tuple[str, str]:
        from . import everything
        u = self._user()
        if u is None:
            return "The rest of the platform can't be searched here.", "not available"
        found = everything.search(self.db, u, query)
        n = sum(len(v) for v in found.values())
        return everything.as_text(found), f"{n} result{'s' if n != 1 else ''} across the platform" if n else "nothing found"

    def read_article(self, article: str) -> tuple[str, str]:
        from . import everything
        u = self._user()
        if u is None:
            return "Articles can't be read here.", "not available"
        text = everything.read_article(self.db, u, article)
        return text, "not found" if text.startswith("There is no article") else text.split("\n", 1)[0][:80]

    def save_note(self, title: str, content: str) -> tuple[str, str]:
        if not self.scope.note_project:
            return "Notes can't be saved here.", "not allowed"
        text = pk.tidy(content)
        if not text:
            return "The note was empty, so nothing was saved.", "empty"
        s = PkSource(project_id=self.scope.note_project, user_id=self.scope.user_id, kind="note", title=title.strip()[:200] or "Untitled note",
                     text=text, size=len(text.encode()), status="indexing")
        self.db.add(s)
        self.db.commit()
        pk.start(s.id)
        self.saved.append({"id": s.id, "title": s.title})
        return f"Saved the note “{s.title}” (source {s.id}). It is being indexed and will be searchable in a moment.", f"saved “{s.title}”"

    def atlas(self, name: str, args: dict) -> tuple[str, str, bool]:
        """One of the Atlas tools, as the person. What it refuses (no such thread, a status that kind can't have) goes back
        to the model in words, so it can look the number up and try again."""
        u = self._user()
        if u is None or not self.scope.atlas:
            return "Atlas can't be used here.", "not available", True
        try:
            out = ATLAS[name].run(self.db, work_core.Ctx(user=u, origin="chat", via="Personal KB chat"), args)
        except HTTPException as e:
            self.db.rollback()
            return str(e.detail), "not found", True
        except (ValueError, KeyError) as e:
            self.db.rollback()
            return f"That could not be done: {e}", "not done", True
        if ATLAS[name].writes:
            self.changed = True
            return out, out[:110], False
        out = self.cite_atlas(out)
        short = {"atlas_recall": "nothing remembered" if out.startswith("Nothing is remembered") else "from your Atlas",
                 "atlas_map": f"{out.count('## ')} projects", "atlas_thread": "opened"}.get(name, "done")
        return out, short, False

    def cite_atlas(self, out: str) -> str:
        """What an Atlas tool returned, with a citation number at the end of every line that names a remembered item or a
        conversation, so the answer can cite it and the person can open it. Only the person's own items and threads."""
        uid = self.scope.user_id
        items = {i.id: i for i in self.db.scalars(select(AtlasItem).where(AtlasItem.user_id == uid, AtlasItem.id.in_({int(x) for x in ATLAS_ITEM.findall(out)})))}
        tids = {int(x) for x in ATLAS_THREAD.findall(out)} | {i.thread_id for i in items.values()}
        threads = {t.id: t for t in self.db.execute(select(AtlasThread.id, AtlasThread.title, AtlasThread.summary).where(AtlasThread.user_id == uid, AtlasThread.id.in_(tids)))}
        lines = out.split("\n")
        for k, line in enumerate(lines):
            i = next((items[int(x)] for x in ATLAS_ITEM.findall(line) if int(x) in items), None)
            t = threads.get(i.thread_id) if i else next((threads[int(x)] for x in ATLAS_THREAD.findall(line) if int(x) in threads), None)
            if t is None or line.startswith("To carry on"):
                continue
            n = self.number({"source_id": -t.id, "position": ("item", i.id) if i else ("thread", t.id), "title": t.title or "Untitled conversation",
                             "text": (i.quote or i.text) if i else (t.summary or t.title), "by": "", "project": "Atlas",
                             "atlas": {"thread": t.id, **({"item": i.id} if i else {})}})
            lines[k] = f"{line} [{n}]"
        return "\n".join(lines)

    def run(self, name: str, args: dict) -> tuple[str, str, bool]:
        """(text for the model, short result, failed)."""
        why = valid(name, args)
        if why:
            return f"Invalid arguments: {why} Received: {json.dumps(args)[:500]}", "invalid request", True
        try:
            if name in ATLAS:
                return self.atlas(name, args)
            out, short = getattr(self, name)(**{k: v for k, v in args.items() if k in TOOLS[name]["params"]})
            return out, short, False
        except Exception as e:                                                  # noqa: BLE001  a tool failure goes back to the model
            self.db.rollback()
            return f"The tool failed ({type(e).__name__}).", "failed", True


def label(name: str, args: dict, turn: Turn) -> str:
    a = args if isinstance(args, dict) else {}
    if name == "search_sources":
        return f"Searching for “{str(a.get('query', ''))[:80]}”"
    if name == "list_sources":
        return f"Listing sources{' named ' + repr(a['title_contains']) if a.get('title_contains') else ''}"
    if name == "read_source":
        sid = a.get("source_id")
        t = turn.db.scalar(select(PkSource.title).where(PkSource.id == sid)) if isinstance(sid, int) and turn.allowed([sid]) else None
        return f"Reading “{t}”" if t else "Reading a source"
    if name == "search_platform":
        return f"Searching KB Curation for “{str(a.get('query', ''))[:80]}”"
    if name == "read_article":
        return f"Reading article {str(a.get('article', ''))[:40]}"
    if name == "save_note":
        return f"Saving a note “{str(a.get('title', ''))[:80]}”"
    if name == "atlas_recall":
        return f"Looking in Atlas for “{str(a.get('topic') or a.get('project') or 'your projects')[:80]}”"
    if name == "atlas_map":
        return "Opening your Atlas map"
    if name == "atlas_thread":
        return f"Reading conversation {str(a.get('thread', ''))[:60]}"
    if name == "atlas_item":
        return "Removing an item in Atlas" if a.get("remove") else f"Changing item {a['item']} in Atlas" if a.get("item") else "Adding to Atlas"
    if name == "atlas_set_thread":
        return f"Changing conversation {str(a.get('thread', ''))[:60]}"
    if name == "atlas_set_project":
        return f"Creating project “{str(a['create'])[:60]}”" if a.get("create") else f"Changing project {str(a.get('project', ''))[:60]}"
    if name == "atlas_link":
        return f"Connecting conversations {str(a.get('thread', ''))[:30]} and {str(a.get('other', ''))[:30]}"
    return name


# ── one model step, per provider ──────────────────────────────────────────────
# A step yields ("text", str) and ("thinking", str) while it is written, then ("final", Step).

@dataclass
class Step:
    text: str
    calls: list[tuple[str, str, object]]     # (call id, tool name, arguments)
    stop: str                                # end | tools | length | refusal
    raw: object = None                       # what goes back into the conversation
    context: int = 0                         # tokens the model read for this step (the conversation, sources and tool results so far)
    out: int = 0                             # tokens it wrote


def _claude_tools(names: list[str]) -> list[dict]:
    return [{"name": n, "description": TOOLS[n]["description"], "input_schema": schema(n), "eager_input_streaming": True} for n in names]


def _claude_step(model: str, system: str, msgs: list, names: list[str]) -> Iterator[tuple[str, object]]:
    import anthropic

    kw: dict = {"model": model, "system": system, "messages": msgs, "tools": _claude_tools(names), "max_tokens": 32000,
                "cache_control": {"type": "ephemeral"}}          # the conversation so far is re-read on every step: cache it
    if not model.startswith(("claude-haiku-4", "claude-3", "claude-sonnet-4-5", "claude-opus-4-5")):
        kw["thinking"] = {"type": "adaptive", "display": "summarized"}
        kw["output_config"] = {"effort": ANTHROPIC_EFFORT}
    beta = model.startswith(("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5"))
    client = ai._anthropic_client()
    api = client.beta.messages if beta else client.messages
    if beta:                      # if a safety check declines, Anthropic re-runs the request on a fallback model in the same call
        kw |= {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    started, where = time.monotonic(), (AREA, "assistant")
    try:
        try:
            with api.stream(**kw) as stream:
                for ev in stream:
                    if ev.type == "content_block_delta":
                        if ev.delta.type == "text_delta" and ev.delta.text:
                            yield "text", ev.delta.text
                        elif ev.delta.type == "thinking_delta" and ev.delta.thinking:
                            yield "thinking", ev.delta.thinking
                final = stream.get_final_message()
        except ValueError:
            raise                                                  # a tool input the SDK could not parse: the caller retries the step
        except Exception as e:
            ai._record(model, started, where, error=e)
            raise
    except anthropic.RateLimitError as e:
        raise ai.AIError("Claude is busy (rate limit). Try again in a moment.", retry=True) from e
    except anthropic.APIStatusError as e:
        raise ai.AIError(f"Claude answered {e.status_code}: {e.message}", retry=e.status_code >= 500) from e
    except anthropic.APIConnectionError as e:
        raise ai.AIError(f"Claude could not be reached ({type(e).__name__}).", retry=True) from e
    ai._record(model, started, where, result=final)
    calls = [(b.id, b.name, b.input) for b in final.content if b.type == "tool_use"]
    stop = {"refusal": "refusal", "max_tokens": "length"}.get(final.stop_reason, "tools" if calls else "end")
    u = getattr(final, "usage", None)
    read = sum(getattr(u, k, 0) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")) if u else 0
    yield "final", Step(text="".join(b.text for b in final.content if b.type == "text"), calls=calls, stop=stop,
                        raw={"role": "assistant", "content": final.content}, context=read, out=(getattr(u, "output_tokens", 0) or 0) if u else 0)


def _claude_results(results: list[tuple[str, str, bool]]) -> list[dict]:
    return [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": cid, "content": out, **({"is_error": True} if bad else {})}
                                         for cid, out, bad in results]}]


def _openai_tools(names: list[str]) -> list[dict]:
    return [{"type": "function", "function": {"name": n, "description": TOOLS[n]["description"], "parameters": schema(n)}} for n in names]


def _openai_step(model: str, system: str, msgs: list, names: list[str]) -> Iterator[tuple[str, object]]:
    body: dict = {"model": model, "messages": [{"role": "system", "content": system}, *msgs], "tools": _openai_tools(names),
                  "stream": True, "stream_options": {"include_usage": True}}
    effort = ai_routing.openai_effort(model)
    if effort:
        body["reasoning_effort"] = effort
    else:
        body["temperature"] = 0.2
    started, where = time.monotonic(), (AREA, "assistant")
    text, calls, finish, usage = "", {}, None, None
    try:
        with httpx.stream("POST", "https://api.openai.com/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
                          timeout=httpx.Timeout(240, connect=15)) as r:
            if r.status_code != 200:
                r.read()
                ai._record(model, started, where, error=RuntimeError(f"HTTP {r.status_code}"))
                detail = ""
                try:
                    detail = r.json().get("error", {}).get("message", "")[:200]
                except ValueError:
                    pass
                raise ai.AIError(f"OpenAI answered {r.status_code}{': ' + detail if detail else ''}.", retry=r.status_code in (429, 500, 502, 503, 504))
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                usage = chunk.get("usage") or usage
                for ch in chunk.get("choices") or []:
                    d = ch.get("delta") or {}
                    if d.get("content"):
                        text += d["content"]
                        yield "text", d["content"]
                    for tc in d.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                        slot["id"] = tc.get("id") or slot["id"]
                        f = tc.get("function") or {}
                        slot["name"] += f.get("name") or ""
                        slot["args"] += f.get("arguments") or ""
                    finish = ch.get("finish_reason") or finish
    except httpx.HTTPError as e:
        ai._record(model, started, where, error=e)
        raise ai.AIError(f"OpenAI could not be reached ({type(e).__name__}).", retry=True) from e
    ai._record(model, started, where, usage=usage)
    parsed = []
    for slot in (calls[i] for i in sorted(calls)):
        try:
            args = json.loads(slot["args"] or "{}")
        except ValueError:
            args = {"_unparsed": slot["args"][:500]}
        parsed.append((slot["id"], slot["name"], args))
    stop = "length" if finish == "length" else "refusal" if finish == "content_filter" else "tools" if parsed else "end"
    raw = {"role": "assistant", "content": text or None,
           **({"tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["args"] or "{}"}}
                               for c in (calls[i] for i in sorted(calls))]} if calls else {})}
    yield "final", Step(text=text, calls=parsed, stop=stop, raw=raw, context=(usage or {}).get("prompt_tokens") or 0, out=(usage or {}).get("completion_tokens") or 0)


def _openai_results(results: list[tuple[str, str, bool]]) -> list[dict]:
    return [{"role": "tool", "tool_call_id": cid, "content": out} for cid, out, _ in results]


# ── the loop ──────────────────────────────────────────────────────────────────

CITE = re.compile(r"\[(\d{1,3})\]")


def history(past: list[dict]) -> list[dict]:
    """The chat so far as plain turns, newest kept first up to HISTORY_CHARS. Old citation numbers are taken out:
    they meant passages of an earlier answer and would be confused with this one's."""
    out, used = [], 0
    for m in reversed(past):
        text = CITE.sub("", m["content"] or "").strip()
        if m["role"] == "assistant" and (m.get("meta") or {}).get("ask"):
            ask = m["meta"]["ask"]
            text = f"{text}\n(Options offered: {'; '.join(ask.get('options') or [])})"
        if not text:
            continue
        if used + len(text) > HISTORY_CHARS:
            break
        out.append({"role": m["role"], "content": text})
        used += len(text)
    out.reverse()
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def converse(db: Session, scope: Scope, question: str, past: list[dict]) -> Iterator[dict]:
    """Run the assistant on one message. Yields the events in the module docstring except done/followups, and finally
    {"type": "result", ...} for the caller to save."""
    turn = Turn(db, scope)
    if not ai.provider(AREA):
        found = pk.search(db, scope.project_ids, question, scope.source_ids, k=4)
        text = pk.answer(question, found, []) if found else "The AI is off on this server, and nothing in the sources matched."
        yield {"type": "text", "delta": text}
        yield {"type": "result", "text": text, "cites": [], "steps": [], "thinking": "", "ask": None, "saved": []}
        return
    model = ai.model("personal", AREA)
    claude = ai_routing.provider_of(model) == "anthropic"
    step_fn, results_fn = (_claude_step, _claude_results) if claude else (_openai_step, _openai_results)
    system = system_prompt(db, scope)
    names = tool_names(scope)
    msgs: list = [*history(past), {"role": "user", "content": question}]
    answer, thinking, n = "", "", 0
    retries = 0
    began, run = time.monotonic(), {"model": model, "calls": 0, "context": 0, "out": 0}      # how this answer was made, shown under it
    for i in range(MAX_STEPS):
        before, fresh = answer, True
        try:
            final: Step | None = None
            for kind, val in step_fn(model, system, msgs, names):
                if kind == "text":
                    if fresh and answer and not answer.endswith("\n"):
                        answer += "\n\n"
                        yield {"type": "text", "delta": "\n\n"}
                    fresh = False
                    answer += val
                    yield {"type": "text", "delta": val}
                elif kind == "thinking":
                    thinking += val
                    yield {"type": "thinking", "delta": val}
                else:
                    final = val
        except ValueError:                                   # Claude wrote a tool input that could not be parsed: run the step again
            retries += 1
            if retries > 2:
                raise ai.AIError("The AI's request to a tool could not be read. Try asking again.")
            answer = before
            yield {"type": "retract", "text": answer}
            continue
        run["calls"] += 1
        run["context"] = max(run["context"], final.context)   # the most it had in front of it at once
        run["out"] += final.out
        if final.stop == "refusal":
            if not answer.strip():
                answer = "I can't help with that request."
                yield {"type": "text", "delta": answer}
            break
        if not final.calls:
            if final.stop == "length":
                answer += "\n\n*(The answer was cut off because it was too long. Ask me to continue.)*"
                yield {"type": "text", "delta": "\n\n*(The answer was cut off because it was too long. Ask me to continue.)*"}
            break
        if final.stop == "length":                           # a tool input cut off mid-way: don't run it
            break
        ask = next(((cid, a) for cid, name, a in final.calls if name == "ask_user"), None)
        if ask and not valid("ask_user", ask[1]):
            a = ask[1]
            options = [str(o).strip()[:200] for o in a["options"] if str(o).strip()][:6]
            turn.ask = {"question": str(a["question"]).strip()[:1000], "options": options, "multiple": bool(a.get("multiple"))}
            break
        results = []
        last = i == MAX_STEPS - 2
        for cid, name, args in final.calls:
            if name == "ask_user":                           # invalid ask: tell the model
                results.append((cid, f"Invalid arguments: {valid('ask_user', args)}", True))
                continue
            n += 1
            sid = f"s{n}"
            step = {"id": sid, "tool": name, "label": label(name, args, turn)}
            yield {"type": "step", **step, "status": "running"}
            out, short, bad = turn.run(name, args)
            step |= {"status": "error" if bad else "done", "detail": short}
            turn.steps.append(step)
            yield {"type": "step", **step}
            if name == "save_note" and not bad:
                yield {"type": "note", "source": turn.saved[-1]}
            if last:
                out += "\n\nThat was your last tool call: write your answer now from what you have."
            results.append((cid, out, bad))
        msgs += [final.raw, *results_fn(results)]
    else:
        if not answer.strip():
            answer = "I ran out of steps before finishing. Try a narrower question."
            yield {"type": "text", "delta": answer}

    if turn.ask:
        q = turn.ask["question"]
        answer = f"{answer.rstrip()}\n\n{q}".strip() if answer.strip() else q
    elif not answer.strip():
        answer = "I couldn't put an answer together. Try asking again, perhaps with other words."
        yield {"type": "text", "delta": answer}
    used = sorted({int(x) for x in CITE.findall(answer) if 0 < int(x) <= len(turn.passages)})
    cites = [{"n": k, "source_id": turn.passages[k - 1]["source_id"], "title": turn.passages[k - 1]["title"], "snippet": turn.passages[k - 1]["text"][:700],
              "by": turn.passages[k - 1]["by"], "project": turn.passages[k - 1]["project"],
              **({"atlas": turn.passages[k - 1]["atlas"]} if turn.passages[k - 1].get("atlas") else {})} for k in used]
    yield {"type": "result", "text": answer.strip(), "cites": cites, "steps": turn.steps, "thinking": thinking[-6000:], "ask": turn.ask,
           "saved": turn.saved, "run": {**run, "ms": int((time.monotonic() - began) * 1000)}}


FOLLOW = ("You help a chat with an assistant over a person's own documents. You get the person's last message and the "
          "assistant's reply. Decide one thing first: did the assistant hold back from doing what was asked, and instead ask "
          "the person something it needs before it can go on? A reply that did the task (gave the answer, wrote the draft) "
          "and then offers changes or more help (\"let me know if you'd like...\") is NOT asking: answer no. So is a reply that "
          "reports questions that are open somewhere else (in a project, a document or an earlier conversation): answer no.\n"
          "- If yes: give that question (as written, shortened if long) and 2 to 5 short, complete replies the person could "
          "click as they are: answers in their voice (\"December 1 to 5\", \"Full-time staff\"), never questions back and never "
          "placeholders like \"please specify\".\n"
          "- If no: give up to 3 short follow-up questions or requests (under 12 words each) that build on the reply and that "
          "the person would plausibly want next. No generic ones; an empty list is fine.\n"
          "Write in the language of the person's message.")
REPLY = 'Reply as JSON: {"asks": true|false, "question": "...", "replies": ["..."], "followups": ["..."]}'
REPLY_TITLED = 'Reply as JSON: {"asks": true|false, "question": "...", "replies": ["..."], "followups": ["..."], "title": "..."}'


OFFER = re.compile(r"\b(let me know|if you('d| would) like|feel free|would you like me to|want me to|happy to|i can also)\b", re.I)


def asks_back(answer: str) -> bool:
    """Whether a reply could be a clarifying question rather than an answer: short, and not ending on an offer of more help."""
    last = answer.strip().split("\n\n")[-1]
    return len(answer) < 800 and not OFFER.search(last)


TITLE = ('\n- Also give "title": a 2 to 6 word title for this conversation, as a chat list shows it (sentence case, no quotes, '
         'no trailing period), e.g. "Late work policy changes".')


def after(question: str, answer: str, title: bool = False) -> dict:
    """What to offer under a finished answer: {"ask": {question, options, multiple}} when the answer asked the person
    something in its text (some models never use ask_user), else {"followups": [...]}; with `title`, also {"title"} for a
    new chat. Empty when it fails."""
    try:
        out = ai.ask_json(FOLLOW + (TITLE + "\n" + REPLY_TITLED if title else "\n" + REPLY), f"Person: {question[:2000]}\n\nAssistant: {answer[:6000]}", kind="small",
                          max_tokens=400, timeout=25, area=AREA)
    except Exception:                                        # noqa: BLE001  suggestions are optional
        return {}
    clean = lambda xs, n: [str(x).strip()[:200] for x in xs if isinstance(x, str) and str(x).strip()][:n] if isinstance(xs, list) else []
    named = {"title": t} if title and (t := str(out.get("title") or "").strip().strip('"').rstrip(".")[:80]) else {}
    replies = clean(out.get("replies"), 5)
    if out.get("asks") is True and len(replies) >= 2 and asks_back(answer):    # not always with a "?"; the small model over-calls it
        return {"ask": {"question": str(out.get("question") or "").strip()[:1000], "options": replies, "multiple": False}, **named}
    qs = clean(out.get("followups"), 3)
    return ({"followups": qs} if qs else {}) | named


# ── streaming endpoints ───────────────────────────────────────────────────────

def sse(ev: dict) -> str:
    return f"data: {json.dumps(ev, default=str)}\n\n"


@dataclass
class Plan:
    """Everything the stream needs, decided (and access-checked) before it starts."""
    scope: Scope
    question: str
    chat_id: int | None                        # an existing chat of the asker's, or None for a new one
    new_chat: dict                             # PkChat fields for a new chat
    source_ids: list[int]
    replace_from: int | None                   # edit or retry: messages from this id on are replaced
    chat_dict: Callable[[Session, PkChat], dict]


def stream(plan: Plan) -> StreamingResponse:
    def events() -> Iterator[str]:
        db = SessionLocal()
        started, out = time.monotonic(), {"ok": False, "error": "", "chat_id": plan.chat_id}   # for the activity log
        result = None
        try:
            c = db.get(PkChat, plan.chat_id) if plan.chat_id else None
            past = [pk.message_dict(m) for m in db.scalars(select(PkMessage).where(PkMessage.chat_id == c.id).order_by(PkMessage.id))] if c else []
            if plan.replace_from:
                past = [m for m in past if m["id"] < plan.replace_from]
            for ev in converse(db, plan.scope, plan.question, past):
                if ev["type"] == "result":
                    result = ev
                else:
                    yield sse(ev)
            fresh = c is None
            if c is None:
                c = PkChat(**plan.new_chat, title=plan.question[:80])
                db.add(c)
                db.flush()
            elif plan.replace_from:
                db.execute(delete(PkMessage).where(PkMessage.chat_id == c.id, PkMessage.id >= plan.replace_from))
            asked = PkMessage(chat_id=c.id, user_id=plan.scope.user_id, role="user", content=plan.question, source_ids=plan.source_ids)
            db.add(asked)
            meta = {k: result[k] for k in ("steps", "thinking", "ask", "saved", "run") if result.get(k)}
            reply = PkMessage(chat_id=c.id, user_id=plan.scope.user_id, role="assistant", content=result["text"], citations=result["cites"],
                              source_ids=plan.source_ids, meta=meta)
            db.add(reply)
            c.updated_at = now()
            db.commit()
            out.update(ok=True, chat_id=c.id, title=c.title, message_id=reply.id)
            # logged now, while the answer is complete: if the person leaves before the follow-ups, the rest may never run
            _log_safely(plan, result, out, started)
            out["logged"] = True
            yield sse({"type": "done", "chat": plan.chat_dict(db, c), "question": pk.message_dict(asked), "message": pk.message_dict(reply)})
            if (not result["ask"] or fresh) and ai.provider(AREA):
                extra = after(plan.question, result["text"], title=fresh)
                if result["ask"]:                              # it asked with ask_user already: only the new chat's title
                    extra = {k: v for k, v in extra.items() if k == "title"}
                if (t := extra.pop("title", None)):
                    c.title = t
                    db.commit()
                    yield sse({"type": "title", "chat": plan.chat_dict(db, c)})
                if extra:
                    reply.meta = {**meta, **extra}
                    db.commit()
                    if "ask" in extra:
                        yield sse({"type": "ask", "message_id": reply.id, "ask": extra["ask"]})
                    else:
                        yield sse({"type": "followups", "message_id": reply.id, "questions": extra["followups"]})
        except ai.AIError as e:
            db.rollback()
            out["error"] = f"AI error: {e}"
            yield sse({"type": "error", "detail": f"The AI did not answer ({e}). Try again in a moment."})
        except GeneratorExit:                                # the person pressed Stop or left: nothing was saved
            out["error"] = out["error"] or "Stopped before the answer finished"
            raise
        except Exception as e:                               # noqa: BLE001  the stream has started: report, don't raise
            db.rollback()
            out["error"] = f"{type(e).__name__}: {e}"
            yield sse({"type": "error", "detail": f"Something went wrong ({type(e).__name__}). Try again."})
        finally:
            db.close()
            if not out.get("logged"):                    # it failed or was stopped before the answer was saved
                _log_safely(plan, result, out, started)

    # X-Accel-Buffering: nginx would otherwise hold the whole reply back until it is finished
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _log_safely(plan: "Plan", result: dict | None, out: dict, started: float) -> None:
    try:
        _log_turn(plan, result, out, int((time.monotonic() - started) * 1000))
    except Exception:                                        # noqa: BLE001  the log must never break a chat
        log.warning("chat turn not logged", exc_info=True)


def _log_turn(plan: "Plan", result: dict | None, out: dict, ms: int) -> None:
    """The whole turn in the activity log: question, answer, steps, sources, citations, model, time, or what went wrong."""
    s = plan.scope
    r = result or {}
    activity_log.record_chat(
        user_id=s.user_id, user_name=s.user_name, project_id=None if s.wide else (s.project_ids[0] if s.project_ids else None),
        chat_id=out.get("chat_id"), where=f"Team KB · {s.title.removeprefix('Team KB: ')}" if s.team else "Personal KB · Chat" if s.atlas else f"Personal KB · {s.title}",
        question=plan.question, answer=r.get("text", ""), ms=ms, ok=out.get("ok", False) and not out.get("error"),
        error=out.get("error", ""), chat_title=out.get("title", ""), message_id=out.get("message_id"), edited_from=plan.replace_from,
        source_ids=plan.source_ids, citations=r.get("cites", []), steps=r.get("steps", []), thinking=r.get("thinking", ""),
        ask=r.get("ask"), saved=r.get("saved", []),
        model=ai.model("personal", AREA), provider=ai.provider(AREA), instructions=bool(s.instructions.strip()))


class ChatIn(BaseModel):
    question: str
    source_ids: list[int] = []                # empty: every source
    chat_id: int | None = None
    replace_from: int | None = None           # id of one of your messages in the chat: it and everything after are replaced


def _replace_from(db: Session, c: PkChat | None, mid: int | None) -> int | None:
    if mid is None:
        return None
    m = db.get(PkMessage, mid)
    if c is None or m is None or m.chat_id != c.id or m.role != "user":
        raise HTTPException(400, "That message can't be edited.")
    return mid


@router.post("/api/personal/projects/{pid}/chat")
def project_chat(pid: int, b: ChatIn, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    a = pk.access(db, user, pid)
    question = b.question.strip()[:8000]
    if not question:
        raise HTTPException(400, "Type a message.")
    ids = list(db.scalars(select(PkSource.id).where(PkSource.project_id == pid, PkSource.id.in_(b.source_ids)))) if b.source_ids else []
    if b.source_ids and not ids:
        raise HTTPException(400, "Pick at least one source to answer from.")
    c = None
    if b.chat_id:
        c = db.get(PkChat, b.chat_id)
        if c is None or c.project_id != pid or c.user_id != user.id:     # a teammate's chat is read-only
            raise HTTPException(404, "That chat does not exist.")
    p = a.project
    scope = Scope(project_ids=[pid], source_ids=ids or None, title=p.name, description=p.description, instructions=p.instructions or "", user_name=user.name,
                  note_project=pid if a.can_upload else None, user_id=user.id)
    return stream(Plan(scope=scope, question=question, chat_id=c.id if c else None,
                       new_chat={"project_id": pid, "user_id": user.id, "visitor": a.role == "visitor"}, source_ids=ids,
                       replace_from=_replace_from(db, c, b.replace_from), chat_dict=lambda d, ch: pk.chat_dict(ch, user, user.name)))


class TeamChatIn(BaseModel):
    about: str
    question: str
    chat_id: int | None = None
    replace_from: int | None = None


@router.post("/api/personal/team/chat")
def team_chat(b: TeamChatIn, user: User = Depends(tk.team_user), db: Session = Depends(get_db)):
    question = b.question.strip()[:8000]
    if not question:
        raise HTTPException(400, "Type a message.")
    c = tk.my_chat(db, user, b.chat_id) if b.chat_id else None
    if c is not None and c.about != b.about:
        raise HTTPException(400, "This chat is about someone else. Start a new chat.")
    people = tk.covered(db, b.about)
    ids = tk.projects_of(db, [u.id for u in people])
    if not ids:
        raise HTTPException(400, "They have no Personal KB projects yet.")
    who = tk.label(db, b.about)
    scope = Scope(project_ids=ids, source_ids=None, title=f"Team KB: {who}", user_name=user.name, user_id=user.id, team=True,
                  description=f"Asking about {who}: " + ", ".join(f"{u.name} ({u.team_role})" for u in people[:30]))
    return stream(Plan(scope=scope, question=question, chat_id=c.id if c else None,
                       new_chat={"project_id": None, "user_id": user.id, "about": b.about}, source_ids=[],
                       replace_from=_replace_from(db, c, b.replace_from), chat_dict=tk.chat_dict))


# ── the instant chat: no project to pick, your whole Personal KB and your Atlas ──

QUICK = "me"                 # PkChat.about of an instant chat (Team KB chats hold who they are about; project chats None)


class QuickIn(BaseModel):
    question: str
    chat_id: int | None = None
    replace_from: int | None = None


def quick_of(db: Session, user: User, cid: int) -> PkChat:
    c = db.get(PkChat, cid)
    if c is None or c.about != QUICK or c.user_id != user.id:
        raise HTTPException(404, "That chat does not exist.")
    return c


@router.post("/api/personal/quick/chat")
def quick_chat(b: QuickIn, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    question = b.question.strip()[:8000]
    if not question:
        raise HTTPException(400, "Type a message.")
    c = quick_of(db, user, b.chat_id) if b.chat_id else None
    scope = Scope(project_ids=list(db.scalars(pk.my_project_ids(db, user))), source_ids=None, title="Chat", user_name=user.name, user_id=user.id, atlas=True)
    return stream(Plan(scope=scope, question=question, chat_id=c.id if c else None, new_chat={"project_id": None, "user_id": user.id, "about": QUICK},
                       source_ids=[], replace_from=_replace_from(db, c, b.replace_from), chat_dict=lambda d, ch: pk.chat_dict(ch, user, user.name)))


@router.get("/api/personal/quick/chats/{cid}")
def quick_get(cid: int, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    c = quick_of(db, user, cid)
    return {**pk.chat_dict(c, user, user.name), "messages": pk.messages(db, c)}


@router.patch("/api/personal/quick/chats/{cid}")
def quick_edit(cid: int, b: pk.ChatPatch, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    c = quick_of(db, user, cid)
    if b.title is not None:
        if not b.title.strip():
            raise HTTPException(400, "Give the chat a name.")
        c.title = b.title.strip()[:200]
    if b.starred is not None:
        c.starred = b.starred
    db.commit()
    return pk.chat_dict(c, user, user.name)


@router.delete("/api/personal/quick/chats/{cid}")
def quick_remove(cid: int, user: User = Depends(pk.pk_user), db: Session = Depends(get_db)):
    db.delete(quick_of(db, user, cid))
    db.commit()
    return {"ok": True}
