# Requirements Document

## Introduction

This document covers the Phase 1 multi-user support feature for the job-monitor system. The feature allows the admin's friends to register with the existing Telegram bot and receive their own customized job notifications, each filtered, scored, and deduplicated against that user's personal configuration. All multi-user behavior runs inside the existing GitHub Actions cron workflow; no new hosting is introduced. A web UI (Phase 2, Cloudflare Pages) is explicitly out of scope.

The current system supports a single hardcoded recipient: one Chat ID read from the `TELEGRAM_CHAT_ID` environment variable, one global `config/preferences.json` filter, one hardcoded scoring table, and one global job dedup. This feature replaces those single-tenant mechanisms with per-user equivalents while preserving the admin's existing behavior through a one-time migration.

Bot commands are processed during each scheduled run by retrieving pending Telegram updates, so the bot requires no always-on process. Each scheduled run scrapes all jobs once, then evaluates every scraped job against each registered user's configuration and sends new matches to that user's Chat ID.

## Glossary

- **Job Monitor**: The overall system that collects, filters, scores, and notifies Telegram users about job postings, executing on the GitHub Actions cron schedule.
- **Telegram Bot**: The component that retrieves pending Telegram commands, applies configuration changes, and sends job notification messages to users via the Telegram Bot API.
- **Source Manager**: The `scrapers/source_manager.py` module that aggregates Job Postings from all enabled scrapers into a single list.
- **User**: A registered Telegram account identified by a unique Chat ID, possessing a User Configuration and a Seen Jobs record.
- **Admin**: The privileged User whose Chat ID equals the Admin Chat ID. The Admin controls registration and is exempt from the per-run message cap.
- **Admin Chat ID**: The Chat ID supplied by the `TELEGRAM_CHAT_ID` environment variable, used to identify the Admin and to seed the Admin User record during migration.
- **Chat ID**: The unique numeric Telegram identifier for a conversation to which the Telegram Bot sends messages.
- **User Configuration**: The per-user set of preferences comprising Include Keywords, Exclude Keywords, Locations, Experience Keywords, Experience Filter Mode, and Scoring Configuration.
- **Include Keywords**: A list of keywords; a Job Posting passes only when at least one keyword is a case-insensitive substring of the job title. An empty list matches no jobs.
- **Exclude Keywords**: A list of keywords; a Job Posting is rejected when any keyword is a case-insensitive substring of the job title. An empty list excludes no jobs.
- **Locations**: A list of location keywords. The location filter is optional: an empty list or a list containing the Wildcard Token matches all locations.
- **Experience Keywords**: A list of seniority-level keywords such as "senior" or "manager". The experience filter is optional: an empty list or a list containing the Wildcard Token is skipped.
- **Experience Filter Mode**: The per-user toggle with value "include" or "exclude" that determines how Experience Keywords are applied.
- **Wildcard Token**: The string `"*"`, which when present in Locations or Experience Keywords causes that filter to be skipped.
- **Scoring Configuration**: The per-user set of title keyword weights, location keyword weights, and a Minimum Score used to rank and gate Job Postings.
- **Minimum Score**: The non-negative integer threshold in a Scoring Configuration; a Job Posting is sent to a User only when the computed score is greater than or equal to this value.
- **Seen Jobs**: The per-user record of Job Posting URLs already sent to a given User, used to avoid re-sending the same job to that User.
- **Allowlist**: The Admin-controlled set of Chat IDs permitted to register without an Invite Code.
- **Invite Code**: A string that, when supplied with the `/register` command, grants registration to a Chat ID that is not in the Allowlist.
- **Job Posting**: A single job record produced by a scraper, containing at minimum a company name, title, location, URL, and source identifier.
- **Scheduled Run**: A single execution of the Job Monitor triggered by the GitHub Actions cron schedule, comprising command processing followed by job monitoring.

---

## Requirements

### Requirement 1 — Admin-Gated User Registration

**User Story:** As the Admin, I want to control who can register with the bot, so that only people I admit can receive job notifications.

