# Atlas: the map of everything done in Claude

## The problem

Claude loses context as a chat grows, and every new chat starts from nothing. With several projects and many chats
there is no picture of what belongs to what, what was decided, and what is still open.

## What Atlas is

A section of Personal KB (`/personal/atlas`) that keeps every Claude conversation whole, reads it for what matters,
files it into a project and connects it to the conversations it continues. Claude reads it back, so a new chat
starts where the last one stopped. Everything is private to its person: Team KB and project members never see it.

| Thing | What it is |
|---|---|
| Thread | One Claude conversation, kept in full. It only grows at its end, so a quote's position holds. |
| Item | Something remembered from a thread: decision, task, open question, highlight, milestone. It carries the exact words it came from and where they are in the thread. |
| Project | The body of work threads belong to, with where it stands, where it was left off and next steps. |
| Link | How one thread relates to another: continues, depends on, supersedes, duplicates, related, and why. |

## How a conversation gets in

| Way | How | Automatic? |
|---|---|---|
| Claude Code | The sync hook (the same one Orbit installs) sends each session; kept when "Keep my Claude Code sessions" is on. A new session in a folder starts with that folder's memory. | Yes |
| claude.ai, Claude Desktop | The connector's `atlas_save` (turns word for word) and `atlas_recall`. Claude calls them when its instructions say so: a connector cannot receive a chat by itself. The Connect page gives the line to paste into Claude's preferences. | When Claude follows the instruction |
| Import | A claude.ai export (.zip). Conversations wait until picked; a conversation already here only grows. | No |
| Paste | Any text. | No |

## What happens to it (backend/app/atlas.py)

1. **Read**: every character of the new part goes to the AI in order, in pieces of 45,000 characters, with what is already
   remembered. Each item must quote the conversation; the quote is looked up in the text. Found: the item points at
   that place. Not found: the item is kept but marked "check it".
2. **Index**: passages for the search (keywords and meaning), only from where the thread grew.
3. **Place**: into a project (existing or new) and linked to related threads. The AI only picks among projects and
   threads it was shown; what the person placed by hand is never moved.
4. **Settle**: tasks, questions and decisions of the project that the thread finished, answered or replaced are closed.
5. **Brief**: the project's "where it stands / left off / next" is rewritten from all its threads.

The full text always stays, and search and answers go back to it, so nothing depends on a summary of a summary.

## Screens

- **Map**: a mind map. You → projects → conversations → (for the picked one) what was remembered. Curves show how
  conversations connect.
- **Timeline**: one lane per project over time, then the conversations day by day.
- **Ledger**: every decision, task, question, highlight and milestone, with its quote and conversation.
- **Connect**: the four ways in.
- **Ask your memory**: answers only from what was kept, each fact with the conversation it came from.
- The side panel edits anything: rename, move, mark done, add or remove items and links, read the conversation at the
  quoted place, copy a "continue in Claude" prompt.

## Connector tools

`atlas_recall` (what is remembered about a subject or project), `atlas_save` (keep this conversation), `atlas_map`
(all projects and conversations), `atlas_thread` (open one to carry on). Served to anyone with Personal KB.
