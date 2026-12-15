# Job Monitor

Automated job-monitoring tool that scrapes company career boards (e.g., Greenhouse, Lever, Ashby), filters and scores job postings, and sends alerts via Telegram.

## Current Work in Progress (Multi-User Support)

The project is currently being upgraded from a single-user alert script into a **multi-user Telegram bot** where each user can manage their own filters, scoring preferences, and seen-job history, gated by an allowlist and invite codes.

### What Has Been Implemented So Far
- **Database Schema (`database/database.py`)**: Added multi-user tables (`users`, `user_config`, `user_seen_jobs`, `allowlist`, `invite_codes`, `bot_meta`) with foreign-key enforcement.
- **User Config Model (`models/user_config.py`)**: Added the `UserConfig` data model for per-user keywords, locations, experience filter mode, and scoring weights.
- **Telegram Notifier (`notifier/telegram_bot.py`)**: Updated `send_message(chat_id, message)` to target any user, added `get_updates()` for polling incoming bot commands, and added `notify_user()` for formatted per-user job alerts.
- **Orchestrator (`orchestrator/job_processor.py`)**: Updated to pass `ADMIN_CHAT_ID` to the new `send_message` signature.
- **Tests (`tests/conftest.py`, `tests/test_telegram.py`)**: Added pytest fixtures and guarded the manual Telegram smoke script under `if __name__ == "__main__":`.
- **Specs (`.kiro/specs/`)**: Requirements, design, and task breakdown for `multi-user-custom-ui` and `expanded-company-lists`.

### Remaining Work
- Implement Telegram bot command handlers in `bot/` (onboarding, invite codes, per-user filter/scoring configuration).
- Wire per-user job matching, scoring, and seen-job tracking into the orchestrator.
- Add automated unit/integration tests for the multi-user flow.
