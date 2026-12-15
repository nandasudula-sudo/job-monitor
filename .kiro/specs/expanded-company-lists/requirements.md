# Requirements Document

## Introduction

This document covers the expanded company lists feature for the job-monitor system. The feature populates the Ashby, Greenhouse, and Lever scraper configuration files with hundreds of tech companies sourced from public datasets, and fully integrates the Lever scraper into the source manager so that all three platforms are scraped in a unified pipeline. The existing filter system (keywords, titles, locations) is applied uniformly to jobs collected from all three sources.

## Glossary

- **Job Monitor**: The overall system that collects, filters, and presents job postings from multiple hiring platforms.
- **Source Manager**: The `scrapers/source_manager.py` module responsible for iterating over enabled sources and aggregating job results.
- **Scraper**: A per-platform module (`ashby.py`, `greenhouse.py`, `lever.py`) that fetches raw job postings for a configured list of companies.
- **Company List**: A JSON configuration file (`{platform}_companies.json`) that enumerates the company identifiers to be scraped for a given platform.
- **Sources Registry**: The `config/sources.json` file that lists the active scraping sources.
- **Filter**: The logic in `filters/job_filter.py` that evaluates each job posting against include keywords, exclude keywords, experience-level keywords, and location preferences defined in `config/preferences.json`.
- **Job Posting**: A single job record produced by a scraper, containing at minimum a company name, title, location, URL, and source identifier.
- **Platform Identifier**: The lowercase string key used by a hiring platform's public API to address a specific company's job board (e.g., `"stripe"` for Greenhouse, `"openai"` for Ashby, `"palantir"` for Lever).

---

## Requirements

### Requirement 1 — Ashby Company Coverage

**User Story:** As a job seeker, I want the Ashby scraper to query a broad set of tech companies, so that I receive job postings from companies that use the Ashby hiring platform.

#### Acceptance Criteria

1. THE Job Monitor SHALL include an `ashby_companies.json` configuration file at `config/ashby_companies.json` that contains a `companies` array of Platform Identifiers.
2. THE `ashby_companies.json` file SHALL contain at least 50 Platform Identifiers drawn from publicly known tech companies that host their job boards on Ashby.
3. WHEN the Ashby Scraper's `fetch_jobs` function is called, THE Ashby Scraper SHALL load the company list exclusively from `config/ashby_companies.json`.
4. WHEN the Ashby Scraper processes a Platform Identifier, THE Ashby Scraper SHALL issue a GraphQL request to `https://jobs.ashbyhq.com/api/non-user-graphql` using that identifier as the `organizationHostedJobsPageName`.
5. IF the Ashby API returns a non-200 HTTP status for a company, THEN THE Ashby Scraper SHALL skip that company and continue processing the remaining companies in the list.

---

### Requirement 2 — Greenhouse Company Coverage

**User Story:** As a job seeker, I want the Greenhouse scraper to query a broad set of tech companies, so that I receive job postings from companies that use the Greenhouse hiring platform.

#### Acceptance Criteria

1. THE Job Monitor SHALL include a `greenhouse_companies.json` configuration file at `config/greenhouse_companies.json` that contains a `companies` array of Platform Identifiers.
2. THE `greenhouse_companies.json` file SHALL contain at least 100 Platform Identifiers drawn from publicly known tech companies that host their job boards on Greenhouse.
3. WHEN the Greenhouse Scraper's `fetch_jobs` function is called, THE Greenhouse Scraper SHALL load the company list exclusively from `config/greenhouse_companies.json`.
4. WHEN the Greenhouse Scraper processes a Platform Identifier, THE Greenhouse Scraper SHALL issue a GET request to `https://boards-api.greenhouse.io/v1/boards/{identifier}/jobs`.
5. IF the Greenhouse API returns a non-200 HTTP status for a company, THEN THE Greenhouse Scraper SHALL skip that company and continue processing the remaining companies in the list.

---

### Requirement 3 — Lever Company Coverage

**User Story:** As a job seeker, I want the Lever scraper to query a broad set of tech companies, so that I receive job postings from companies that use the Lever hiring platform.

#### Acceptance Criteria

1. THE Job Monitor SHALL include a `lever_companies.json` configuration file at `config/lever_companies.json` that contains a `companies` array of Platform Identifiers.
2. THE `lever_companies.json` file SHALL contain at least 80 Platform Identifiers drawn from publicly known tech companies that host their job boards on Lever.
3. WHEN the Lever Scraper's `fetch_jobs` function is called, THE Lever Scraper SHALL load the company list exclusively from `config/lever_companies.json`.
4. WHEN the Lever Scraper processes a Platform Identifier, THE Lever Scraper SHALL issue a GET request to `https://api.lever.co/v0/postings/{identifier}?mode=json`.
5. IF the Lever API returns a non-200 HTTP status for a company, THEN THE Lever Scraper SHALL skip that company and continue processing the remaining companies in the list.

