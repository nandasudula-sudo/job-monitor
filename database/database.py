import sqlite3
from datetime import datetime


DATABASE = "storage/jobs.db"


def connect():
    connection = sqlite3.connect(DATABASE)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database():
    connection = connect()

    cursor = connection.cursor()

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT,
            title TEXT,
            location TEXT,
            source TEXT,
            url TEXT UNIQUE,
            discovered_at TEXT
        )
        """
    )

    # Multi-user tables (Req 10.1, 1.1). Idempotent CREATE TABLE IF NOT EXISTS so
    # upgrades are non-destructive. Defaults match the documented defaults
    # (Req 1.5): empty JSON arrays for keyword/location fields, 'exclude' for
    # experience_filter_mode, and the empty-scoring JSON default.

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            chat_id    INTEGER PRIMARY KEY,
            is_admin   INTEGER NOT NULL DEFAULT 0,
            created_at TEXT    NOT NULL
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_config (
            chat_id                 INTEGER PRIMARY KEY REFERENCES users(chat_id) ON DELETE CASCADE,
            include_keywords        TEXT NOT NULL DEFAULT '[]',
            exclude_keywords        TEXT NOT NULL DEFAULT '[]',
            locations               TEXT NOT NULL DEFAULT '[]',
            experience_keywords     TEXT NOT NULL DEFAULT '[]',
            experience_filter_mode  TEXT NOT NULL DEFAULT 'exclude',
            scoring                 TEXT NOT NULL DEFAULT '{"title_weights":{},"location_weights":{},"minimum_score":0}'
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_seen_jobs (
            chat_id  INTEGER NOT NULL REFERENCES users(chat_id) ON DELETE CASCADE,
            url      TEXT    NOT NULL,
            seen_at  TEXT    NOT NULL,
            PRIMARY KEY (chat_id, url)
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS allowlist (
            chat_id INTEGER PRIMARY KEY
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS invite_codes (
            code       TEXT PRIMARY KEY,
            valid      INTEGER NOT NULL DEFAULT 1,
            created_at TEXT    NOT NULL
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS bot_meta (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )

    connection.commit()
    connection.close()


def insert_job(job):
    connection = connect()

    cursor = connection.cursor()

    discovered_at = job.get(
        "discovered_at",
        datetime.utcnow().isoformat()
    )

    try:
        cursor.execute(
            """
            INSERT INTO jobs (
                company,
                title,
                location,
                source,
                url,
                discovered_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                job["company"],
                job["title"],
                job["location"],
                job["source"],
                job["url"],
                discovered_at,
            ),
        )

        connection.commit()

    except sqlite3.IntegrityError:
        pass

    connection.close()


def job_exists(url):
    connection = connect()

    cursor = connection.cursor()

    cursor.execute(
        "SELECT id FROM jobs WHERE url = ?",
        (url,),
    )

    result = cursor.fetchone()

    connection.close()

    return result is not None