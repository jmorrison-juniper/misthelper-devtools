"""Unit tests for ConfigLoader (T012).

Covers the five failure/fallback paths mandated by the acceptance signal:
    - missing file -> defaults
    - empty file -> defaults
    - unknown rule id in [rules] -> ConfigError
    - non-taxonomy severity in [severity] -> ConfigError
    - malformed TOML -> ConfigError
Plus a happy-path override test to lock in merge semantics.
"""

from __future__ import annotations  # Postponed annotations for consistency.

from pathlib import Path  # Path type used by ConfigLoader.load().

import pytest  # pytest.raises for ConfigError assertions.

from misthelper_devtools.test_quality_analyzer import __main__ as analyzer_cli  # CLI filter under test.
from misthelper_devtools.test_quality_analyzer.config import ConfigError, ConfigLoader  # SUT.
from misthelper_devtools.test_quality_analyzer.detection import Category, Finding, Severity  # Types for assertions.


def _write(tmp_path: Path, text: str) -> Path:
    """Write `text` to tmp_path/config.toml and return the path."""
    # Keep the filename fixed so log lines are legible in test output.
    target = tmp_path / "config.toml"  # Standard filename mirrors production usage.
    target.write_text(text, encoding="utf-8")  # UTF-8 matches tomllib requirements.
    return target  # Caller feeds this straight into ConfigLoader.load.


def test_missing_file_falls_back_to_defaults(tmp_path: Path) -> None:
    """Missing config path must fall back to built-in defaults, not raise."""
    missing = tmp_path / "nope.toml"  # Path that does not exist on disk.
    snap = ConfigLoader().load(missing)  # Should succeed via defaults branch.
    assert len(snap.rules_enabled) == 21  # 21 detector rule ids present.
    assert all(snap.rules_enabled.values())  # All rules default to enabled.
    assert snap.mist_api_predicate.banned_imports == ("mistapi",)  # Predicate default.


def test_empty_file_falls_back_to_defaults(tmp_path: Path) -> None:
    """Empty (or whitespace-only) config file must behave like a missing file."""
    empty = _write(tmp_path, "   \n\t\n")  # Whitespace-only content.
    snap = ConfigLoader().load(empty)  # Should hit the empty-body fallback.
    assert len(snap.rules_enabled) == 21  # Defaults still populate all 21.
    assert snap.exclusion_globs == ()  # No globs configured -> empty tuple.


def test_unknown_rule_id_in_rules_raises(tmp_path: Path) -> None:
    """Any rule id that no detector emits must raise ConfigError."""
    bad = _write(tmp_path, "[rules]\nnot_a_real_rule = true\n")  # Bogus rule name.
    with pytest.raises(ConfigError, match="Unknown rule id in \\[rules\\]"):
        ConfigLoader().load(bad)  # Exit-2 path per FR-021.


def test_non_taxonomy_severity_raises(tmp_path: Path) -> None:
    """[severity] values must be members of Severity; otherwise ConfigError."""
    bad = _write(
        tmp_path,
        '[severity]\nweak_bare_assert = "catastrophic"\n',  # Not in taxonomy.
    )
    with pytest.raises(ConfigError, match="unknown severity"):
        ConfigLoader().load(bad)  # Malformed severity halts the run.


def test_malformed_toml_raises(tmp_path: Path) -> None:
    """A syntactically invalid TOML file must surface as ConfigError."""
    bad = _write(tmp_path, "this is = not = valid = toml [[[\n")  # Garbage TOML.
    with pytest.raises(ConfigError, match="Malformed TOML"):
        ConfigLoader().load(bad)  # Exception is wrapped with file context.


def test_severity_override_applied(tmp_path: Path) -> None:
    """Happy path: a valid override changes the resulting severity mapping."""
    ok = _write(
        tmp_path,
        '[severity]\nweak_bare_assert = "critical"\n',  # Bump one rule up.
    )
    snap = ConfigLoader().load(ok)  # Should merge cleanly.
    assert snap.severity_overrides["weak_bare_assert"] == Severity.CRITICAL  # Override took effect.
    # Unrelated rule should keep its documented default (MEDIUM for weak_is_not_none).
    assert snap.severity_overrides["weak_is_not_none"] == Severity.MEDIUM


def test_rules_disable_flag_respected(tmp_path: Path) -> None:
    """Disabling a rule via [rules] must be honored in the merged mapping."""
    ok = _write(tmp_path, "[rules]\nweak_bare_assert = false\n")  # Disable one rule.
    snap = ConfigLoader().load(ok)  # Loader should accept boolean false.
    assert snap.rules_enabled["weak_bare_assert"] is False  # Override took effect.
    assert snap.rules_enabled["weak_zero_assertions"] is True  # Other rules unchanged.


def test_non_bool_rule_value_raises(tmp_path: Path) -> None:
    """[rules] values must be booleans; strings/ints must fail validation."""
    bad = _write(tmp_path, '[rules]\nweak_bare_assert = "yes"\n')  # String, not bool.
    with pytest.raises(ConfigError, match="must be boolean"):
        ConfigLoader().load(bad)  # Type-checking catches the bad value.


def test_legacy_rule_name_maps_to_its_detector_rule(tmp_path: Path) -> None:
    """An old [rules] key must disable the detector rule that replaced it."""
    snap = ConfigLoader().load(_write(tmp_path, "[rules]\nweak_no_assertions = false\n"))  # Old spelling.
    assert snap.rules_enabled["weak_zero_assertions"] is False  # The replacement is disabled.
    assert "weak_no_assertions" not in snap.rules_enabled  # The old spelling is not stored.


def test_legacy_severity_name_maps_to_its_detector_rule(tmp_path: Path) -> None:
    """An old [severity] key must override the detector rule that replaced it."""
    snap = ConfigLoader().load(_write(tmp_path, '[severity]\nmissing_http_5xx = "critical"\n'))  # Old spelling.
    assert snap.severity_overrides["missing_fm_http_5xx"] == Severity.CRITICAL  # Override reaches the detector id.


def test_retired_rule_name_is_accepted_without_effect(tmp_path: Path) -> None:
    """A retired key must load, and it must leave every rule enabled."""
    snap = ConfigLoader().load(_write(tmp_path, "[rules]\nedge_oversized_value = false\n"))  # No detector emits it.
    assert all(snap.rules_enabled.values())  # The retired key changed no rule.


def test_config_disable_removes_the_finding_from_the_run(tmp_path: Path) -> None:
    """A [rules] disable must remove the matching finding, so the disable takes effect."""
    snap = ConfigLoader().load(_write(tmp_path, "[rules]\nweak_no_assertions = false\n"))  # Old spelling of a rule.
    finding = Finding(
        category=Category.WEAK_ASSERTION,  # Detector 2 category.
        rule_id="weak_zero_assertions",  # The detector id that the old key maps to.
        severity=Severity.MEDIUM,
        file_path="tests/test_example.py",
        line_number=1,
        explanation="No assertion.",
        remediation="Add an assertion.",
        heuristic=False,
        related_source="tests/test_example.py",
    )
    kept = analyzer_cli.TestQualityCLI()._apply_config_filters([finding], [], snap)  # Apply the config filter only.
    assert kept == []  # The config disable removed the finding.
