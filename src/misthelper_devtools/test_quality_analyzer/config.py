"""Config loader for the test quality analyzer (T011).

Uses stdlib `tomllib`. Fail-fast on unknown rule ids, non-boolean rule values,
non-taxonomy severity strings, and invalid TOML. Missing/empty files fall
back to the built-in defaults with an info log.

The CLI translates `ConfigError` into exit code 2 per FR-021.
"""

from __future__ import annotations  # Postponed annotations.

import logging  # info/debug logging per Principle VII.
import tomllib  # Stdlib TOML parser (Python 3.11+).
from collections.abc import Mapping  # Read-only type for the legacy-name table.
from pathlib import Path  # Path type for load().
from types import MappingProxyType  # Read-only mapping wrapper for immutability.
from typing import Any  # TOML values are heterogeneous before validation.

from misthelper_devtools.test_quality_analyzer.detection import (  # Types come from detection package.
    ConfigSnapshot,
    MistApiPredicate,
    Severity,
)

_LOGGER = logging.getLogger(__name__)  # Module logger.

# The rule ids that the detectors emit. A config key or a --disable-rule value must name one of
# these, directly or through the legacy map below (issue #68).
_KNOWN_RULE_IDS: frozenset[str] = frozenset(
    {
        "untested_public_function",
        "weak_zero_assertions",
        "weak_bare_assert",
        "weak_is_not_none",
        "weak_mock_called_no_args",
        "weak_pytest_raises_exception",
        "weak_self_mock_echo",
        "missing_fm_connection_timeout",
        "missing_fm_connection_error",
        "missing_fm_http_4xx",
        "missing_fm_http_5xx",
        "missing_fm_malformed_json",
        "missing_fm_empty_body",
        "missing_ec_empty_input",
        "missing_ec_zero_value",
        "missing_ec_negative_value",
        "missing_ec_none_input",
        "taut_literal_true",
        "taut_isinstance_type_self",
        "taut_literal_equality",
        "taut_variable_self_compare",
    }
)

# Old config spellings and the detector rule ids that replace them. The loader maps each old key
# and logs a warning, so an existing configuration keeps its meaning (issue #68).
_LEGACY_RULE_IDS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "weak_bare_truthy": ("weak_bare_assert",),
        "weak_assert_not_none": ("weak_is_not_none",),
        "weak_mock_called": ("weak_mock_called_no_args",),  # Narrowed to the only form the detector emits.
        "weak_broad_raises": ("weak_pytest_raises_exception",),
        "weak_no_assertions": ("weak_zero_assertions",),
        "weak_self_mock": ("weak_self_mock_echo",),
        "missing_timeout": ("missing_fm_connection_timeout",),
        "missing_connection_error": ("missing_fm_connection_error",),
        "missing_http_4xx": ("missing_fm_http_4xx",),
        "missing_http_5xx": ("missing_fm_http_5xx",),
        "missing_malformed_json": ("missing_fm_malformed_json",),
        "missing_empty_body": ("missing_fm_empty_body",),
        "edge_empty_value": ("missing_ec_empty_input",),
        "edge_none_value": ("missing_ec_none_input",),
        "tautological_return_echo": (
            "taut_literal_true",
            "taut_isinstance_type_self",
            "taut_literal_equality",
            "taut_variable_self_compare",
        ),
    }
)

# Old config keys that no detector emits. The loader accepts them with a warning and ignores them.
_RETIRED_RULE_IDS: frozenset[str] = frozenset({"edge_oversized_value", "edge_unicode_value"})

