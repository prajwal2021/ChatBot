"""Shared fixtures. Database tests need a throwaway Postgres database: set SA_TEST_DATABASE_URL
(e.g. postgresql+psycopg://postgres:pw@localhost:5432/sa_staffing_test); they are skipped otherwise."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")  # SA_TEST_DATABASE_URL may live in backend/.env

DB = os.getenv("SA_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB, reason="set SA_TEST_DATABASE_URL to run database tests")
if DB:
    os.environ["DATABASE_URL"] = DB  # before app.db is imported, so the app never touches the real database


@pytest.fixture(autouse=True)
def no_twilio_keys(monkeypatch):
    """Real keys in backend/.env must never make a test send a real text."""
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM"):
        monkeypatch.setattr(f"app.texts.{k}", "")


@pytest.fixture()
def db():
    """A fresh schema on the test database, dropped afterwards."""
    from app.db import Base, SessionLocal, engine

    # if the app was imported before this file, the engine points at the real database
    if not (engine.url.database or "").endswith("_test"):
        raise RuntimeError(f"Refusing to wipe {engine.url.database!r}: the test database name must end in _test")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    yield s
    s.close()
    Base.metadata.drop_all(engine)


@pytest.fixture()
def client(db):
    """The real app, talking to the test database. Login throttling starts clean for each test."""
    from fastapi.testclient import TestClient

    from app import main

    main._login_fails.clear()
    with TestClient(main.app) as c:
        yield c


def make_user(db, email: str, role: str, password: str | None = None, name: str = "Ceasar", phone: str | None = None):
    """Add a user straight to the database. No password = invited, not signed up yet."""
    from app.models import User
    from app.users import hash_password

    u = User(name=name, email=email, phone=phone, role=role,
             password_hash=hash_password(password) if password else None)
    db.add(u)
    db.commit()
    return u


@pytest.fixture()
def manager_client(client, db):
    """The app, signed in as Ceasar."""
    make_user(db, "c@ttu.edu", "manager", password="longenough1")
    client.post("/api/login", json={"email": "c@ttu.edu", "password": "longenough1"})
    return client
