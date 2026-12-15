# Implementation Plan: Multi-User Custom UI (Phase 1)

## Overview

Phase 1 replaces the single-tenant job-monitor pipeline (one hardcoded `TELEGRAM_CHAT_ID` recipient, one global `config/preferences.json` filter, one hardcoded scoring table, one global dedup) with per-user equivalents that all run inside the existing GitHub Actions cron workflow.

The implementation is layered bottom-up so each task builds on the previous one and validates core functionality early:

1. **Foundation** — typed config models (`models/user_config.py`), package structure, and the test harness (pytest + Hypothesis).
2. **Persistence** — multi-user SQLite tables added idempotently to `database/database.py`, plus a dedicated CRUD layer in `database/user_store.py`.
3. **Pure logic** — per-user filtering (`filters/job_filter.py`) and per-user scoring (`ranking/scorer.py`), with hardcoded weights extracted into named constants.
4. **Telegram API** — `notifier/telegram_bot.py` generalized to a chat-id parameter, with `get_updates()` and `notify_user()`.
5. **Admin migration** — `database/migration.py` seeds the admin from `config/preferences.json` and the extracted weights, idempotently.
6. **Bot commands** — `bot/command_handlers.py` (the 11 commands + authorization + edge cases) and `bot/command_router.py` (getUpdates → dispatch → offset advance).
7. **Orchestration** — `orchestrator/run_coordinator.py` owns the run sequence (migrate → commands → scrape once → per-user evaluate → notify with cap and failure isolation), and `main.py` calls it.

All code is **Python 3.11**, matching the existing codebase. The existing `jobs` table, scraper pipeline, and GitHub Actions workflow structure are preserved. Property-based tests target the pure logic (≥100 iterations); unit/integration tests cover command replies and an end-to-end run with stubs. Requirements 10.3 and 10.4 (workflow YAML restore/commit and env vars) need no code change — the existing workflow already satisfies them.

## Tasks

- [ ] 1. Set up project structure, data models, and test framework
  - [-] 1.1 Create the `bot/` package and test harness
    - Create `bot/__init__.py` so `bot.command_router` and `bot.command_handlers` are importable
    - Add `pytest` and `hypothesis` to `requirements.txt` for property-based testing
    - Add `tests/conftest.py` with fixtures for a temporary SQLite database and shared stubs (logger, Telegram, scraper) so property tests stay fast and isolated
    - _Requirements: 1.1 (schema home), 9.2 (offset store)_

  - [-] 1.2 Implement `UserConfig` and `ScoringConfig` dataclasses with JSON (de)serialization in `models/user_config.py`
    - Define `ScoringConfig` (title_weights, location_weights, minimum_score) and `UserConfig` (include_keywords, exclude_keywords, locations, experience_keywords, experience_filter_mode, scoring) as dataclasses with sensible defaults
    - Implement `scoring_to_json` / `scoring_from_json` with schema validation: reject anything that is not an object, has missing keys, wrong types (title_weights/location_weights not str→int maps), or a negative minimum_score; return `None` on malformed input so the caller can reply with a schema description
    - Implement `user_config_to_json` / `user_config_from_json` for full-config storage round-trips
    - _Requirements: 1.5, 3.7, 3.8_

  - [~] 1.3 Write property test for scoring config JSON round-trip serialization
    - **Property 9 (serialization basis): Scoring set round-trip**
    - Generate arbitrary schema-valid `ScoringConfig` objects, serialize to JSON and back, assert equality; generate malformed JSON and assert `scoring_from_json` returns `None`
    - **Validates: Requirements 3.7, 3.8**