# Built-in severities, equal to the severity that each detector assigns (mirrors config.toml).
_DEFAULT_SEVERITIES: dict[str, Severity] = {
    "untested_public_function": Severity.HIGH,
    "weak_zero_assertions": Severity.MEDIUM,
    "weak_bare_assert": Severity.MEDIUM,
    "weak_is_not_none": Severity.MEDIUM,
    "weak_mock_called_no_args": Severity.MEDIUM,
    "weak_pytest_raises_exception": Severity.MEDIUM,
    "weak_self_mock_echo": Severity.MEDIUM,
    "missing_fm_connection_timeout": Severity.MEDIUM,
    "missing_fm_connection_error": Severity.MEDIUM,
    "missing_fm_http_4xx": Severity.MEDIUM,
    "missing_fm_http_5xx": Severity.MEDIUM,
    "missing_fm_malformed_json": Severity.MEDIUM,
    "missing_fm_empty_body": Severity.MEDIUM,
    "missing_ec_empty_input": Severity.MEDIUM,
    "missing_ec_zero_value": Severity.MEDIUM,
    "missing_ec_negative_value": Severity.MEDIUM,
    "missing_ec_none_input": Severity.MEDIUM,
    "taut_literal_true": Severity.MEDIUM,
    "taut_isinstance_type_self": Severity.MEDIUM,
    "taut_literal_equality": Severity.MEDIUM,
    "taut_variable_self_compare": Severity.MEDIUM,
}


class RuleIdResolver:
    """Maps a config or CLI rule name to the detector rule ids that it names (issue #68)."""

    def resolve(self, name: str) -> tuple[str, ...]:
        """Return the detector rule ids that `name` stands for. A retired name returns an empty tuple."""
        # A current detector rule id stands for itself.
        if name in _KNOWN_RULE_IDS:
            return (name,)
        # A legacy name stands for the detector rules that replaced it.
        if name in _LEGACY_RULE_IDS:
            return _LEGACY_RULE_IDS[name]
        # A retired name stands for no rule. Any other name stands for itself, so it matches nothing.
        if name in _RETIRED_RULE_IDS:
            return ()
        return (name,)

    def is_recognized(self, name: str) -> bool:
        """Return True when `name` is a current, legacy, or retired rule name."""
        return name in _KNOWN_RULE_IDS or name in _LEGACY_RULE_IDS or name in _RETIRED_RULE_IDS


class ConfigError(Exception):
    """Raised on any config parse or validation failure. CLI maps to exit 2."""


