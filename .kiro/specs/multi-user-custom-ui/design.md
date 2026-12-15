# Design Document — Multi-User Custom UI (Phase 1)

## 1. Overview

This design replaces the single-tenant job-monitor pipeline (one hardcoded `TELEGRAM_CHAT_ID` recipient, one global `config/preferences.json` filter, one hardcoded scoring table, one global dedup) with per-user equivalents while keeping the existing GitHub Actions 4-hour cron as the only execution host. No new hosting, no always-on process, and no web UI (Phase 2) are introduced.

A scheduled run now performs, in order: one-time admin migration, retrieval and processing of pending Telegram bot commands, a single scrape of all jobs through the existing Source Manager, insertion of every scraped job into the existing `jobs` table, and an independent evaluation of every scraped job against each registered user's configuration — filtering, scoring, threshold gating, and per-user deduplication — followed by per-user notification with a per-run flood cap.

Code examples are in **Python 3.11**, the language of the existing codebase.

### Design Goals

- Preserve the existing `jobs` table, scraper pipeline, and GitHub Actions workflow structure.
- Isolate every user's evaluation and every user's send failures so one user cannot affect another.
- Keep all state in `storage/jobs.db`, persisted across runs by the existing restore/commit steps.
- Make bot commands apply within the same run they are retrieved (commands are processed before monitoring).

### Out of Scope

- Web UI / Cloudflare Pages (Phase 2).
- Long-polling or webhook bot (the bot is polled once per run).
- Changes to the GitHub Actions YAML structure beyond what is already required for `storage/jobs.db`.

---

## 2. Architecture

### Current (single-user) flow

```
main.py
  └─ initialize_database()                # creates `jobs` table
  └─ fetch_all_jobs()                     # source_manager aggregates scrapers
  └─ for job in jobs:
       process_job(job)
         ├─ matches(job)                   # global config/preferences.json
         ├─ calculate_score(job)          # hardcoded weights, MINIMUM_SCORE=10
         ├─ job_exists(url)                # global dedup in `jobs`
         ├─ insert_job(job)
         └─ send_message(message)          # to single TELEGRAM_CHAT_ID
```

### Target (multi-user) flow

```
main.run_scheduled_run()
  ├─ initialize_database()                # jobs + new multi-user tables (idempotent)
  ├─ migrate_admin_if_absent()            # one-time admin seeding (idempotent)
  ├─ process_pending_commands()            # getUpdates → route → apply → advance offset
  │     └─ replies sent per command (failures logged, not fatal)
  ├─ jobs = fetch_all_jobs()               # scrape ONCE via source_manager
  ├─ for job in jobs: insert_job(job)      # preserve existing `jobs` behavior
  └─ for user in get_all_users():
       try:
         config = get_user_config(user.chat_id)
         sent = 0
         for job in jobs:
            if not matches_for_user(job, config):        continue   # Req 4
            score = calculate_score_for_user(job, config.scoring)
            if score < config.scoring.minimum_score:     continue   # Req 5.4
            if is_seen_by_user(user.chat_id, job.url):   continue   # Req 6.2
            if not user.is_admin and sent >= CAP:        log + break # Req 8.3
            ok = notify_user(user.chat_id, job, score)              # Req 7
            if ok:
                add_seen_job(user.chat_id, job.url)                # Req 6.3
                sent += 1
            else:
                log + continue                                     # Req 7.3
       except Exception:
            log + continue                                         # Req 7.3
```

### Component map (new and modified)