- [ ] 2. Extend the database schema with multi-user tables
  - [-] 2.1 Add multi-user tables to `database/database.py` `initialize_database()`
    - Add `CREATE TABLE IF NOT EXISTS` for `users`, `user_config`, `user_seen_jobs`, `allowlist`, `invite_codes`, and `bot_meta` exactly as specified in the design schema, alongside the existing `jobs` table
    - Use the documented defaults: empty JSON arrays for keyword/location fields, `'exclude'` for experience_filter_mode, and the empty-scoring JSON default for the `scoring` column
    - Keep `insert_job` and `job_exists` unchanged for the `jobs` table
    - _Requirements: 10.1, 10.2, 1.1_

  - [~] 2.2 Write property test for jobs table URL uniqueness and persistence
    - **Property 23 (jobs portion): Persistence round-trip**
    - Insert arbitrary scraped jobs and assert duplicate URLs are not re-inserted (URL UNIQUE), and that `job_exists` reflects what was inserted
    - **Validates: Requirements 10.2, 1.1**

- [ ] 3. Implement the user store CRUD layer
  - [~] 3.1 Implement `database/user_store.py` with full CRUD for users, config, seen jobs, allowlist, invite codes, and the bot update offset
    - `create_user(chat_id, is_admin=False)` inserts a `users` row and a default `user_config` row (empty keyword lists, `'exclude'` mode, empty scoring) — Requirements 1.5
    - `user_exists`, `get_all_users` (returns `[{chat_id, is_admin}]`), `is_admin`, `get_user_config` (returns `UserConfig | None`, deserializing JSON columns), `set_user_config` (full replace, serializing via the model) — Requirements 6.1, 8.2
    - `add_seen_job`, `is_seen_by_user` (composite-keyed on chat_id + url) — Requirements 6.1, 6.2, 6.3
    - `add_to_allowlist`, `is_in_allowlist` — Requirement 1.1, 2.1
    - `create_invite_code` (unique, stored with valid=1), `is_valid_invite_code`, `revoke_invite_code` (sets valid=0) — Requirements 1.1, 2.2, 2.3
    - `get_last_update_offset` (default 0) and `set_last_update_offset` backed by `bot_meta` — Requirement 9.2
    - _Requirements: 1.1, 1.5, 2.1, 2.2, 2.3, 6.1, 9.2_

  - [~] 3.2 Write property tests for persistence round-trip
    - **Property 23: Persistence round-trip**
    - For arbitrary users, configs, seen-job URLs, allowlist entries, and invite codes: write them, read them back, and assert equal values; verify invite-code validity flips after revocation
    - **Validates: Requirements 10.1, 1.1**

- [ ] 4. Implement per-user job filtering
  - [~] 4.1 Implement `matches_for_user(job, config)` in `filters/job_filter.py`
    - Define `WILDCARD = "*"` and implement `matches_for_user` as the AND of include, exclude, location, and experience predicates over a `UserConfig`
    - `_include_passes`: empty list → match nothing; otherwise pass iff any keyword is a case-insensitive substring of the title — Requirements 4.2, 4.3
    - `_excluded`: reject iff any exclude keyword is a case-insensitive substring of the title; empty list excludes nothing — Requirement 4.4
    - `_location_passes`: empty or contains `"*"` → skip (pass all); otherwise pass iff any location keyword is a case-insensitive substring of the job location — Requirements 4.5, 4.6
    - `_experience_passes`: empty or contains `"*"` → skip; in `include` mode pass iff any keyword hits the title; in `exclude` mode reject iff any keyword hits the title — Requirements 4.7, 4.8, 4.9
    - Retain the legacy `matches(job)` for compatibility/tests
    - _Requirements: 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9_

  - [~] 4.2 Write property test for include keywords filter
    - **Property 10: Include keywords filter**
    - For any job and any include-keyword list, the job passes iff at least one keyword is a case-insensitive substring of the title; an empty list passes no job
    - **Validates: Requirements 4.2, 4.3**

  - [~] 4.3 Write property test for exclude keywords filter
    - **Property 11: Exclude keywords filter**
    - For any job and any exclude-keyword list, the job is rejected iff at least one exclude keyword is a case-insensitive substring of the title; an empty list excludes no job
    - **Validates: Requirements 4.4**

  - [~] 4.4 Write property test for location filter with wildcard
    - **Property 12: Location filter with wildcard**
    - The location filter passes all jobs when the list is empty or contains `"*"`; otherwise it passes iff at least one location keyword is a case-insensitive substring of the job location
    - **Validates: Requirements 4.5, 4.6**

  - [~] 4.5 Write property test for experience filter with mode and wildcard
    - **Property 13: Experience filter with mode and wildcard**
    - The experience filter is skipped (passes) when the list is empty or contains `"*"`; otherwise include-mode passes iff a keyword hits the title and exclude-mode rejects iff a keyword hits the title
    - **Validates: Requirements 4.7, 4.8, 4.9**