#### Acceptance Criteria

1. THE Job Monitor SHALL maintain an Allowlist of Chat IDs and a set of Invite Codes in the SQLite database.
2. WHEN a Telegram user sends the `/register` command, THE Telegram Bot SHALL create a User record for the sender's Chat ID when the Chat ID is present in the Allowlist or the command includes a valid Invite Code.
3. IF the `/register` command is received from a Chat ID that is not in the Allowlist and the command does not include a valid Invite Code, THEN THE Telegram Bot SHALL reject the registration and send an error message to the sender's Chat ID.
4. IF the `/register` command is received from a Chat ID that already has a User record, THEN THE Telegram Bot SHALL reply that the Chat ID is already registered and create no additional record.
5. WHEN a User record is created, THE Telegram Bot SHALL initialize the User Configuration with empty Include Keywords, empty Exclude Keywords, empty Locations, empty Experience Keywords, an Experience Filter Mode of "exclude", and a Scoring Configuration with empty title weights, empty location weights, and a Minimum Score of zero.
6. WHERE the sender's Chat ID equals the Admin Chat ID, THE Telegram Bot SHALL mark the created User record as Admin.

### Requirement 2 — Admin Management Commands

**User Story:** As the Admin, I want to add allowed Chat IDs and generate Invite Codes, so that I can admit friends to the bot.

#### Acceptance Criteria

1. WHEN the Admin sends the `/allow <chat_id>` command, THE Telegram Bot SHALL add the supplied Chat ID to the Allowlist.
2. WHEN the Admin sends the `/invite` command, THE Telegram Bot SHALL generate a new Invite Code, store the Invite Code in the database, and return the Invite Code to the Admin.
3. WHEN the Admin sends the `/revoke <invite_code>` command, THE Telegram Bot SHALL mark the supplied Invite Code as invalid.
4. IF a non-Admin Chat ID sends the `/allow`, `/invite`, or `/revoke` command, THEN THE Telegram Bot SHALL reject the command and inform the sender that Admin privileges are required.

### Requirement 3 — Per-User Configuration Commands

**User Story:** As a User, I want to set my own keywords, locations, experience, and scoring, so that I receive only the jobs I care about, ranked the way I want.

#### Acceptance Criteria

1. WHEN a registered User sends the `/setkeywords <comma-separated list>` command, THE Telegram Bot SHALL replace that User's Include Keywords with the supplied list.
2. WHEN a registered User sends the `/setexclude <comma-separated list>` command, THE Telegram Bot SHALL replace that User's Exclude Keywords with the supplied list.
3. WHEN a registered User sends the `/setlocations <comma-separated list>` command, THE Telegram Bot SHALL replace that User's Locations with the supplied list.
4. WHEN a registered User sends the `/setexperience <comma-separated list>` command, THE Telegram Bot SHALL replace that User's Experience Keywords with the supplied list.
5. WHEN a registered User sends the `/setexperiencefilter <mode>` command, THE Telegram Bot SHALL set that User's Experience Filter Mode to the supplied mode when the mode is "include" or "exclude".
6. IF the `/setexperiencefilter` command supplies a value other than "include" or "exclude", THEN THE Telegram Bot SHALL reject the command and reply with the valid values.
7. WHEN a registered User sends the `/setscoring <json>` command, THE Telegram Bot SHALL replace that User's Scoring Configuration with the supplied JSON object, where the object contains a `title_weights` map of keyword to integer points, a `location_weights` map of keyword to integer points, and a `minimum_score` non-negative integer.
8. IF the `/setscoring` command supplies JSON that does not match the Scoring Configuration schema, THEN THE Telegram Bot SHALL reject the command and reply with a description of the expected schema.
9. WHEN a registered User sends the `/viewconfig` command, THE Telegram Bot SHALL reply with a text message listing that User's Include Keywords, Exclude Keywords, Locations, Experience Keywords, Experience Filter Mode, and Scoring Configuration.

### Requirement 4 — Per-User Job Filtering