| Module | Status | Responsibility |
|---|---|---|
| `main.py` | Modified | Calls `run_scheduled_run()` instead of the inline loop. |
| `orchestrator/run_coordinator.py` | New | Owns the scheduled-run sequence: migration, command processing, scrape, per-user evaluation, cap, notification, failure isolation. |
| `bot/command_router.py` | New | Parses Telegram updates, authorizes, dispatches to command handlers, returns replies. |
| `bot/command_handlers.py` | New | Implements each command (`/register`, `/allow`, `/invite`, `/revoke`, `/set*`, `/viewconfig`). |
| `database/database.py` | Modified | Adds the multi-user tables in `initialize_database()`; keeps `insert_job`/`job_exists` for the `jobs` table. |
| `database/user_store.py` | New | CRUD for users, user config, seen jobs, allowlist, invite codes, and the bot update offset. |
| `database/migration.py` | New | Idempotent admin migration seeded from `config/preferences.json` and the hardcoded weights. |
| `notifier/telegram_bot.py` | Modified | Adds `get_updates()`, makes `send_message(chat_id, message)`, adds offset-based acknowledgment. |
| `filters/job_filter.py` | Modified | Adds `matches_for_user(job, config)`; keeps legacy `matches(job)` only if needed for tests. |
| `ranking/scorer.py` | Modified | Adds `calculate_score_for_user(job, scoring)`; extracts hardcoded weights into named constants reused by migration. |
| `models/user_config.py` | New | `UserConfig` and `ScoringConfig` dataclasses with JSON (de)serialization. |
| `logs/logger.py` | Unchanged | Shared `logger`. |
| `.github/workflows/job-monitor.yml` | Unchanged | Existing restore/commit of `storage/jobs.db` and env vars already satisfy Req 10.3/10.4. |

---

## 3. Components

### 3.1 Run Coordinator (`orchestrator/run_coordinator.py`)

The single entry point invoked by `main.py`. It enforces the run ordering (commands before monitoring), the single scrape, and the per-user evaluation loop with the per-run cap and per-user failure isolation.

```python
from database.migration import migrate_admin_if_absent
from database.database import insert_job
from database.user_store import get_all_users, get_user_config, is_seen_by_user, add_seen_job
from filters.job_filter import matches_for_user
from ranking.scorer import calculate_score_for_user
from bot.command_router import process_pending_commands
from scrapers.source_manager import fetch_all_jobs
from notifier.telegram_bot import notify_user
from logs.logger import logger

PER_RUN_MESSAGE_CAP = 50


def run_scheduled_run() -> None:
    migrate_admin_if_absent()            # idempotent (Req 11)
    process_pending_commands()           # getUpdates before monitoring (Req 9.1)

    jobs = fetch_all_jobs()              # scrape once (Req 8.1)
    for job in jobs:                     # preserve existing jobs table (Req 10.2)
        insert_job(job)

    for user in get_all_users():
        _evaluate_user(user, jobs)


def _evaluate_user(user: dict, jobs: list[dict]) -> None:
    chat_id = user["chat_id"]
    is_admin = bool(user["is_admin"])
    try:
        config = get_user_config(chat_id)
        sent = 0
        for job in jobs:
            if not matches_for_user(job, config):
                continue
            score = calculate_score_for_user(job, config.scoring)
            if score < config.scoring.minimum_score:
                continue
            if is_seen_by_user(chat_id, job["url"]):
                continue
            if not is_admin and sent >= PER_RUN_MESSAGE_CAP:
                logger.info(f"Per-run cap reached for user {chat_id}")
                break
            if notify_user(chat_id, job, score):     # Req 7; returns bool
                add_seen_job(chat_id, job["url"])     # Req 6.3 only after success
                sent += 1
            # on False: log already done inside notify_user; continue (Req 7.3)
    except Exception as error:                       # Req 7.3 isolation
        logger.error(f"User {chat_id} processing failed: {error}")
```

### 3.2 Bot Command Router (`bot/command_router.py`)

Retrieves pending updates once per run, routes each to a handler, sends the handler's reply back to the sender, and advances the stored offset so processed commands are not retrieved again.

```python
from database.user_store import get_last_update_offset, set_last_update_offset
from notifier.telegram_bot import get_updates, send_message
from logs.logger import logger
import bot.command_handlers as handlers


def process_pending_commands() -> None:
    try:
        offset = get_last_update_offset()        # persisted across runs
        updates = get_updates(offset)            # offset confirms updates < offset (Req 9.2)
    except Exception as error:
        logger.error(f"Retrieving commands failed: {error}")   # Req 9.3
        return

    max_id = offset - 1
    for update in updates:
        update_id = update["update_id"]
        chat_id, text = _extract(update)
        try:
            reply = handlers.handle(chat_id, text)             # parse + authorize + execute
        except Exception as error:
            logger.error(f"Command failed: {error}")
            reply = "Command could not be processed."
        if reply:
            _send_reply(chat_id, reply)
        max_id = max(max_id, update_id)

    if max_id >= offset:
        set_last_update_offset(max_id + 1)        # next run skips these (Req 9.2)
```