- [ ] 5. Implement per-user scoring
  - [~] 5.1 Modify `ranking/scorer.py` to extract hardcoded weights and add per-user scoring
    - Extract the existing hardcoded title/location score maps into named module constants `DEFAULT_TITLE_WEIGHTS` and `DEFAULT_LOCATION_WEIGHTS` (reused by migration)
    - Add `calculate_score_for_user(job, scoring)` returning the sum of every `title_weights` entry whose keyword is a case-insensitive substring of the title plus every `location_weights` entry whose keyword is a case-insensitive substring of the location; both maps empty → score zero
    - Keep the legacy `calculate_score(job)` for compatibility/tests
    - _Requirements: 5.1, 5.2, 5.3, 11.3_

  - [~] 5.2 Write property test for score computation
    - **Property 14: Score computation**
    - For any job and scoring config, the computed score equals the sum of matching title and location weights; when both maps are empty, the score is zero for every job
    - **Validates: Requirements 5.2, 5.3**

- [~] 6. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 7. Integrate the Telegram Bot API
  - [-] 7.1 Modify `notifier/telegram_bot.py` to support multiple recipients and command retrieval
    - Generalize `send_message(chat_id, message)` to take an explicit `chat_id` parameter and return a `bool` (True on Telegram `ok`, False on any failure, with errors logged) — Requirements 7.1, 7.3
    - Add `get_updates(offset=None)` calling the getUpdates endpoint with a short timeout and the supplied offset; return `resp.json()["result"]` — Requirement 9.1
    - Add `notify_user(chat_id, job, score)` that formats the notification (company, title, location, score, source, link) and delegates to `send_message`, returning its bool — Requirements 7.1, 7.2
    - Read `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID` from env; `TELEGRAM_CHAT_ID` is used only as the admin identity
    - _Requirements: 7.1, 7.2, 7.3, 9.1_

  - [~] 7.2 Write property test for notification routing and content
    - **Property 16: Notification routing and content**
    - With a stubbed Telegram send, for any user and any sent job, the message is addressed to that user's chat ID and contains the company, title, location, computed score, source, and link
    - **Validates: Requirements 7.1, 7.2**

- [ ] 8. Implement admin migration
  - [~] 8.1 Implement `database/migration.py` with `migrate_admin_if_absent()`
    - Read `TELEGRAM_CHAT_ID`; if absent, return; if a user already exists for that chat_id, return (idempotent, never overwrites)
    - Otherwise `create_user(admin_chat_id, is_admin=True)` and seed the admin's `UserConfig` from `config/preferences.json` (include, exclude, experience keywords, locations) with experience filter mode `"exclude"`, and scoring from `DEFAULT_TITLE_WEIGHTS` / `DEFAULT_LOCATION_WEIGHTS` with `minimum_score = 10`
    - _Requirements: 11.1, 11.2, 11.3, 11.4_

  - [~] 8.2 Write property test for migration idempotence and seeding
    - **Property 24: Migration idempotence and seeding**
    - When no admin exists, migration creates exactly one admin user with the Admin Chat ID, config seeded from `config/preferences.json` (mode `"exclude"`), and scoring equal to the hardcoded weights with minimum score 10; running migration again creates no duplicate and does not overwrite an existing admin
    - **Validates: Requirements 11.1, 11.2, 11.3**