---

### Requirement 4 — Lever Integration in Source Manager

**User Story:** As a job seeker, I want the Lever source to participate in the unified job collection pipeline, so that Lever postings are aggregated alongside Ashby and Greenhouse postings.

#### Acceptance Criteria

1. THE Sources Registry (`config/sources.json`) SHALL include `"lever"` as an entry in the `sources` array alongside `"ashby"` and `"greenhouse"`.
2. THE Source Manager SHALL register `"lever"` as a valid source key mapped to the Lever Scraper's `fetch_jobs` function.
3. WHEN the Source Manager's `fetch_all_jobs` function is called, THE Source Manager SHALL invoke the Lever Scraper if and only if `"lever"` is present in the `sources` array of the Sources Registry.
4. WHEN the Lever Scraper raises an exception during job collection, THE Source Manager SHALL log the error and continue collecting jobs from the remaining sources.
5. IF an entry in the `sources` array does not match any registered source key, THEN THE Source Manager SHALL log a warning for that entry and continue processing the remaining sources.

---

### Requirement 5 — Uniform Job Posting Structure Across Sources

**User Story:** As a job seeker, I want jobs from all three platforms to share a consistent data structure, so that the filter and downstream components can process them without platform-specific logic.

#### Acceptance Criteria

1. WHEN any Scraper creates a Job Posting, THE Scraper SHALL populate the `company`, `title`, `location`, `url`, and `source` fields using the `create_job` model factory.
2. WHEN the Ashby Scraper creates a Job Posting, THE Ashby Scraper SHALL set the `source` field to the string `"ashby"`.
3. WHEN the Greenhouse Scraper creates a Job Posting, THE Greenhouse Scraper SHALL set the `source` field to the string `"greenhouse"`.
4. WHEN the Lever Scraper creates a Job Posting, THE Lever Scraper SHALL set the `source` field to the string `"lever"`.
5. WHEN the Lever Scraper creates a Job Posting, THE Lever Scraper SHALL set the `url` field to the value of the `hostedUrl` field returned by the Lever API.

---

### Requirement 6 — Filter Applied Uniformly to All Sources

**User Story:** As a job seeker, I want the existing keyword and location filters to apply to every job collected, regardless of which platform it came from, so that I only see relevant postings.

#### Acceptance Criteria

1. WHEN the Filter evaluates a Job Posting, THE Filter SHALL load inclusion keywords, exclusion keywords, experience-level keywords, and location preferences from `config/preferences.json`.
2. WHEN the Filter evaluates a Job Posting, THE Filter SHALL perform a case-insensitive substring match of the job title against each keyword in `include_keywords`; THE Filter SHALL pass the posting only if at least one keyword matches.
3. WHEN the Filter evaluates a Job Posting, THE Filter SHALL perform a case-insensitive substring match of the job title against each keyword in `exclude_keywords`; THE Filter SHALL reject the posting if any keyword matches.
4. WHEN the Filter evaluates a Job Posting, THE Filter SHALL perform a case-insensitive substring match of the job title against each keyword in `experience_keywords`; THE Filter SHALL reject the posting if any keyword matches.
5. WHEN the Filter evaluates a Job Posting, THE Filter SHALL perform a case-insensitive substring match of the job location against each entry in `locations`; THE Filter SHALL pass the posting only if at least one location entry matches.
6. THE Filter SHALL apply the same evaluation logic to Job Postings regardless of the value of the `source` field.

---

### Requirement 7 — Resilient Per-Company Error Handling

**User Story:** As a job seeker, I want scraping failures for individual companies to be isolated, so that a single unavailable company does not interrupt the collection of jobs from other companies or platforms.

#### Acceptance Criteria

1. WHEN a Scraper encounters a network exception while fetching jobs for a specific company, THE Scraper SHALL catch the exception, log or print an error message identifying the company, and return an empty list for that company.
2. WHEN a Scraper receives a non-200 HTTP response for a specific company, THE Scraper SHALL return an empty list for that company without raising an exception.
3. WHILE a Scraper is iterating over its company list, THE Scraper SHALL continue processing subsequent companies after any per-company failure.
4. WHEN the Source Manager encounters an exception raised by any Scraper, THE Source Manager SHALL log the error identifying the source and continue invoking the remaining sources.