`handlers.handle(chat_id, text)` performs a single dispatch:

```python
COMMANDS = {
    "/register": _register, "/allow": _allow, "/invite": _invite, "/revoke": _revoke,
    "/setkeywords": _setkeywords, "/setexclude": _setexclude, "/setlocations": _setlocations,
    "/setexperience": _setexperience, "/setexperiencefilter": _setexperiencefilter,
    "/setscoring": _setscoring, "/viewconfig": _viewconfig,
}

USAGE = { ... }  # per-command usage strings used for malformed-arg replies (Req 12.3)

def handle(chat_id: int, text: str) -> str:
    if not text or not text.startswith("/"):
        return HELP_TEXT
    cmd, _, args = text.partition(" ")
    handler = COMMANDS.get(cmd)
    if handler is None:
        return HELP_TEXT                            # Req 12.2 (registered) / unknown
    return handler(chat_id, args.strip())
```

Each handler is responsible for its own authorization and argument validation (see §6).

### 3.3 Notification (`notifier/telegram_bot.py`)

The existing module hardcodes `CHAT_ID`. It is generalized so the recipient is a parameter, and the Telegram getUpdates/sendMessage endpoints are exposed.

```python
import os, requests

TOKEN = os.getenv("TELEGRAM_TOKEN")
ADMIN_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")     # used only for migration identity
API = f"https://api.telegram.org/bot{TOKEN}"


def get_updates(offset: int | None = None) -> list[dict]:
    """getUpdates with offset; offset = last_update_id + 1 confirms prior updates."""
    params = {"timeout": 0}
    if offset is not None:
        params["offset"] = offset
    resp = requests.get(f"{API}/getUpdates", params=params, timeout=30)
    resp.raise_for_status()
    return resp.json().get("result", [])


def send_message(chat_id: int, message: str) -> bool:
    """Send text to chat_id. Returns True on Telegram ok, False on any failure."""
    try:
        resp = requests.post(f"{API}/sendMessage",
                              data={"chat_id": chat_id, "text": message}, timeout=30)
        return resp.json().get("ok", False)
    except Exception as error:
        logger.error(f"send_message to {chat_id} failed: {error}")
        return False


def notify_user(chat_id: int, job: dict, score: int) -> bool:
    """Format and send a job notification. Returns send success (Req 7.1, 7.2)."""
    message = (
        f"🚀 NEW JOB\n\n"
        f"Company: {job['company']}\n"
        f"Role: {job['title']}\n"
        f"Location: {job['location']}\n"
        f"Score: {score}\n"
        f"Source: {job['source']}\n"
        f"Link: {job['url']}"
    )
    return send_message(chat_id, message)
```

### 3.4 Per-User Filtering (`filters/job_filter.py`)

A pure function over a job and a `UserConfig`. The legacy `matches(job)` (global config) is retained only for compatibility/tests; the run coordinator uses `matches_for_user`.

```python
WILDCARD = "*"


def matches_for_user(job: dict, config) -> bool:
    title = job["title"].lower()
    location = job["location"].lower()
    return (
        _include_passes(title, config.include_keywords)
        and not _excluded(title, config.exclude_keywords)
        and _location_passes(location, config.locations)
        and _experience_passes(title, config.experience_keywords, config.experience_filter_mode)
    )


def _include_passes(title, include_keywords):           # Req 4.2/4.3
    if not include_keywords:           # empty → match nothing
        return False
    return any(k.lower() in title for k in include_keywords)


def _excluded(title, exclude_keywords):                 # Req 4.4
    return any(k.lower() in title for k in exclude_keywords)


def _location_passes(location, locations):             # Req 4.5/4.6
    if not locations or WILDCARD in locations:          # empty or "*" → skip
        return True
    return any(k.lower() in location for k in locations)


def _experience_passes(title, keywords, mode):          # Req 4.7/4.8/4.9
    if not keywords or WILDCARD in keywords:            # empty or "*" → skip
        return True
    hit = any(k.lower() in title for k in keywords)
    return hit if mode == "include" else not hit
```