- [ ] 9. Implement bot command handlers
  - [~] 9.1 Implement `bot/command_handlers.py` dispatch, authorization helpers, and the `/register` handler
    - Implement `handle(chat_id, text)` that parses the command name and args, looks up the handler in a `COMMANDS` map, and returns `HELP_TEXT` for non-slash or unknown commands
    - Add authorization helpers: `require_registered(chat_id)` (reject with a registration-required reply for unregistered senders of any command other than `/register`) and `require_admin(chat_id)`
    - Implement `/register [code]`: create a user iff the chat_id is in the allowlist OR a valid invite code is supplied; reject with an error reply otherwise; reply "already registered" if a user exists; set `is_admin` when the chat_id equals the Admin Chat ID; initialize default config on creation
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6, 12.1_

  - [~] 9.2 Write property test for registration admission and idempotence
    - **Property 1: Registration admission and idempotence**
    - `/register` creates a user iff the chat_id is in the allowlist or a valid invite code is supplied; an unadmitted chat_id creates no record and yields an error; an already-registered chat_id creates no additional record
    - **Validates: Requirements 1.2, 1.3, 1.4**

  - [~] 9.3 Write property test for default config and admin flag on creation
    - **Property 2: Default config and admin flag on creation**
    - A newly created non-admin user has the default config (empty keyword lists, `"exclude"` mode, empty weights, minimum score zero); a `/register` whose chat_id equals the Admin Chat ID creates an admin-marked record
    - **Validates: Requirements 1.5, 1.6**

  - [~] 9.4 Implement admin management command handlers `/allow`, `/invite`, `/revoke`
    - `/allow <chat_id>` requires admin; adds the target chat_id to the allowlist
    - `/invite` requires admin; generates a unique invite code, stores it as valid, and returns it to the admin
    - `/revoke <code>` requires admin; marks the supplied code invalid
    - All three reject non-admin senders with an admin-required reply and make no state change
    - _Requirements: 2.1, 2.2, 2.3, 2.4_

  - [~] 9.5 Write property test for admin allowlist command
    - **Property 3: Admin allowlist command**
    - For any admin and target chat_id, `/allow <chat_id>` adds the target to the allowlist
    - **Validates: Requirements 2.1**

  - [~] 9.6 Write property test for invite code generation
    - **Property 4: Invite code generation**
    - Each `/invite` produces a valid, stored code, and codes across any number of calls are pairwise distinct
    - **Validates: Requirements 2.2**

  - [~] 9.7 Write property test for invite revocation
    - **Property 5: Invite revocation**
    - `/revoke <code>` marks a valid code invalid, and an invalidated code can no longer register a new user
    - **Validates: Requirements 2.3**

  - [~] 9.8 Write property test for admin command authorization
    - **Property 6: Admin command authorization**
    - For any non-admin chat_id, `/allow`, `/invite`, and `/revoke` are rejected and produce no change to the allowlist or invite codes
    - **Validates: Requirements 2.4**

  - [~] 9.9 Implement per-user configuration command handlers with CSV parsing, scoring validation, and edge-case handling
    - `/setkeywords`, `/setexclude`, `/setlocations`, `/setexperience <csv>`: split on commas, strip whitespace, drop empty entries, replace the corresponding field; reject empty/malformed args with the command's USAGE string and no state change — Requirements 3.1, 3.2, 3.3, 3.4, 12.3
    - `/setexperiencefilter <mode>`: set the mode iff it is `include` or `exclude`; otherwise reject and reply with the valid values — Requirements 3.5, 3.6
    - `/setscoring <json>`: validate via `scoring_from_json`; on success replace the scoring config, on failure reject and reply with the expected schema description — Requirements 3.7, 3.8
    - `/viewconfig`: reply with a text listing include/exclude/locations/experience keywords, experience filter mode, and the scoring config — Requirement 3.9
    - Apply the unregistered-command rejection and unknown-command HELP_TEXT consistently across all config commands — Requirements 12.1, 12.2, 12.3
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 12.1, 12.2, 12.3_

  - [~] 9.10 Write property test for config list round-trip via viewconfig
    - **Property 7: Config list round-trip via viewconfig**
    - After `/setkeywords`, `/setexclude`, `/setlocations`, or `/setexperience`, the stored field equals the supplied list and the `/viewconfig` reply contains that list
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.9**

  - [~] 9.11 Write property test for experience filter mode set and reject
    - **Property 8: Experience filter mode set and reject**
    - `/setexperiencefilter` sets the mode to the supplied value when it is `include` or `exclude`; for any other value the command is rejected, the mode is unchanged, and the reply lists the valid values
    - **Validates: Requirements 3.5, 3.6**

  - [~] 9.12 Write property test for scoring set round-trip and schema rejection
    - **Property 9: Scoring set round-trip and schema rejection**
    - For any schema-valid scoring object, `/setscoring` replaces the config and reading it back returns an equal object; for any malformed payload, the command is rejected, scoring is unchanged, and the reply describes the expected schema
    - **Validates: Requirements 3.7, 3.8**

  - [~] 9.13 Write property test for unregistered config command rejection
    - **Property 25: Unregistered config command rejection**
    - For any unregistered chat_id and any config command other than `/register`, the command is rejected with a registration-required reply and produces no change to any stored state
    - **Validates: Requirements 12.1**

  - [~] 9.14 Write property test for unknown command help
    - **Property 26: Unknown command help**
    - For any registered chat_id and any unknown command, the reply contains the list of available commands
    - **Validates: Requirements 12.2**

  - [~] 9.15 Write property test for malformed argument rejection
    - **Property 27: Malformed argument rejection**
    - For any registered chat_id and any config command with empty or malformed arguments, the command is rejected with that command's expected usage and produces no change to the user's configuration
    - **Validates: Requirements 12.3**

