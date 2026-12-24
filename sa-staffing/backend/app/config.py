import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://localhost:5432/sa_staffing")
WEB_ORIGIN = os.getenv("WEB_ORIGIN", "http://localhost:3020")
BASE_PATH = os.getenv("BASE_PATH", "")
# Texts go out only when all three are set; otherwise they are just logged.
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM = os.getenv("TWILIO_FROM", "")