### 3.5 Per-User Scoring (`ranking/scorer.py`)

The hardcoded tables are extracted into named constants so migration can seed them without duplication.

```python
DEFAULT_TITLE_WEIGHTS = {
    "software engineer": 10, "backend engineer": 10, "java developer": 8,
    "machine learning engineer": 8, "data scientist": 8, "security engineer": 8,
}
DEFAULT_LOCATION_WEIGHTS = {
    "hyderabad": 10, "bengaluru": 10, "pune": 8, "chennai": 8, "gurgaon": 8,
    "noida": 8, "mumbai": 8, "remote": 5,
}


def calculate_score_for_user(job: dict, scoring) -> int:
    title = job["title"].lower()
    location = job["location"].lower()
    return _weighted_sum(title, scoring.title_weights) + _weighted_sum(location, scoring.location_weights)


def _weighted_sum(text, weights):                       # Req 5.2/5.3
    return sum(points for kw, points in weights.items() if kw.lower() in text)
```

### 3.6 User Config Model (`models/user_config.py`)

Typed structures with JSON (de)serialization for storage.

```python
from dataclasses import dataclass, field, asdict
import json

@dataclass
class ScoringConfig:
    title_weights: dict[str, int] = field(default_factory=dict)
    location_weights: dict[str, int] = field(default_factory=dict)
    minimum_score: int = 0

@dataclass
class UserConfig:
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    experience_keywords: list[str] = field(default_factory=list)
    experience_filter_mode: str = "exclude"
    scoring: ScoringConfig = field(default_factory=ScoringConfig)

def scoring_to_json(s: ScoringConfig) -> str: return json.dumps(asdict(s))
def scoring_from_json(raw) -> ScoringConfig | None: ...   # schema-validated; None on malformed (Req 3.8)
```

---

## 4. Data Models (SQLite schema)

All tables live in `storage/jobs.db`. `initialize_database()` runs `CREATE TABLE IF NOT EXISTS` for each, so upgrades are non-destructive.

### Existing `jobs` table (unchanged — Req 10.2)
```sql
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company TEXT, title TEXT, location TEXT, source TEXT,
    url TEXT UNIQUE, discovered_at TEXT
);
```

### New tables

```sql
CREATE TABLE IF NOT EXISTS users (
    chat_id    INTEGER PRIMARY KEY,
    is_admin   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS user_config (
    chat_id                 INTEGER PRIMARY KEY REFERENCES users(chat_id) ON DELETE CASCADE,
    include_keywords        TEXT NOT NULL DEFAULT '[]',          -- JSON array
    exclude_keywords        TEXT NOT NULL DEFAULT '[]',          -- JSON array
    locations               TEXT NOT NULL DEFAULT '[]',          -- JSON array
    experience_keywords     TEXT NOT NULL DEFAULT '[]',          -- JSON array
    experience_filter_mode  TEXT NOT NULL DEFAULT 'exclude',    -- 'include' | 'exclude'
    scoring                 TEXT NOT NULL DEFAULT
        '{"title_weights":{},"location_weights":{},"minimum_score":0}'  -- JSON object
);

CREATE TABLE IF NOT EXISTS user_seen_jobs (
    chat_id  INTEGER NOT NULL REFERENCES users(chat_id) ON DELETE CASCADE,
    url      TEXT    NOT NULL,
    seen_at  TEXT    NOT NULL,
    PRIMARY KEY (chat_id, url)
);

CREATE TABLE IF NOT EXISTS allowlist (
    chat_id INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS invite_codes (
    code       TEXT PRIMARY KEY,
    valid      INTEGER NOT NULL DEFAULT 1,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS bot_meta (   -- key/value; stores last_update_id (Req 9.2)
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

### Entity relationships
```
users (1) ──< (1) user_config         [chat_id]
users (1) ──< (N) user_seen_jobs      [chat_id, url]
allowlist (N rows of chat_id)
invite_codes (N rows of code, valid)
bot_meta (key=last_update_id)
```

### Defaults on user creation (Req 1.5)
`include/exclude/locations/experience_keywords = []`, `experience_filter_mode = 'exclude'`, `scoring = {title_weights:{}, location_weights:{}, minimum_score:0}`.

---

## 5. Interfaces (key signatures)

```python
# database/user_store.py
def create_user(chat_id: int, is_admin: bool = False) -> None        # user + default config
def user_exists(chat_id: int) -> bool
def get_all_users() -> list[dict]                                    # [{chat_id, is_admin}]
def is_admin(chat_id: int) -> bool
def get_user_config(chat_id: int) -> UserConfig | None
def set_user_config(chat_id: int, config: UserConfig) -> None       # full replace
def add_seen_job(chat_id: int, url: str) -> None
def is_seen_by_user(chat_id: int, url: str) -> bool
def add_to_allowlist(chat_id: int) -> None
def is_in_allowlist(chat_id: int) -> bool
def create_invite_code() -> str                                     # returns new unique code
def is_valid_invite_code(code: str) -> bool
def revoke_invite_code(code: str) -> bool
def get_last_update_offset() -> int                                 # default 0
def set_last_update_offset(offset: int) -> None