- [ ] 10. Implement the bot command router
  - [~] 10.1 Implement `bot/command_router.py` with `process_pending_commands()`
    - Read the last offset from the store, call `get_updates(offset)`, and on retrieval failure log and return so monitoring still proceeds — Requirement 9.3
    - For each update, extract chat_id and text, dispatch to `handlers.handle`, send the reply to the sender, and track the maximum update_id
    - After processing, advance the stored offset to `max_update_id + 1` so processed commands are not retrieved again — Requirement 9.2
    - Wrap each command in try/except so a handler failure logs and replies with a generic error without aborting the loop
    - _Requirements: 9.1, 9.2, 9.3_

  - [~] 10.2 Write property test for command acknowledgment
    - **Property 21: Command acknowledgment**
    - For any command update processed during a run, the bot's update offset is advanced past it so the update is not returned on a subsequent run's command retrieval
    - **Validates: Requirements 9.2**

  - [~] 10.3 Write property test for command retrieval failure isolation
    - **Property 22: Command retrieval failure isolation**
    - When retrieving pending commands fails, the failure is logged and job monitoring still executes and completes
    - **Validates: Requirements 9.3**

- [ ] 11. Implement the run coordinator and orchestration
  - [~] 11.1 Implement `orchestrator/run_coordinator.py` with `run_scheduled_run()` and `_evaluate_user()`
    - Define `PER_RUN_MESSAGE_CAP = 50`
    - `run_scheduled_run()`: `migrate_admin_if_absent()` → `process_pending_commands()` → `fetch_all_jobs()` (scrape once) → insert every job into the `jobs` table → for each user in `get_all_users()`, call `_evaluate_user(user, jobs)` wrapped in try/except so one user's failure is logged and the run continues
    - `_evaluate_user()`: load config, then for each job apply `matches_for_user`, `calculate_score_for_user`, the minimum-score gate, the per-user seen-jobs dedup, the non-admin per-run cap (break and log when reached), and `notify_user`; record a seen job only after a successful send
    - _Requirements: 5.4, 6.2, 6.3, 7.3, 8.1, 8.2, 8.3, 8.4, 9.1, 11.1_

  - [~] 11.2 Write property test for send decision and dedup idempotence
    - **Property 15: Send decision and dedup idempotence**
    - A job that passes the filter is sent iff its score is at least the minimum and its URL is unseen; after a successful send the URL is recorded as seen; sending the same job to the same user a second time produces no further notification
    - **Validates: Requirements 5.4, 6.1, 6.2, 6.3**

  - [~] 11.3 Write property test for send failure isolation
    - **Property 17: Send failure isolation**
    - In a run where sending a notification to one user fails, all other users are still processed and the run completes without aborting
    - **Validates: Requirements 7.3**

  - [~] 11.4 Write property test for user independence
    - **Property 18: User independence**
    - Each user's matched jobs depend only on that user's config and the scraped jobs; changing one user's config does not change another user's matches, and every scraped job is evaluated for every user
    - **Validates: Requirements 8.1, 8.2**

  - [~] 11.5 Write property test for per-run message cap
    - **Property 19: Per-run message cap**
    - Each non-admin user receives at most 50 notifications (and reaching the cap is logged), while the admin receives every qualifying job regardless of the cap
    - **Validates: Requirements 8.3, 8.4**

  - [~] 11.6 Write property test for command-before-monitor ordering
    - **Property 20: Command-before-monitor ordering**
    - Commands retrieved at the start of a run take effect in that same run's notifications
    - **Validates: Requirements 9.1**

  - [~] 11.7 Write integration test for a representative scheduled run end-to-end
    - With a stubbed scraper and a stubbed Telegram, run `run_scheduled_run()` for a mix of admin and non-admin users and assert routing, cap, dedup, and failure-isolation behavior in a single end-to-end flow
    - **Validates: Requirements 7.1, 7.2, 7.3, 8.1, 8.2, 8.3, 8.4, 9.1**

