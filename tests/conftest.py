"""Shared test fixtures and stubs for the multi-user-custom-ui property tests.

These fixtures keep property-based tests fast and isolated by replacing the
real SQLite database, Telegram HTTP calls, live scrapers, and the file logger
with in-process stubs.  Importing this module is side-effect free; the heavy
work happens inside the fixtures so tests only pay for what they request.
"""
import logging
import sqlite3

import pytest

import database.database as database_module
from logs.logger import logger as app_logger


# ---------------------------------------------------------------------------
# Pytest configuration
# ---------------------------------------------------------------------------

def pytest_configure(config):
    """Register custom markers used to tag property-based tests.

    Property tests are tagged ``Feature: multi-user-custom-ui`` and
    ``Property N: <text>`` per the design document's testing strategy.
    """
    config.addinivalue_line(
        "markers",
        "feature(name): feature tag, e.g. 'multi-user-custom-ui'",
    )
    config.addinivalue_line(
        "markers",
        "property(text): property tag, e.g. 'Property 1: Registration admission'",
    )


# ---------------------------------------------------------------------------
# Temporary database
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_db(monkeypatch, tmp_path):
    """Create a temporary SQLite database and point the database module at it.

    Monkeypatches ``database.database.DATABASE`` to a file inside pytest's
    ``tmp_path`` so tests never touch the real ``storage/jobs.db``.  The schema
    is created via ``initialize_database()`` which will include the multi-user
    tables once task 2.1 extends it.  The temp file is removed automatically by
    pytest when the test session cleans up ``tmp_path``.
    """
    db_path = tmp_path / "test_jobs.db"
    monkeypatch.setattr(database_module, "DATABASE", str(db_path))
    database_module.initialize_database()
    yield str(db_path)


def db_connect(path):
    """Open a connection to *path* with row objects enabled for easy asserts."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------------------
# Telegram stub
# ---------------------------------------------------------------------------

class StubTelegram:
    """In-process stand-in for the Telegram Bot API.

    Records every message that would be sent and can serve canned updates from
    ``get_updates``.  ``send_ok`` toggles whether sends succeed, enabling
    send-failure-isolation tests (Property 17).

    The method signatures match the target design (task 7.1):
    ``send_message(chat_id, message)``, ``get_updates(offset)``,
    ``notify_user(chat_id, job, score)``.
    """

    def __init__(self):
        self.sent = []          # list of {"chat_id": int, "text": str}
        self.updates = []        # canned updates returned by get_updates
        self.send_ok = True      # set False to simulate send failures

    def send_message(self, chat_id, message):
        if not self.send_ok:
            return False
        self.sent.append({"chat_id": chat_id, "text": message})
        return True

    def get_updates(self, offset=None):
        return list(self.updates)

    def notify_user(self, chat_id, job, score):
        message = (
            "🚀 NEW JOB\n\n"
            f"Company: {job['company']}\n"
            f"Role: {job['title']}\n"
            f"Location: {job['location']}\n"
            f"Score: {score}\n"
            f"Source: {job['source']}\n"
            f"Link: {job['url']}"
        )
        return self.send_message(chat_id, message)


@pytest.fixture
def stub_telegram():
    """Provide a :class:`StubTelegram` instance.

    Tests wire the stub into the consuming module with ``monkeypatch`` at the
    import site (e.g. ``monkeypatch.setattr("orchestrator.run_coordinator.notify_user", stub.notify_user)``)
    once those modules exist.  No HTTP calls are made.
    """
    return StubTelegram()


# ---------------------------------------------------------------------------
# Scraper stub
# ---------------------------------------------------------------------------

@pytest.fixture
def stub_scraper(monkeypatch):
    """Provide a mutable list of jobs returned by ``fetch_all_jobs``.

    Tests append job dicts to the returned list; the patched
    ``fetch_all_jobs`` returns a fresh copy each call so callers cannot mutate
    the fixture's list.
    """
    jobs = []

    def _fetch_all_jobs():
        return [dict(j) for j in jobs]

    import scrapers.source_manager as source_manager
    monkeypatch.setattr(source_manager, "fetch_all_jobs", _fetch_all_jobs)
    return jobs


# ---------------------------------------------------------------------------
# Logger stub
# ---------------------------------------------------------------------------

class ListLogHandler(logging.Handler):
    """Logging handler that stores all records for assertion in tests."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    @property
    def messages(self):
        """The formatted log messages captured so far."""
        return [self.format(r) for r in self.records]


@pytest.fixture
def stub_logger():
    """Attach a list-capturing handler to the app logger and yield it.

    Tests can inspect ``handler.records`` / ``handler.messages`` to assert that
    expected events (e.g. the per-run cap message for Property 19) were logged.
    The handler is removed after the test so it never leaks across tests.
    """
    handler = ListLogHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))
    app_logger.addHandler(handler)
    yield handler
    app_logger.removeHandler(handler)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_job(company="Acme Corp", title="Software Engineer",
             location="Remote", source="greenhouse",
             url="https://example.com/job/1"):
    """Build a job dict matching the schema used across the codebase."""
    return {
        "company": company,
        "title": title,
        "location": location,
        "source": source,
        "url": url,
    }
