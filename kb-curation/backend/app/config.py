import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://localhost:5432/kb_curation")
WEB_ORIGIN = os.getenv("WEB_ORIGIN", "http://localhost:3010")
DATA_DIR = Path(os.getenv("KB_DATA_DIR", ROOT / "data"))
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
# Who writes: "anthropic" (Claude) or "openai". Search indexing (embeddings) always uses OpenAI. See app/ai.py.
AI_PROVIDER = os.getenv("AI_PROVIDER", "openai").strip().lower()
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = os.getenv("KB_ANTHROPIC_MODEL", "claude-opus-5-5")              # article proposals, Personal KB answers
ANTHROPIC_SMALL_MODEL = os.getenv("KB_ANTHROPIC_SMALL_MODEL", "claude-haiku-5-5")  # quick sorting jobs
ANTHROPIC_EFFORT = os.getenv("KB_ANTHROPIC_EFFORT", "medium")                      # low | medium | high: how hard Claude thinks
CATEGORIZE_MODEL = os.getenv("KB_CATEGORIZE_MODEL", "gpt-4o-mini")
SN_MODEL = os.getenv("KB_SN_MODEL", "gpt-4.1")                  # reconciles ServiceNow articles with linked pages
SN_IMPORT_TOKEN = os.getenv("SN_IMPORT_TOKEN", "")                # one-time import from the browser; empty = import off
SN_INSTANCE = os.getenv("SN_INSTANCE", "https://support.k12.ttu.edu")
PUBLIC_API_BASE = os.getenv("KB_PUBLIC_API_BASE", "")              # absolute API URL used in exports, e.g. https://host/kb-curation-api
PUBLIC_WEB_BASE = os.getenv("KB_PUBLIC_WEB_BASE", "")              # absolute web URL, e.g. https://host/kb-curation (Orbit sign-in for Claude)
EXTRA_ORIGINS = [o.strip() for o in os.getenv("KB_EXTRA_ORIGINS", "").split(",") if o.strip()]
GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "")
USER_AGENT = "TTU-KB-Curation/1.0 (internal knowledge base crawler)"

# Chatbot section: the chatbot's own Word document, watched for changes until the chatbot reads KB Curation instead.
# KB_DOC_URL_<CHATBOT KEY, upper case, - as _> = its SharePoint link (the same links the chatbot uses), e.g. KB_DOC_URL_K12.
KB_DOC_WATCH_MINUTES = int(os.getenv("KB_DOC_WATCH_MINUTES", "15"))    # 0 = never check on a schedule
CHATBOT_FEED_TOKEN = os.getenv("CHATBOT_FEED_TOKEN", "")               # the live chatbot reads the published chatbot KB with this; empty = feed off
# The live chatbot's API, for "Try it in the chatbot" on article pages, e.g. https://host/chatbot-api. Empty = off.
CHATBOT_API_URL = os.getenv("CHATBOT_API_URL", "").strip().rstrip("/")
# Signal reads the answers AgentScope judged not good enough from its feed, with a service token. Empty = Signal off.
AGENTSCOPE_API_URL = os.getenv("AGENTSCOPE_API_URL", "").strip().rstrip("/")     # e.g. https://host/agentscope-api
AGENTSCOPE_SERVICE_TOKEN = os.getenv("AGENTSCOPE_SERVICE_TOKEN", "").strip()
SIGNAL_EVERY_MINUTES = int(os.getenv("SIGNAL_EVERY_MINUTES", "60"))               # 0 = only when asked
SIGNAL_SIMILARITY = float(os.getenv("SIGNAL_SIMILARITY", "0.65"))                 # how alike a question must be to join a topic


def kb_doc_url(bot_key: str) -> str:
    return os.getenv("KB_DOC_URL_" + bot_key.upper().replace("-", "_"), "").strip()

PERSONAL_MODEL = os.getenv("KB_PERSONAL_MODEL", "gpt-4.1")              # answers questions in a person's Personal KB
# Personal KB and Team KB chats on Claude: Sonnet, a step above the Haiku the rest of KB Curation uses (chosen 2026-12-18)
ANTHROPIC_PERSONAL_MODEL = os.getenv("KB_ANTHROPIC_PERSONAL_MODEL", "claude-sonnet-5-5").strip()
# Atlas (app/atlas.py) reads whole conversations for decisions, tasks and links: Opus, for accuracy (chosen 2026-12-20)
ANTHROPIC_ATLAS_MODEL = os.getenv("KB_ANTHROPIC_ATLAS_MODEL", "claude-opus-5-5").strip()
# Atlas can run on another provider than the rest of KB Curation: KB_ATLAS_PROVIDER=openai reads with KB_ATLAS_OPENAI_MODEL
ATLAS_PROVIDER = os.getenv("KB_ATLAS_PROVIDER", "").strip().lower()
ATLAS_OPENAI_MODEL = os.getenv("KB_ATLAS_OPENAI_MODEL", "").strip() or PERSONAL_MODEL
# Activity logs (app/activity_log.py): the admin accounts that may read them, by name or email, comma separated; and how
# many days they are kept
LOGS_VIEWERS = os.getenv("KB_LOGS_VIEWERS", "")
LOGS_DAYS = int(os.getenv("KB_LOGS_DAYS", "365"))
PERSONAL_EMBED_MODEL = os.getenv("KB_PERSONAL_EMBED_MODEL", "text-embedding-3-small")
PERSONAL_MAX_FILE_MB = int(os.getenv("KB_PERSONAL_MAX_FILE_MB", "25"))

# Where people open the public support site, e.g. https://host/kb-curation (no trailing slash). Used for the link a
# chatbot visitor gets to follow a question they sent to the team; empty = they get the reference only.
SUPPORT_SITE_URL = os.getenv("SUPPORT_SITE_URL", "").strip().rstrip("/")

# Voice (voice.py): an ElevenLabs key that may manage Agents and their knowledge base. Empty = the Voice agent page
# explains what is missing and nothing is ever sent.
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "").strip().strip("'\"")
ELEVENLABS_API_URL = os.getenv("ELEVENLABS_API_URL", "https://api.elevenlabs.io").strip().rstrip("/")