class ConfigLoader:
    """Reads and validates the analyzer's TOML configuration file."""

    def __init__(self) -> None:
        """Create the loader with the resolver that maps old rule names."""
        self._resolver = RuleIdResolver()  # Maps legacy and retired [rules]/[severity] keys.

    def load(self, path: Path) -> ConfigSnapshot:
        """Parse `path` and return a validated ConfigSnapshot."""
        # Announce the load attempt so operators can trace which file was used.
        _LOGGER.info("Loading config from %s", path)
        # Missing or empty file: fall back to defaults with an info log.
        raw = self._read_or_default(path)
        # Split into three tables with defaults applied for missing keys.
        rules_enabled = self._parse_rules(raw.get("rules", {}))
        severity_overrides = self._parse_severities(raw.get("severity", {}))
        exclusions = raw.get("exclusions", {})
        predicate = self._parse_predicate(exclusions)
        globs = self._parse_globs(exclusions)
        # Debug log after with rule count so we can trace default vs override runs.
        _LOGGER.debug("Config loaded: %s rules enabled", sum(rules_enabled.values()))
        # Build and return the immutable snapshot (Mapping wrappers freeze reads).
        return ConfigSnapshot(
            rules_enabled=MappingProxyType(rules_enabled),
            severity_overrides=MappingProxyType(severity_overrides),
            exclusion_globs=globs,
            mist_api_predicate=predicate,
        )

    def _read_or_default(self, path: Path) -> dict[str, Any]:
        """Return parsed TOML dict, or an empty dict when file is missing/empty."""
        # Empty dict path: file does not exist -> defaults per contracts/config.schema.md.
        if not path.exists():
            _LOGGER.info("Config file %s missing; using built-in defaults", path)
            return {}
        # Empty-body path: same fallback as missing file.
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            _LOGGER.info("Config file %s empty; using built-in defaults", path)
            return {}
        # Try parsing; malformed TOML surfaces as ConfigError.
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"Malformed TOML in {path}: {exc}") from exc

    def _parse_rules(self, table: dict[str, Any]) -> dict[str, bool]:
        """Validate [rules] table and merge with built-in defaults (all enabled)."""
        # Start from a defaults dict so missing keys stay enabled per contract.
        merged = {rule_id: True for rule_id in _KNOWN_RULE_IDS}
        # Iterate user-supplied keys and validate id + value.
        for key, value in table.items():
            if not self._resolver.is_recognized(key):
                raise ConfigError(f"Unknown rule id in [rules]: {key}")
            if not isinstance(value, bool):
                raise ConfigError(f"[rules].{key} must be boolean, got {type(value).__name__}")
            # Apply the override to every detector rule that the key names.
            for rule_id in self._resolve_config_key(key, "[rules]"):
                merged[rule_id] = value
        return merged

    def _resolve_config_key(self, key: str, table_name: str) -> tuple[str, ...]:
        """Return the detector rule ids that a config key names, and warn when the key is an old name."""
        # Resolve once, so the warning and the mapping cannot disagree.
        rule_ids = self._resolver.resolve(key)
        # A current name needs no warning.
        if key in _KNOWN_RULE_IDS:
            return rule_ids
        # An old name with a replacement keeps its meaning, so the warning names the replacement.
        if rule_ids:
            _LOGGER.warning("%s '%s' is an old rule name. Use: %s", table_name, key, ", ".join(rule_ids))
        # A retired name has no detector, so its setting has no effect.
        else:
            _LOGGER.warning("%s '%s' names no detector rule. The setting has no effect.", table_name, key)
        return rule_ids

    def _parse_severities(self, table: dict[str, Any]) -> dict[str, Severity]:
        """Validate [severity] table and merge with built-in defaults."""
        # Start from documented defaults so missing keys use the FR-009 mapping.
        merged: dict[str, Severity] = dict(_DEFAULT_SEVERITIES)
        # Iterate overrides and validate rule id + severity string.
        for key, value in table.items():
            if not self._resolver.is_recognized(key):
                raise ConfigError(f"Unknown rule id in [severity]: {key}")
            if not isinstance(value, str):
                raise ConfigError(f"[severity].{key} must be a taxonomy string")
            try:
                severity = Severity(value)  # Enum coerce validates the taxonomy.
            except ValueError as exc:
                raise ConfigError(f"[severity].{key}: unknown severity '{value}'") from exc
            # Apply the override to every detector rule that the key names.
            for rule_id in self._resolve_config_key(key, "[severity]"):
                merged[rule_id] = severity
        return merged

    def _parse_predicate(self, exclusions: dict[str, Any]) -> MistApiPredicate:
        """Validate Mist-API predicate parameters from [exclusions]."""
        # Default values match contracts/config.schema.md.
        banned = exclusions.get("banned_imports", ["mistapi"])
        prefixes = exclusions.get("excluded_src_prefixes", ["src/api/"])
        # Type-check both lists so a bad config fails fast.
        if not isinstance(banned, list) or not all(isinstance(x, str) for x in banned):
            raise ConfigError("[exclusions].banned_imports must be a list of strings")
        if not isinstance(prefixes, list) or not all(isinstance(x, str) for x in prefixes):
            raise ConfigError("[exclusions].excluded_src_prefixes must be a list of strings")
        # Freeze into tuples so the snapshot is immutable.
        return MistApiPredicate(banned_imports=tuple(banned), excluded_src_prefixes=tuple(prefixes))

    def _parse_globs(self, exclusions: dict[str, Any]) -> tuple[str, ...]:
        """Validate [exclusions].path_globs -> tuple[str, ...]."""
        # Missing key -> empty tuple per contract.
        globs = exclusions.get("path_globs", [])
        # Must be a list of strings; anything else is an error.
        if not isinstance(globs, list) or not all(isinstance(x, str) for x in globs):
            raise ConfigError("[exclusions].path_globs must be a list of strings")
        return tuple(globs)