**User Story:** As a User, I want each job evaluated against my own configuration, so that my filters differ from every other user's filters.

#### Acceptance Criteria

1. WHEN the Job Monitor evaluates a Job Posting for a User, THE Job Monitor SHALL apply that User's User Configuration instead of the global `config/preferences.json` file.
2. WHEN a User's Include Keywords list is non-empty, THE Job Monitor SHALL pass the Job Posting only if at least one Include Keyword is a case-insensitive substring of the job title.
3. WHILE a User's Include Keywords list is empty, THE Job Monitor SHALL match no Job Postings for that User.
4. WHEN a User's Exclude Keywords list is non-empty and any Exclude Keyword is a case-insensitive substring of the job title, THE Job Monitor SHALL reject the Job Posting.
5. WHILE a User's Locations list is empty or contains the Wildcard Token, THE Job Monitor SHALL skip the location filter and pass all locations.
6. WHILE a User's Locations list is non-empty and contains no Wildcard Token, THE Job Monitor SHALL pass the Job Posting only if at least one Location is a case-insensitive substring of the job location.
7. WHILE a User's Experience Keywords list is empty or contains the Wildcard Token, THE Job Monitor SHALL skip the experience filter.
8. WHILE a User's Experience Keywords list is non-empty, contains no Wildcard Token, and the Experience Filter Mode is "include", THE Job Monitor SHALL pass the Job Posting only if at least one Experience Keyword is a case-insensitive substring of the job title.
9. WHILE a User's Experience Keywords list is non-empty, contains no Wildcard Token, and the Experience Filter Mode is "exclude", THE Job Monitor SHALL reject the Job Posting if any Experience Keyword is a case-insensitive substring of the job title.

### Requirement 5 — Per-User Scoring and Threshold

**User Story:** As a User, I want jobs scored and gated by my own weights and threshold, so that I receive only jobs I consider relevant.

#### Acceptance Criteria

1. WHEN the Job Monitor scores a Job Posting for a User, THE Job Monitor SHALL compute the score from that User's Scoring Configuration instead of the hardcoded scoring tables.
2. THE Job Monitor SHALL compute the score as the sum of every `title_weights` entry whose keyword is a case-insensitive substring of the job title plus every `location_weights` entry whose keyword is a case-insensitive substring of the job location.
3. WHILE a User's `title_weights` and `location_weights` are both empty, THE Job Monitor SHALL compute a score of zero for every Job Posting.
4. THE Job Monitor SHALL send a Job Posting to a User only if the computed score is greater than or equal to that User's Minimum Score.

### Requirement 6 — Per-User Deduplication

**User Story:** As a User, I want each job sent to me at most once, so that I am not notified repeatedly about the same posting.

#### Acceptance Criteria

1. THE Job Monitor SHALL maintain a Seen Jobs record per User that links each User to the URLs of Job Postings already sent to that User.
2. WHEN a Job Posting matches a User's configuration and meets that User's Minimum Score, THE Job Monitor SHALL send the Job Posting to that User only if the Job Posting URL is absent from that User's Seen Jobs record.
3. WHEN the Job Monitor has sent a Job Posting to a User, THE Job Monitor SHALL insert the Job Posting URL into that User's Seen Jobs record.

### Requirement 7 — Per-User Notification

**User Story:** As a User, I want matched jobs delivered to my own Telegram chat, so that my notifications are separate from other users'.

#### Acceptance Criteria

1. WHEN the Job Monitor sends a Job Posting to a User, THE Telegram Bot SHALL send the notification message to that User's Chat ID.
2. WHEN the Telegram Bot sends a notification, THE Telegram Bot SHALL include the company, title, location, computed score, source, and link of the Job Posting in the message.
3. IF sending a notification to a User's Chat ID fails, THEN THE Job Monitor SHALL log the failure and continue processing the remaining Users without aborting the Scheduled Run.

### Requirement 8 — Multi-User Orchestration

