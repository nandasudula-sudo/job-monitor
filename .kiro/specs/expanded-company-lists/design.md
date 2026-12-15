# Design Document

## Introduction

This document describes the implementation design for the expanded company lists feature in the job-monitor system. The feature expands the Ashby, Greenhouse, and Lever company configuration files with hundreds of tech companies, fixes the Lever scraper to load from `lever_companies.json`, and integrates the Lever source into the unified aggregation pipeline in `source_manager.py`. All existing filter logic remains unchanged and applies uniformly to jobs from all three platforms.

---

## Architecture

### Component Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        Source Manager                           │
│                    (scrapers/source_manager.py)                 │
│                                                                 │
│  • Reads config/sources.json                                   │
│  • Iterates over ["ashby", "greenhouse", "lever"]              │
│  • Invokes each scraper's fetch_jobs() via SOURCE_MAPPING      │
│  • Aggregates results + logs errors per source                 │
└────────────┬────────────────┬────────────────┬─────────────────┘
             │                │                │
             ▼                ▼                ▼
      ┌─────────────┐   ┌──────────────┐   ┌──────────────┐
      │   Ashby     │   │  Greenhouse  │   │    Lever     │
      │  Scraper    │   │   Scraper    │   │   Scraper    │
      └──────┬──────┘   └──────┬───────┘   └──────┬───────┘
             │                 │                   │
             ▼                 ▼                   ▼
      ┌─────────────┐   ┌──────────────┐   ┌──────────────┐
      │ ashby_      │   │ greenhouse_  │   │ lever_       │
      │ companies   │   │ companies    │   │ companies    │
      │   .json     │   │   .json      │   │   .json      │
      └─────────────┘   └──────────────┘   └──────────────┘
             │                 │                   │
             └─────────────────┴───────────────────┘
                               │
                               ▼
                     ┌──────────────────────┐
                     │  Unified Job Stream  │
                     │  (List[JobPosting])  │
                     └──────────┬───────────┘
                                │
                                ▼
                     ┌──────────────────────┐
                     │   Filter Pipeline    │
                     │  (filters/job_filter)│
                     └──────────────────────┘
```

### Design Rationale

1. **Centralized company lists**: Each scraper module loads its company list from a dedicated JSON file in `config/`. This decouples the company inventory from the scraping logic and allows non-code updates to the company roster.
   
2. **Uniform job model**: All scrapers use the `create_job` factory from `models/job.py`, ensuring every job posting carries the same set of fields regardless of platform.

3. **Source registry**: The `config/sources.json` file acts as a master switch. Adding or removing a platform from the pipeline is a configuration change, not a code change.

4. **Resilient iteration**: Each scraper catches per-company exceptions and returns an empty list for failed companies. The source manager catches per-source exceptions and continues with remaining sources. This isolation ensures that a single unavailable API or company does not halt the entire collection run.

5. **Reusable filter logic**: The `filters/job_filter.py` module is agnostic to the `source` field. It evaluates jobs purely on title, location, and keywords, so jobs from Ashby, Greenhouse, and Lever pass through identical filtering rules.

---

## Components

### 1. Configuration Files

#### `config/ashby_companies.json`
- **Purpose**: Stores the list of company slugs for the Ashby platform.
- **Structure**:
  ```json
  {
    "companies": ["openai", "ramp", "linear", ...]
  }
  ```
- **Minimum coverage**: 50+ companies.
- **Update strategy**: Manually curated from public datasets or company career pages known to use Ashby.

#### `config/greenhouse_companies.json`
- **Purpose**: Stores the list of company slugs for the Greenhouse platform.
- **Structure**:
  ```json
  {
    "companies": ["stripe", "airbnb", "coinbase", ...]
  }
  ```
- **Minimum coverage**: 100+ companies.
- **Update strategy**: Manually curated from public datasets or Greenhouse's company directory.

#### `config/lever_companies.json`
- **Purpose**: Stores the list of company slugs for the Lever platform.
- **Structure**:
  ```json
  {
    "companies": ["palantir", "spotify", "veeva", ...]
  }
  ```
- **Minimum coverage**: 80+ companies.
- **Update strategy**: Manually curated from public datasets or Lever's company directory.

#### `config/sources.json`
- **Purpose**: Enumerates the active scraping platforms.
- **Structure**:
  ```json
  {
    "sources": ["greenhouse", "ashby", "lever"]
  }
  ```
- **Behavior**: Each string in the `sources` array must correspond to a key in the `SOURCE_MAPPING` dictionary in `scrapers/source_manager.py`. If an entry does not match any registered scraper, a warning is logged.

---

### 2. Scraper Modules

Each scraper module follows a two-tier structure:

1. **`fetch_company_jobs(company_name: str) -> List[JobPosting]`**: Fetches jobs for a single company.
2. **`fetch_jobs() -> List[JobPosting]`**: Iterates over the company list, aggregates results.

#### `scrapers/ashby.py`

**Responsibilities**:
- Load company list from `config/ashby_companies.json`.
- For each company, issue a GraphQL POST to `https://jobs.ashbyhq.com/api/non-user-graphql`.
- Parse the `jobPostings` array from the response.
- Transform each posting into a `JobPosting` using `create_job(company, title, locationName, url="ashby://{company}/{id}", source="ashby")`.