# database/database.py (existing, unchanged)
def insert_job(job: dict) -> None
def job_exists(url: str) -> bool

# database/migration.py
def migrate_admin_if_absent() -> None

# filters/job_filter.py
def matches_for_user(job: dict, config: UserConfig) -> bool

# ranking/scorer.py
def calculate_score_for_user(job: dict, scoring: ScoringConfig) -> int

# notifier/telegram_bot.py
def get_updates(offset: int | None = None) -> list[dict]
def send_message(chat_id: int, message: str) -> bool
def notify_user(chat_id: int, job: dict, score: int) -> bool

# bot/command_router.py
def process_pending_commands() -> None
# bot/command_handlers.py
def handle(chat_id: int, text: str) -> str

# orchestrator/run_coordinator.py
def run_scheduled_run() -> None
```

---

## 6. Bot Command Protocol

| Command | Args | Authorization | Effect | Reply on error |
|---|---|---|---|---|
| `/register [code]` | optional invite code | anyone | create user iff in allowlist OR valid code (Req 1.2/1.3); idempotent if exists (Req 1.4); admin flag if chat_id == Admin (Req 1.6) | rejection / already-registered |
| `/allow <chat_id>` | chat_id | admin | add to allowlist (Req 2.1) | admin-required (Req 2.4) |
| `/invite` | none | admin | generate + store + return code (Req 2.2) | admin-required |
| `/revoke <code>` | code | admin | mark code invalid (Req 2.3) | admin-required |
| `/setkeywords <csv>` | comma list | registered | replace include keywords (Req 3.1) | usage (Req 12.3) |
| `/setexclude <csv>` | comma list | registered | replace exclude keywords (Req 3.2) | usage |
| `/setlocations <csv>` | comma list | registered | replace locations (Req 3.3) | usage |
| `/setexperience <csv>` | comma list | registered | replace experience keywords (Req 3.4) | usage |
| `/setexperiencefilter <mode>` | include\|exclude | registered | set mode (Req 3.5) | valid values (Req 3.6) |
| `/setscoring <json>` | JSON object | registered | replace scoring (Req 3.7) | schema description (Req 3.8) |
| `/viewconfig` | none | registered | list all config fields (Req 3.9) | registration-required (Req 12.1) |

### Authorization rules (enforced in handlers)
- Unregistered chat_id + any command other than `/register` → reject with "registration required" (Req 12.1), no state change.
- Admin-only commands (`/allow`, `/invite`, `/revoke`) from non-admin → reject (Req 2.4), no state change.
- Empty/malformed args for any config command → reject with that command's usage (Req 12.3), no state change.
- Unknown command from a registered chat_id → reply with the available-commands list (Req 12.2).

### CSV parsing
Comma-separated lists are split on commas, stripped of surrounding whitespace, and lower-cased for storage comparison; empty entries are dropped. `*` is stored verbatim and treated as the Wildcard Token at filter time.

### Scoring schema validation (Req 3.8)
A `/setscoring` payload is valid only when it is a JSON object with:
- `title_weights`: object mapping `str → int`
- `location_weights`: object mapping `str → int`
- `minimum_score`: integer `>= 0`

Any deviation (missing key, wrong type, negative `minimum_score`, non-object root) is rejected with a description of the expected schema, and the user's scoring is left unchanged.

---

## 7. Admin Migration (`database/migration.py`)

Runs at the start of every scheduled run and is idempotent: it acts only when no admin user exists.

```python
from config.loader import load_json
from database.user_store import user_exists, create_user, set_user_config, is_admin
from ranking.scorer import DEFAULT_TITLE_WEIGHTS, DEFAULT_LOCATION_WEIGHTS
from models.user_config import UserConfig, ScoringConfig
import os

