"""Per-user configuration data models with JSON (de)serialization.

Defines ``ScoringConfig`` and ``UserConfig`` dataclasses that store and retrieve
each user's filters, experience mode, and scoring configuration. The JSON
helpers perform schema validation so malformed payloads are rejected (returning
``None``) instead of silently producing invalid state.

Requirements:
    1.5 -- default config on user creation (empty keyword/location lists,
           experience filter mode 'exclude', empty scoring, minimum score 0)
    3.7 -- scoring config set round-trip
    3.8 -- scoring schema rejection (return None for malformed payloads)
"""

from dataclasses import asdict, dataclass, field
import json


def _is_int(value) -> bool:
    """Return True only for genuine ints, excluding bools.

    In Python ``bool`` is a subclass of ``int``, so a JSON ``true``/``false``
    would otherwise pass an ``isinstance(value, int)`` check. JSON booleans are
    not JSON integers, so they are rejected here to enforce "integer" typing.
    """
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass
class ScoringConfig:
    """Per-user scoring configuration.

    Attributes:
        title_weights: keyword -> integer points applied against the job
            title (case-insensitive substring match).
        location_weights: keyword -> integer points applied against the job
            location (case-insensitive substring match).
        minimum_score: non-negative threshold; a job is sent to a user only
            when the computed score is >= this value (Requirement 5.4).
    """

    title_weights: dict[str, int] = field(default_factory=dict)
    location_weights: dict[str, int] = field(default_factory=dict)
    minimum_score: int = 0


@dataclass
class UserConfig:
    """A user's full configuration.

    Defaults match Requirement 1.5: empty keyword/location lists, experience
    filter mode ``exclude``, and an empty scoring config with minimum score 0.

    Attributes:
        include_keywords: keywords that must appear in the job title (empty
            list matches no jobs).
        exclude_keywords: keywords that reject a job when present in the title.
        locations: location keywords; empty list or containing ``"*"`` matches
            all locations.
        experience_keywords: seniority keywords; empty list or containing
            ``"*"`` skips the experience filter.
        experience_filter_mode: ``include`` or ``exclude`` -- determines how
            experience keywords are applied.
        scoring: the user's ScoringConfig.
    """

    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    experience_keywords: list[str] = field(default_factory=list)
    experience_filter_mode: str = "exclude"
    scoring: ScoringConfig = field(default_factory=ScoringConfig)


# --- ScoringConfig (de)serialization ---------------------------------------


def scoring_to_json(scoring: ScoringConfig) -> str:
    """Serialize a ScoringConfig to a JSON string."""
    return json.dumps(asdict(scoring))


def _validate_weight_map(value) -> bool:
    """A valid weight map is a dict mapping str keys to int (non-bool) values."""
    if not isinstance(value, dict):
        return False
    for key, points in value.items():
        if not isinstance(key, str):
            return False
        if not _is_int(points):
            return False
    return True


def scoring_from_json(raw) -> ScoringConfig | None:
    """Parse and schema-validate a scoring payload.

    A valid payload is a JSON object with:
        - ``title_weights``: object mapping str -> int
        - ``location_weights``: object mapping str -> int
        - ``minimum_score``: integer >= 0

    ``raw`` may be a JSON string or an already-parsed dict / ScoringConfig.
    Returns ``None`` for any malformed payload (Requirement 3.8) so the caller
    can reply with the expected schema description instead of corrupting state.
    """
    if isinstance(raw, ScoringConfig):
        return ScoringConfig(
            title_weights=dict(raw.title_weights),
            location_weights=dict(raw.location_weights),
            minimum_score=raw.minimum_score,
        )

    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None
    else:
        data = raw

    if not isinstance(data, dict):
        return None
    if not {"title_weights", "location_weights", "minimum_score"} <= data.keys():
        return None
    if not _validate_weight_map(data["title_weights"]):
        return None
    if not _validate_weight_map(data["location_weights"]):
        return None

    minimum_score = data["minimum_score"]
    if not _is_int(minimum_score) or minimum_score < 0:
        return None

    return ScoringConfig(
        title_weights=dict(data["title_weights"]),
        location_weights=dict(data["location_weights"]),
        minimum_score=minimum_score,
    )


# --- UserConfig (de)serialization ------------------------------------------


def user_config_to_json(config: UserConfig) -> str:
    """Serialize a full UserConfig (including nested ScoringConfig) to JSON."""
    return json.dumps(asdict(config))


def _validate_str_list(value) -> bool:
    """A valid keyword/location list is a list of strings."""
    if not isinstance(value, list):
        return False
    return all(isinstance(item, str) for item in value)


def user_config_from_json(raw) -> UserConfig | None:
    """Parse and validate a full UserConfig payload.

    ``raw`` may be a JSON string or an already-parsed dict. Returns ``None`` for
    any malformed payload so callers can reject without corrupting state.
    """
    if isinstance(raw, UserConfig):
        return UserConfig(
            include_keywords=list(raw.include_keywords),
            exclude_keywords=list(raw.exclude_keywords),
            locations=list(raw.locations),
            experience_keywords=list(raw.experience_keywords),
            experience_filter_mode=raw.experience_filter_mode,
            scoring=ScoringConfig(
                title_weights=dict(raw.scoring.title_weights),
                location_weights=dict(raw.scoring.location_weights),
                minimum_score=raw.scoring.minimum_score,
            ),
        )

    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None
    else:
        data = raw

    if not isinstance(data, dict):
        return None

    required = {
        "include_keywords",
        "exclude_keywords",
        "locations",
        "experience_keywords",
        "experience_filter_mode",
        "scoring",
    }
    if not required <= data.keys():
        return None
    if not _validate_str_list(data["include_keywords"]):
        return None
    if not _validate_str_list(data["exclude_keywords"]):
        return None
    if not _validate_str_list(data["locations"]):
        return None
    if not _validate_str_list(data["experience_keywords"]):
        return None

    mode = data["experience_filter_mode"]
    if not isinstance(mode, str) or mode not in ("include", "exclude"):
        return None

    scoring = scoring_from_json(data["scoring"])
    if scoring is None:
        return None

    return UserConfig(
        include_keywords=list(data["include_keywords"]),
        exclude_keywords=list(data["exclude_keywords"]),
        locations=list(data["locations"]),
        experience_keywords=list(data["experience_keywords"]),
        experience_filter_mode=mode,
        scoring=scoring,
    )