**Error handling**:
- Catch HTTP or JSON exceptions per company; log the error and return `[]`.
- Skip companies that return non-200 status codes.

**Example GraphQL query**:
```graphql
query {
  jobBoardWithTeams(organizationHostedJobsPageName: "openai") {
    jobPostings {
      id
      title
      locationName
    }
  }
}
```

#### `scrapers/greenhouse.py`

**Responsibilities**:
- Load company list from `config/greenhouse_companies.json`.
- For each company, issue a GET request to `https://boards-api.greenhouse.io/v1/boards/{company}/jobs`.
- Parse the `jobs` array from the JSON response.
- Transform each job into a `JobPosting` using `create_job(company, title, location.name, absolute_url, source="greenhouse")`.

**Error handling**:
- Catch HTTP or JSON exceptions per company; log the error and return `[]`.
- Skip companies that return non-200 status codes.

**Example API response excerpt**:
```json
{
  "jobs": [
    {
      "title": "Software Engineer",
      "location": {"name": "San Francisco, CA"},
      "absolute_url": "https://boards.greenhouse.io/stripe/jobs/12345"
    }
  ]
}
```

#### `scrapers/lever.py`

**Responsibilities**:
- Load company list from `config/lever_companies.json`.
- For each company, issue a GET request to `https://api.lever.co/v0/postings/{company}?mode=json`.
- Parse the top-level JSON array of job postings.
- Transform each posting into a `JobPosting` using `create_job(company, text, categories.location, hostedUrl, source="lever")`.

**Error handling**:
- Catch HTTP or JSON exceptions per company; log the error and return `[]`.
- Skip companies that return non-200 status codes.

**Example API response excerpt**:
```json
[
  {
    "text": "Backend Engineer",
    "categories": {"location": "Remote"},
    "hostedUrl": "https://jobs.lever.co/palantir/abc123"
  }
]
```

**Fix required**: The current implementation already references `config/lever_companies.json`, but the design ensures that this reference is the only source of company data (no hardcoded fallbacks).

---

### 3. Source Manager

#### `scrapers/source_manager.py`

**Data flow**:
1. Load `config/sources.json` using `config.loader.load_json`.
2. Retrieve the `sources` array.
3. For each source string in the array:
   - Look up the corresponding scraper function in `SOURCE_MAPPING`.
   - If the key is not found, log a warning and continue.
   - If the key is found, invoke the scraper's `fetch_jobs()` function within a try-except block.
   - On exception, log the error identifying the source and continue.
   - On success, extend `all_jobs` with the returned list.
4. Return the aggregated list of jobs.

**`SOURCE_MAPPING` dictionary**:
```python
SOURCE_MAPPING = {
    "greenhouse": fetch_greenhouse_jobs,
    "ashby": fetch_ashby_jobs,
    "lever": fetch_lever_jobs,
}
```

**Integration change**: The `"lever"` key and its mapping to `fetch_lever_jobs` must be added to `SOURCE_MAPPING`. The `config/sources.json` file must include `"lever"` in its `sources` array.

**Logging examples**:
- Unknown source: `"Unknown source: unsupported_platform"`
- Scraper exception: `"Error while processing lever: <exception message>"`
- Success: `"Collected 42 jobs from lever"`
- Summary: `"Total jobs collected: 314"`

---

### 4. Job Model

#### `models/job.py`