ADMIN_MINIMUM_SCORE = 10


def migrate_admin_if_absent() -> None:
    admin_chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not admin_chat_id:
        return
    admin_chat_id = int(admin_chat_id)
    if user_exists(admin_chat_id):
        return                                  # idempotent: do not overwrite (Req 11.1)

    prefs = load_json("config/preferences.json")
    create_user(admin_chat_id, is_admin=True)  # Req 11.1
    config = UserConfig(
        include_keywords=prefs.get("include_keywords", []),
        exclude_keywords=prefs.get("exclude_keywords", []),
        locations=prefs.get("locations", []),
        experience_keywords=prefs.get("experience_keywords", []),
        experience_filter_mode="exclude",                            # Req 11.2
        scoring=ScoringConfig(
            title_weights=DEFAULT_TITLE_WEIGHTS,                     # Req 11.3
            location_weights=DEFAULT_LOCATION_WEIGHTS,
            minimum_score=ADMIN_MINIMUM_SCORE,
        ),
    )
    set_user_config(admin_chat_id, config)
```

The admin is afterward an ordinary user for configuration commands (Req 11.4); only the `is_admin` flag and cap exemption differ.

---

## 8. Multi-User Orchestration Details

- **Single scrape**: `fetch_all_jobs()` is called exactly once per run (Req 8.1). All users evaluate the same list.
- **Independent evaluation**: `matches_for_user`, `calculate_score_for_user`, and the seen-jobs lookup all key on the user's own `chat_id`; no shared filter/score/seen state exists across users (Req 8.2).
- **Per-run cap**: a non-admin user sends at most `PER_RUN_MESSAGE_CAP` (50) messages per run; the admin is exempt and receives all qualifying matches (Req 8.3/8.4). The cap counts successful sends only; capped (unsent) jobs are not marked seen, so they remain eligible next run.
- **Seen recording**: a URL is added to a user's `user_seen_jobs` only after a successful send (Req 6.3). A failed send leaves the URL unseen so it can be retried next run.
- **Preserved jobs table**: every scraped job is inserted into `jobs` (Req 10.2) exactly as today; this is independent of per-user notification.

---

## 9. Error Handling

| Failure | Handling | Requirement |
|---|---|---|
| `getUpdates` network/API failure | log, skip command processing, proceed to monitoring | 9.3 |
| Command parsing/handler exception | log, reply with generic error, continue with next update | 12.x |
| Reply send failure | log, continue | 7.3 (analogous) |
| Scraper exception (per source) | already handled in `source_manager` (try/except per source) | existing |
| Per-user evaluation exception | log, continue to next user | 7.3 |
| Single-user send failure | `send_message` returns False; URL not marked seen; continue to next job/user | 7.3, 6.3 |
| Malformed `/setscoring` JSON | reject, reply schema description, scoring unchanged | 3.8 |
| Invalid `/setexperiencefilter` mode | reject, reply valid values, mode unchanged | 3.6 |
| Unregistered config command | reject, reply "registration required", no state change | 12.1 |
| Unknown command (registered) | reply with available-commands list | 12.2 |
| Empty/malformed args | reject, reply usage, no state change | 12.3 |

No exception in any of the above aborts the scheduled run. The run always completes monitoring for all users it can.

---

## 10. Testing Strategy

**Dual approach** — unit/example tests for specific scenarios and property-based tests for universal behavior.

- **Property-based tests** target the pure logic: filtering predicates, scoring, dedup/idempotence, command authorization, registration admission, config round-trips, persistence round-trips, migration idempotence, the per-run cap, and send-failure isolation. The Telegram API and SQLite are mocked/stubbed so tests stay fast (target ≥100 iterations per property).
- **Unit/example tests** cover specific integrations: a representative scheduled run end-to-end with a stubbed scraper and a stubbed Telegram, command reply formatting, and admin command flows.
- **Smoke tests** (single execution, not PBT) verify the workflow wiring: `job-monitor.yml` restores and commits `storage/jobs.db` and supplies `TELEGRAM_TOKEN`/`TELEGRAM_CHAT_ID` (Req 10.3, 10.4).
- **Integration tests** (1–2 examples) verify the real Telegram `getUpdates`/`sendMessage` contract and the real GitHub Actions DB restore/commit behavior.

Property tests are tagged `Feature: multi-user-custom-ui, Property N: <text>` and reference this design's properties. Architecture statements (Req 4.1, 5.1, 11.4) are validated indirectly by the properties that implement them; they produce no separate property.

---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Registration admission and idempotence
*For any* chat ID, allowlist membership, and invite-code validity, a `/register` command creates a user record if and only if the chat ID is in the allowlist or the command includes a valid invite code; a `/register` from an unadmitted chat ID creates no record and produces an error reply; and a `/register` from an already-registered chat ID creates no additional record.
**Validates: Requirements 1.2, 1.3, 1.4**

### Property 2: Default config and admin flag on creation
*For any* newly created non-admin user, the user configuration equals the default (empty include/exclude/locations/experience keywords, experience filter mode "exclude", empty title and location weights, minimum score zero); and *for any* `/register` whose chat ID equals the Admin Chat ID, the created user record is marked admin.
**Validates: Requirements 1.5, 1.6**

### Property 3: Admin allowlist command
*For any* admin and any target chat ID, the `/allow <chat_id>` command adds the target chat ID to the allowlist.
**Validates: Requirements 2.1**

### Property 4: Invite code generation
*For any* admin, each `/invite` command produces a valid, stored invite code, and the codes generated across any number of calls are pairwise distinct.
**Validates: Requirements 2.2**

### Property 5: Invite revocation
*For any* valid invite code, the `/revoke <code>` command marks it invalid, and an invalidated code can no longer be used to register a new user.
**Validates: Requirements 2.3**

### Property 6: Admin command authorization
*For any* non-admin chat ID, the `/allow`, `/invite`, and `/revoke` commands are rejected and produce no change to the allowlist or invite codes.
**Validates: Requirements 2.4**

### Property 7: Config list round-trip via viewconfig
*For any* registered user and any list of keywords or locations, after a `/setkeywords`, `/setexclude`, `/setlocations`, or `/setexperience` command, the stored configuration for that field equals the supplied list and the `/viewconfig` reply contains that list.
**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.9**

### Property 8: Experience filter mode set and reject
*For any* registered user, `/setexperiencefilter` sets the mode to the supplied value when it is "include" or "exclude"; and *for any* value other than "include" or "exclude", the command is rejected, the mode is unchanged, and the reply lists the valid values.
**Validates: Requirements 3.5, 3.6**

### Property 9: Scoring set round-trip and schema rejection
*For any* registered user and any schema-valid scoring object, `/setscoring` replaces the scoring configuration and reading it back returns an equal object; and *for any* malformed scoring payload, the command is rejected, the scoring is unchanged, and the reply describes the expected schema.
**Validates: Requirements 3.7, 3.8**

### Property 10: Include keywords filter
*For any* job and any include-keyword list, the job passes the include filter if and only if at least one keyword is a case-insensitive substring of the job title; and *for any* empty include-keyword list, no job passes.
**Validates: Requirements 4.2, 4.3**

### Property 11: Exclude keywords filter
*For any* job and any exclude-keyword list, the job is rejected if and only if at least one exclude keyword is a case-insensitive substring of the job title; an empty list excludes no job.
**Validates: Requirements 4.4**

### Property 12: Location filter with wildcard
*For any* job and any location list, the location filter passes all jobs when the list is empty or contains the wildcard token `"*"`; otherwise it passes the job if and only if at least one location keyword is a case-insensitive substring of the job location.
**Validates: Requirements 4.5, 4.6**

### Property 13: Experience filter with mode and wildcard
*For any* job and any experience-keyword list, the experience filter is skipped (passes) when the list is empty or contains the wildcard token `"*"`; otherwise, in "include" mode it passes if and only if at least one keyword is a case-insensitive substring of the job title, and in "exclude" mode it rejects if and only if at least one keyword is a case-insensitive substring of the job title.
**Validates: Requirements 4.7, 4.8, 4.9**

### Property 14: Score computation
*For any* job and any scoring configuration, the computed score equals the sum of every title-weight entry whose keyword is a case-insensitive substring of the title plus every location-weight entry whose keyword is a case-insensitive substring of the location; and when both weight maps are empty, the score is zero for every job.
**Validates: Requirements 5.2, 5.3**

### Property 15: Send decision and dedup idempotence
*For any* user and any job that passes the user's filter, a job is sent to that user if and only if its computed score is at least the user's minimum score and its URL is absent from that user's seen jobs; after a successful send the URL is recorded in that user's seen jobs; and sending the same job to the same user a second time produces no further notification.
**Validates: Requirements 5.4, 6.1, 6.2, 6.3**

### Property 16: Notification routing and content
*For any* user and any job sent to that user, the notification is addressed to that user's chat ID, and the message contains the job's company, title, location, computed score, source, and link.
**Validates: Requirements 7.1, 7.2**

### Property 17: Send failure isolation
*For any* scheduled run in which sending a notification to one user fails, all other users are still processed and the run completes without aborting.
**Validates: Requirements 7.3**

### Property 18: User independence
*For any* set of registered users and any scraped jobs, each user's matched jobs depend only on that user's configuration and the scraped jobs; changing one user's configuration does not change any other user's matched jobs, and every scraped job is evaluated for every user.
**Validates: Requirements 8.1, 8.2**

### Property 19: Per-run message cap
*For any* scheduled run, each non-admin user receives at most 50 job notifications (and reaching the cap is logged), while the admin receives every qualifying job regardless of the cap.
**Validates: Requirements 8.3, 8.4**

### Property 20: Command-before-monitor ordering
*For any* scheduled run, configuration commands retrieved at the start of the run take effect in that same run's notifications.
**Validates: Requirements 9.1**

### Property 21: Command acknowledgment
*For any* command update processed during a run, the bot's update offset is advanced past it so that the update is not returned on a subsequent run's command retrieval.
**Validates: Requirements 9.2**

### Property 22: Command retrieval failure isolation
*For any* scheduled run in which retrieving pending commands fails, the failure is logged and job monitoring still executes and completes.
**Validates: Requirements 9.3**

### Property 23: Persistence round-trip
*For any* user, user configuration, seen-job URL, allowlist entry, and invite code written to the database, reading them back returns equal values; and *for any* scraped job, it is inserted into the existing `jobs` table with its URL treated as unique.
**Validates: Requirements 10.1, 10.2, 1.1**

### Property 24: Migration idempotence and seeding
*For any* state in which no admin user exists, running migration creates exactly one admin user whose chat ID is the Admin Chat ID, whose configuration is seeded from `config/preferences.json` (include, exclude, experience, locations, with experience filter mode "exclude"), and whose scoring is the hardcoded title and location weights with minimum score 10; and running migration again creates no duplicate and does not overwrite an existing admin.
**Validates: Requirements 11.1, 11.2, 11.3**

### Property 25: Unregistered config command rejection
*For any* unregistered chat ID and any configuration command other than `/register`, the command is rejected with a registration-required reply and produces no change to any stored state.
**Validates: Requirements 12.1**

### Property 26: Unknown command help
*For any* registered chat ID and any unknown command, the reply contains the list of available commands.
**Validates: Requirements 12.2**

### Property 27: Malformed argument rejection
*For any* registered chat ID and any configuration command supplied with an empty or malformed argument list, the command is rejected with that command's expected usage and produces no change to the user's configuration.
**Validates: Requirements 12.3**

### Notes on coverage
- **Requirements 4.1, 5.1, 11.4** are architecture/coverage statements. They are validated indirectly: 4.1 by Properties 10–13, 5.1 by Property 14, and 11.4 by Properties 7–9 (admin is an ordinary user for config commands). No separate property is generated.
- **Requirements 10.3, 10.4** concern GitHub Actions workflow wiring and do not vary with input; they are covered by **smoke tests** (single execution), not property-based tests.