**User Story:** As a User, I want every scheduled run to evaluate all jobs against my configuration, so that I receive my matches even when other users have different configurations.

#### Acceptance Criteria

1. WHEN a Scheduled Run begins, THE Job Monitor SHALL scrape all Job Postings once through the Source Manager and then evaluate every scraped Job Posting against each registered User.
2. THE Job Monitor SHALL evaluate the same scraped Job Postings independently for each User, so that one User's configuration does not affect another User's results.
3. THE Job Monitor SHALL send at most 50 Job Postings to a single non-Admin User per Scheduled Run, and THE Job Monitor SHALL log when this cap is reached.
4. THE Job Monitor SHALL send all matching Job Postings to the Admin regardless of the per-run message cap described in criterion 3.

### Requirement 9 — Bot Command Processing Within Scheduled Runs

**User Story:** As a User, I want my bot commands to take effect, even though the bot has no always-on process, so that my configuration changes are applied by the next scheduled run.

#### Acceptance Criteria

1. WHEN a Scheduled Run begins, THE Job Monitor SHALL retrieve pending Telegram commands and process them before performing job monitoring, so that configuration changes apply to that run's notifications.
2. WHEN the Telegram Bot has processed a command, THE Telegram Bot SHALL acknowledge the command with the Telegram Bot API so that the command is not retrieved again on subsequent Scheduled Runs.
3. IF retrieving pending Telegram commands fails, THEN THE Job Monitor SHALL log the failure and proceed with job monitoring.

### Requirement 10 — Persistence and Schema in GitHub Actions

**User Story:** As the Admin, I want all per-user state to persist across scheduled runs, so that registrations and configurations survive between cron executions.

#### Acceptance Criteria

1. THE Job Monitor SHALL store User records, User Configurations, Seen Jobs records, the Allowlist, and Invite Codes in the same SQLite database file (`storage/jobs.db`) as the existing `jobs` table.
2. THE Job Monitor SHALL retain the existing `jobs` table and continue inserting discovered Job Postings into it.
3. THE existing GitHub Actions workflow SHALL restore `storage/jobs.db` before the run and commit `storage/jobs.db` after the run, persisting all per-user state across Scheduled Runs without structural changes to the workflow.
4. THE GitHub Actions workflow SHALL continue to supply the `TELEGRAM_TOKEN` environment variable for Telegram Bot API authentication and the `TELEGRAM_CHAT_ID` environment variable as the Admin Chat ID.

### Requirement 11 — Backward Compatibility and Admin Migration

**User Story:** As the Admin, I want my existing single-user notifications to keep working after the upgrade, so that the multi-user change does not break my current setup.

#### Acceptance Criteria

1. WHERE no Admin User record exists, THE Job Monitor SHALL create an Admin User record using the Admin Chat ID from the `TELEGRAM_CHAT_ID` environment variable.
2. WHEN the Admin User record is first created, THE Job Monitor SHALL seed the Admin's User Configuration from the current `config/preferences.json` Include Keywords, Exclude Keywords, Experience Keywords, and Locations, with the Experience Filter Mode set to "exclude".
3. WHEN the Admin User record is first created, THE Job Monitor SHALL seed the Admin's Scoring Configuration with the current hardcoded title weights and location weights and a Minimum Score of 10.
4. THE Job Monitor SHALL allow the Admin to modify the Admin's User Configuration through the same commands available to any other User.

### Requirement 12 — Unauthorized and Malformed Command Handling

**User Story:** As the Admin, I want invalid or unauthorized commands handled gracefully, so that the bot remains usable and secure.

#### Acceptance Criteria

1. IF an unregistered Chat ID sends a configuration command other than `/register`, THEN THE Telegram Bot SHALL reject the command and inform the sender that registration is required.
2. IF the Telegram Bot receives an unknown command from a registered Chat ID, THEN THE Telegram Bot SHALL reply with the list of available commands.
3. IF a configuration command supplies an empty or malformed argument list, THEN THE Telegram Bot SHALL reject the command and reply with the expected usage for that command.