**Factory function**:
```python
def create_job(company: str, title: str, location: str, url: str, source: str) -> JobPosting:
    return {
        "company": company,
        "title": title,
        "location": location,
        "url": url,
        "source": source,
        "discovered_at": datetime.utcnow().isoformat(),
    }
```

**Field semantics**:
- `company`: Platform identifier (e.g., `"openai"`, `"stripe"`, `"palantir"`).
- `title`: Job title as returned by the API.
- `location`: Location string from the API (may be empty, city name, or "Remote").
- `url`: Direct link to the job posting. For Ashby, this is a custom `ashby://` URI; for Greenhouse and Lever, this is the hosted URL.
- `source`: Platform identifier (`"ashby"`, `"greenhouse"`, `"lever"`).
- `discovered_at`: ISO 8601 timestamp of when the job was scraped.

**No changes required**: The existing `create_job` function already supports all required fields.

---

### 5. Filter Module

#### `filters/job_filter.py`

**Purpose**: Evaluates whether a job posting matches the user's preferences.

**Logic**:
1. Load `config/preferences.json` containing:
   - `include_keywords`: Titles must contain at least one of these.
   - `exclude_keywords`: Titles must not contain any of these.
   - `experience_keywords`: Titles must not contain any of these (filters out senior/staff/lead roles).
   - `locations`: Locations must contain at least one of these.
2. Perform case-insensitive substring matching on `job["title"]` and `job["location"]`.
3. Return `True` iff:
   - At least one `include_keyword` matches the title.
   - No `exclude_keyword` matches the title.
   - No `experience_keyword` matches the title.
   - At least one `location` matches the location.

**Source independence**: The filter ignores the `source` field. A job with the same title and location yields the same result regardless of whether it came from Ashby, Greenhouse, or Lever.

**No changes required**: The filter already implements this logic and is platform-agnostic.

---

## Interfaces

### Scraper Contract

Each scraper module must expose a `fetch_jobs` function with the following signature:

```python
def fetch_jobs() -> List[JobPosting]:
    """
    Fetch job postings from the platform.
    
    Returns:
        A list of job posting dictionaries created via create_job().
        Returns an empty list if no jobs are found or if all companies fail.
    
    Raises:
        Any exception raised must be caught by the source manager.
    """
```

### Configuration File Contract

Each `{platform}_companies.json` file must conform to the following schema:

```json
{
  "companies": ["string", "string", ...]
}
```

- **Type**: JSON object with a single key `"companies"`.
- **Value**: JSON array of strings, each representing a valid platform identifier.
- **Validation**: The `load_json` function from `config/loader.py` will raise a `JSONDecodeError` if the file is malformed.

### Job Posting Schema

```python
JobPosting = {
    "company": str,       # Platform identifier for the company
    "title": str,         # Job title
    "location": str,      # Location string (may be empty or "Remote")
    "url": str,           # Direct link to the job posting
    "source": str,        # One of: "ashby", "greenhouse", "lever"
    "discovered_at": str, # ISO 8601 timestamp
}
```

---

## Data Models

### Company List

- **File format**: JSON
- **Location**: `config/{platform}_companies.json`
- **Schema**:
  ```json
  {
    "companies": ["company1", "company2", ...]
  }
  ```
- **Loading**: `config.loader.load_json(path)` returns a dictionary; access `["companies"]` to retrieve the array.

### Sources Registry

- **File format**: JSON
- **Location**: `config/sources.json`
- **Schema**:
  ```json
  {
    "sources": ["source1", "source2", ...]
  }
  ```
- **Loading**: `config.loader.load_json("config/sources.json")["sources"]` returns the array of active source strings.

### Preferences

- **File format**: JSON
- **Location**: `config/preferences.json`
- **Schema**:
  ```json
  {
    "include_keywords": ["keyword1", ...],
    "exclude_keywords": ["keyword1", ...],
    "experience_keywords": ["keyword1", ...],
    "locations": ["location1", ...]
  }
  ```
- **Loading**: `config.loader.load_json("config/preferences.json")` returns the full dictionary.

---

## Error Handling

### Per-Company Resilience

Each scraper's `fetch_company_jobs` function wraps HTTP and parsing logic in a try-except block:

```python
def fetch_company_jobs(company_name):
    url = construct_url(company_name)
    try:
        response = requests.get(url, timeout=30)
        if response.status_code != 200:
            print(f"Unable to retrieve jobs for {company_name} ({response.status_code})")
            return []
        data = response.json()
        # ... parse and transform jobs ...
    except Exception as error:
        print(f"Error while processing {company_name}: {error}")
        return []
    return jobs
```

**Guarantees**:
- A single company's API failure returns an empty list, not an exception.
- Subsequent companies in the list are always processed.

### Per-Source Resilience

The source manager wraps each scraper invocation in a try-except block:

```python
for source in sources:
    if source not in SOURCE_MAPPING:
        logging.warning(f"Unknown source: {source}")
        continue
    try:
        jobs = SOURCE_MAPPING[source]()
        logging.info(f"Collected {len(jobs)} jobs from {source}")
        all_jobs.extend(jobs)
    except Exception as error:
        logging.error(f"Error while processing {source}: {error}")
```

**Guarantees**:
- A scraper exception does not halt the collection loop.
- Remaining sources are always invoked.

### Unrecognized Source Keys

If `sources.json` contains a key not present in `SOURCE_MAPPING`, the source manager logs a warning and skips that entry:

```python
if source not in SOURCE_MAPPING:
    logging.warning(f"Unknown source: {source}")
    continue
```

This prevents typos or outdated configuration from causing crashes.

---

## Implementation Tasks

### 1. Populate Company Configuration Files

**File**: `config/ashby_companies.json`
- Expand the `companies` array to at least 50 entries.
- Source companies from public datasets or Ashby's company directory.

**File**: `config/greenhouse_companies.json`
- Expand the `companies` array to at least 100 entries.
- Source companies from public datasets or Greenhouse's company directory.

**File**: `config/lever_companies.json`
- Expand the `companies` array to at least 80 entries.
- Source companies from public datasets or Lever's company directory.

**Validation**: Each file must be valid JSON and conform to the `{"companies": [...]}` schema.

---

### 2. Update `source_manager.py`

**Change**: Add `"lever"` to `SOURCE_MAPPING`.

**Before**:
```python
SOURCE_MAPPING = {
    "greenhouse": fetch_greenhouse_jobs,
    "ashby": fetch_ashby_jobs,
    "lever": fetch_lever_jobs,  # Already present in the code sample, but ensure it's here
}
```

**After**: No code change needed if the mapping is already present. Verify that `fetch_lever_jobs` is imported at the top of the module:

```python
from scrapers.lever import fetch_jobs as fetch_lever_jobs
```

---

### 3. Update `sources.json`

**File**: `config/sources.json`

**Change**: Ensure `"lever"` is included in the `sources` array.

**Before** (if missing):
```json
{
  "sources": ["greenhouse", "ashby"]
}
```

**After**:
```json
{
  "sources": ["greenhouse", "ashby", "lever"]
}
```

---

### 4. Verify `lever.py` Configuration Loading

**File**: `scrapers/lever.py`

**Current state**: The code already calls `load_json("config/lever_companies.json")`.

**Required state**: Ensure no hardcoded fallback or alternate path exists. The only source of company data must be `config/lever_companies.json`.

**No code changes expected** if the current implementation matches the requirements.

---

### 5. Test Integration

**Manual verification steps**:
1. Run `python main.py` or invoke `source_manager.fetch_all_jobs()`.
2. Verify that the logs show job counts from all three sources: Ashby, Greenhouse, Lever.
3. Verify that jobs from all three sources appear in the aggregated list.
4. Verify that the filter applies uniformly: jobs with matching keywords and locations pass regardless of source.

**Automated tests** (if applicable):
- Mock the HTTP layer for each scraper and verify that `fetch_jobs()` returns expected job structures.
- Mock the `sources.json` file and verify that the source manager invokes only the listed scrapers.
- Unit test the filter with job postings from all three sources and verify identical filtering behavior.

---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Scraper URL Construction

*For any* platform identifier and its corresponding scraper (Ashby, Greenhouse, or Lever), when the scraper processes that identifier, it SHALL construct the API request URL according to the platform's documented format with the identifier correctly embedded.

**Validates: Requirements 1.4, 2.4, 3.4**

---

### Property 2: Non-200 Response Resilience

*For any* company in a scraper's company list, if the API returns a non-200 HTTP status code for that company, the scraper SHALL return an empty list for that company and continue processing the remaining companies without raising an exception.

