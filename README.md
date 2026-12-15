# Job Monitor

Automated job-monitoring tool that scrapes company career boards (Greenhouse, Lever, Ashby), filters and scores job postings, and sends Telegram alerts to a configured chat (`TELEGRAM_CHAT_ID`).

## What It Currently Does
- **Scrapes** job postings from configured company lists across Greenhouse, Lever, and Ashby.
- **Filters & Scores** jobs based on keywords, locations, and experience rules.
- **Deduplicates** postings in SQLite (`storage/jobs.db`) so you aren't alerted twice for the same job.
- **Notifies** you via Telegram when a matching job is found.