- [ ] 12. Wire up main.py
  - [~] 12.1 Modify `main.py` to invoke the run coordinator
    - Replace the inline `process_job` loop with a call to `orchestrator.run_coordinator.run_scheduled_run()`
    - Keep the `initialize_database()` call so the schema (including the new tables) is created first, and keep the start/finish log lines
    - _Requirements: 8.1, 9.1, 10.1, 11.1_

- [~] 13. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster MVP. The model implements all non-`*` sub-tasks and skips all `*` sub-tasks.
- Each task references specific requirement clauses (e.g., Req 4.2) for traceability from acceptance criteria to implementation.
- Checkpoints (tasks 6 and 13) ensure incremental validation; run the full test suite at each checkpoint.
- Property-based tests (using Hypothesis, ≥100 iterations) target the pure logic: filtering predicates, scoring, dedup/idempotence, command authorization, registration admission, config round-trips, persistence, migration idempotence, the per-run cap, and send-failure isolation. The Telegram API and SQLite are stubbed/mocked so tests stay fast.
- Unit/integration tests cover command reply formatting and one end-to-end scheduled run with stubs.
- **Requirements 10.3 and 10.4** concern the GitHub Actions workflow YAML (`job-monitor.yml`) and need no code change — the existing restore/commit of `storage/jobs.db` and the `TELEGRAM_TOKEN`/`TELEGRAM_CHAT_ID` env vars already satisfy them. They are validated by smoke checks, not property-based tests.
- The implementation language is **Python 3.11**, matching the existing codebase; the design's code examples are in Python.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "2.1", "7.1"] },
    { "id": 1, "tasks": ["1.3", "2.2", "3.1", "4.1", "5.1", "7.2"] },
    { "id": 2, "tasks": ["3.2", "4.2", "5.2", "8.1", "9.1"] },
    { "id": 3, "tasks": ["8.2", "4.3", "9.2", "9.4", "10.1"] },
    { "id": 4, "tasks": ["4.4", "9.3", "10.2", "11.1"] },
    { "id": 5, "tasks": ["4.5", "9.5", "10.3", "11.2", "12.1"] },
    { "id": 6, "tasks": ["9.6", "11.3"] },
    { "id": 7, "tasks": ["9.7", "11.4"] },
    { "id": 8, "tasks": ["9.8", "11.5"] },
    { "id": 9, "tasks": ["9.9", "11.6"] },
    { "id": 10, "tasks": ["9.10", "11.7"] },
    { "id": 11, "tasks": ["9.11"] },
    { "id": 12, "tasks": ["9.12"] },
    { "id": 13, "tasks": ["9.13"] },
    { "id": 14, "tasks": ["9.14"] },
    { "id": 15, "tasks": ["9.15"] }
  ]
}
```