**Validates: Requirements 1.5, 2.5, 3.5, 7.2, 7.3**

---

### Property 3: Source Manager Conditional Invocation

*For any* configuration of the sources array in `sources.json`, the source manager SHALL invoke a scraper's `fetch_jobs` function if and only if the corresponding source key is present in the sources array.

**Validates: Requirements 4.3**

---

### Property 4: Source-Level Exception Isolation

*For any* scraper that raises an exception during `fetch_jobs`, the source manager SHALL catch the exception, log an error identifying the source, and continue invoking the remaining scrapers in the sources list.

**Validates: Requirements 4.4, 7.4**

---

### Property 5: Unrecognized Source Warning

*For any* source key in the sources array that does not match a key in `SOURCE_MAPPING`, the source manager SHALL log a warning for that key and continue processing the remaining source keys.

**Validates: Requirements 4.5**

---

### Property 6: Uniform Job Structure

*For any* job posting created by any scraper, the job SHALL be created using the `create_job` factory with the fields `company`, `title`, `location`, `url`, and `source` populated, and the `source` field SHALL match the platform identifier (`"ashby"`, `"greenhouse"`, or `"lever"`).

**Validates: Requirements 5.1, 5.2, 5.3, 5.4**

---

### Property 7: Lever URL Mapping

*For any* job posting returned by the Lever scraper, the `url` field SHALL equal the `hostedUrl` value from the corresponding API response.

**Validates: Requirements 5.5**

---

### Property 8: Include Keyword Matching

*For any* job posting and any include keywords list, the filter SHALL pass the posting if and only if at least one keyword from `include_keywords` matches the job title in a case-insensitive substring comparison.

**Validates: Requirements 6.2**

---

### Property 9: Exclude Keyword Rejection

*For any* job posting and any exclude keywords list, the filter SHALL reject the posting if any keyword from `exclude_keywords` matches the job title in a case-insensitive substring comparison.

**Validates: Requirements 6.3**

---

### Property 10: Experience Keyword Rejection

*For any* job posting and any experience keywords list, the filter SHALL reject the posting if any keyword from `experience_keywords` matches the job title in a case-insensitive substring comparison.

**Validates: Requirements 6.4**

---

### Property 11: Location Matching

*For any* job posting and any locations list, the filter SHALL pass the posting if and only if at least one entry from `locations` matches the job location in a case-insensitive substring comparison.

**Validates: Requirements 6.5**

---

### Property 12: Source-Independent Filtering

*For any* two job postings with identical `title` and `location` fields but different `source` values, the filter SHALL produce the same pass/reject decision for both postings.

**Validates: Requirements 6.6**

---

### Property 13: Per-Company Exception Handling

*For any* company in a scraper's company list, if a network exception occurs while fetching jobs for that company, the scraper SHALL catch the exception, log an error identifying the company, return an empty list for that company, and continue processing subsequent companies.

**Validates: Requirements 7.1, 7.3**

---

## Testing Strategy

### Unit Tests

1. **Configuration file existence and schema**:
   - Verify that `ashby_companies.json`, `greenhouse_companies.json`, and `lever_companies.json` exist and contain a `"companies"` array.
   - Verify minimum counts: Ashby ≥ 50, Greenhouse ≥ 100, Lever ≥ 80.

2. **Source registry**:
   - Verify that `sources.json` includes `"lever"` in the sources array.
   - Verify that `SOURCE_MAPPING` contains an entry for `"lever"`.

3. **Filter configuration loading**:
   - Verify that the filter loads `preferences.json` without error.

### Property-Based Tests

Property-based tests are configured to run at least 100 iterations per property to thoroughly exercise the input space via randomization.

Each property test references the design document property it validates using the tag format: **Feature: expanded-company-lists, Property {number}: {property_text}**.

#### Property 1: Scraper URL Construction
- **Test approach**: Mock the HTTP layer. Generate random company identifiers. Verify that each scraper constructs the correct URL with the identifier embedded.
- **Tag**: **Feature: expanded-company-lists, Property 1: For any platform identifier, the scraper constructs the API URL correctly.**

#### Property 2: Non-200 Response Resilience
- **Test approach**: Mock HTTP responses to return non-200 status codes for random subsets of companies. Verify that the scraper returns an empty list for those companies and continues with the rest.
- **Tag**: **Feature: expanded-company-lists, Property 2: Non-200 responses return empty list and continue.**

#### Property 3: Source Manager Conditional Invocation
- **Test approach**: Generate random sources arrays. Mock scrapers. Verify that only scrapers corresponding to listed sources are invoked.
- **Tag**: **Feature: expanded-company-lists, Property 3: Source manager invokes scrapers iff source key is listed.**

#### Property 4: Source-Level Exception Isolation
- **Test approach**: Mock scrapers to raise exceptions for random sources. Verify that remaining scrapers are still invoked and results are aggregated.
- **Tag**: **Feature: expanded-company-lists, Property 4: Source manager isolates exceptions and continues.**

#### Property 5: Unrecognized Source Warning
- **Test approach**: Generate sources arrays with random unrecognized keys. Verify that warnings are logged and processing continues.
- **Tag**: **Feature: expanded-company-lists, Property 5: Unrecognized source keys log warnings.**

#### Property 6: Uniform Job Structure
- **Test approach**: Generate random API responses. Verify that all returned jobs have the required fields and the correct source value.
- **Tag**: **Feature: expanded-company-lists, Property 6: All jobs created with correct structure and source field.**

#### Property 7: Lever URL Mapping
- **Test approach**: Generate random Lever API responses with hostedUrl values. Verify that the job's url field matches hostedUrl.
- **Tag**: **Feature: expanded-company-lists, Property 7: Lever jobs use hostedUrl.**

#### Property 8–12: Filter Properties
- **Test approach**: Generate random job postings with varying titles, locations, and sources. Generate random preference configurations. Verify filter decisions against expected outcomes based on keyword and location matching rules.
- **Tags**:
  - **Feature: expanded-company-lists, Property 8: Include keywords filter.**
  - **Feature: expanded-company-lists, Property 9: Exclude keywords filter.**
  - **Feature: expanded-company-lists, Property 10: Experience keywords filter.**
  - **Feature: expanded-company-lists, Property 11: Location filter.**
  - **Feature: expanded-company-lists, Property 12: Source-independent filtering.**

#### Property 13: Per-Company Exception Handling
- **Test approach**: Mock HTTP layer to raise exceptions for random companies. Verify that scraper catches exceptions, returns empty lists, and continues with remaining companies.
- **Tag**: **Feature: expanded-company-lists, Property 13: Per-company exception isolation.**

---

## Deployment Considerations

### Configuration Management

- **Version control**: All JSON configuration files must be committed to the repository.
- **Updates**: Adding or removing companies requires editing the JSON files and committing changes. No code deployment is needed unless scraper logic changes.

### Monitoring

- **Logs**: The source manager logs the number of jobs collected per source and any errors. Monitor these logs to detect API changes or outages.
- **Metrics**: Track the total number of jobs collected per run and per source. A sudden drop may indicate an API issue or configuration error.

### Rollback

- **Configuration rollback**: If a company list change causes issues, revert the JSON file to the previous commit.
- **Code rollback**: If a scraper change causes issues, revert the scraper module to the previous commit.

### Performance

- **Sequential execution**: Each scraper iterates over its company list sequentially. Total runtime is proportional to the number of companies × average API response time.
- **Timeouts**: Each HTTP request has a 30-second timeout. Companies that time out return an empty list and do not block the pipeline.
- **Parallelization** (future enhancement): Consider using `concurrent.futures` or `asyncio` to parallelize per-company requests within each scraper.

---

## Summary

This design implements the expanded company lists feature by:

1. **Expanding configuration files**: Populating `ashby_companies.json`, `greenhouse_companies.json`, and `lever_companies.json` with 50+, 100+, and 80+ companies respectively.
2. **Fixing Lever integration**: Ensuring the Lever scraper loads from `lever_companies.json` and is wired into `source_manager.py`.
3. **Preserving filter uniformity**: No changes to `filters/job_filter.py`. The filter applies the same keyword and location rules to jobs from all three platforms.
4. **Ensuring resilience**: Per-company and per-source error handling guarantees that failures are isolated and the pipeline continues.

The implementation requires minimal code changes—primarily configuration updates and verifying that the Lever scraper is correctly registered in the source manager. All components follow existing patterns and contracts, ensuring smooth integration into the job-monitor system.
