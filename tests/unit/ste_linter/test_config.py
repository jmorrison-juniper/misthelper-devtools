"""Tests for the configuration."""

from __future__ import annotations  # Postponed annotations keep the type hints light.

import json
import pathlib  # Writes a temporary configuration file.

import pytest  # Supplies the monkeypatch fixture.

from misthelper_devtools.ste_linter.cli import LinterCLI
from misthelper_devtools.ste_linter.config import (
    LinterConfig,  # The configuration under test.
    resolve_dictionary_path,  # The lookup order under test.
    user_dictionary_paths,
)


def test_defaults() -> None:
    """The default configuration uses the STE limits."""
    config = LinterConfig()  # Build the defaults.
    assert config.procedural_limit == 20  # The step limit is twenty words.
    assert config.descriptive_limit == 25  # The description limit is twenty-five words.


def test_limit_for_mode() -> None:
    """The limit depends on the sentence mode."""
    config = LinterConfig()  # Build the defaults.
    assert config.limit_for("procedural") == 20  # A step uses the tighter limit.
    assert config.limit_for("descriptive") == 25  # A description uses the wider limit.


def test_ignored_rule_is_disabled() -> None:
    """A rule on the ignore list is disabled."""
    config = LinterConfig(ignored={"STE-S3-PASSIVE"})  # Ignore the passive rule.
    assert not config.is_enabled("STE-S3-PASSIVE")  # The rule is disabled.


def test_selection_limits_rules() -> None:
    """A selection turns off every rule that is not selected."""
    config = LinterConfig(selected={"STE-S8-SEMICOLON"})  # Select one rule.
    assert config.is_enabled("STE-S8-SEMICOLON")  # The selected rule runs.
    assert not config.is_enabled("STE-S3-PASSIVE")  # The other rule does not run.


def test_zero_weight_disables_rule() -> None:
    """A weight of zero turns a rule off."""
    config = LinterConfig(weights={"STE-S3-PASSIVE": 0})  # Set a zero weight.
    assert not config.is_enabled("STE-S3-PASSIVE")  # The rule is disabled.


def test_is_allowlisted_ignores_case() -> None:
    """The allowlist match ignores letter case."""
    config = LinterConfig(allowlist={"api", "log"})  # Two approved technical terms.
    assert config.is_allowlisted("API")  # The upper-case form matches.
    assert config.is_allowlisted("log")  # The lower-case form matches.
    assert not config.is_allowlisted("via")  # A word not in the list does not match.


def test_load_allowlist_from_toml(tmp_path: pathlib.Path) -> None:
    """The loader reads the allowlist from a TOML file."""
    content = '[tool.ste_linter]\nallowlist = ["API", "Log"]\n'  # An allowlist with mixed case.
    path = tmp_path / "pyproject.toml"  # The temporary file path.
    path.write_text(content, encoding="utf-8")  # Write the config file.
    config = LinterConfig.load(str(path))  # Load the config.
    assert config.is_allowlisted("api") and config.is_allowlisted("log")  # Both load in lower case.


def test_load_from_toml(tmp_path: pathlib.Path) -> None:
    """The loader reads settings from a TOML file."""
    content = "[tool.ste_linter]\nmin_score = 85\nprocedural_limit = 15\n"  # A small config.
    path = tmp_path / "pyproject.toml"  # The temporary file path.
    path.write_text(content, encoding="utf-8")  # Write the config file.
    config = LinterConfig.load(str(path))  # Load the config.
    assert config.min_score == 85  # The threshold was read.
    assert config.procedural_limit == 15  # The limit was read.


def test_loads_string_grading_settings(tmp_path: pathlib.Path) -> None:
    """The config file can opt in to Python string grading."""
    content = "\n".join(
        [
            "[tool.ste_linter]",  # Create the linter table.
            "grade_logging_strings = true",  # Enable logging string spans.
            "grade_user_facing_strings = true",  # Enable prompt and print spans.
            'logging_call_names = ["logger.info"]',  # Use a custom logger name.
            'user_facing_call_names = ["ask_user"]',  # Use a custom prompt helper.
        ]
    )  # Keep the fixture readable in the test.
    path = tmp_path / "pyproject.toml"  # Use pytest storage for an isolated config file.
    path.write_text(content, encoding="utf-8")  # Write the config file.
    config = LinterConfig.load(str(path))  # Load the custom string grading settings.
    assert config.grade_logging_strings is True  # Logging strings were enabled.
    assert config.grade_user_facing_strings is True  # User-facing strings were enabled.
    assert config.logging_call_names == ("logger.info",)  # The custom logging list loaded.
    assert config.user_facing_call_names == ("ask_user",)  # The custom user-facing list loaded.


def test_load_missing_file_uses_defaults() -> None:
    """The loader returns defaults when the file is missing."""
    config = LinterConfig.load("does-not-exist.toml")  # Load a missing file.
    assert config.min_score is None  # The defaults have no threshold.


def _isolate_dictionary_env(monkeypatch: pytest.MonkeyPatch, home: pathlib.Path) -> None:
    """Point every dictionary location at an empty temporary home."""
    monkeypatch.delenv("STE_DICTIONARY_PATH", raising=False)  # Remove any operator override.
    monkeypatch.setenv("LOCALAPPDATA", str(home / "local"))  # Redirect the Windows location.
    monkeypatch.setenv("HOME", str(home))  # Redirect the home folder on Linux and macOS.
    monkeypatch.setenv("USERPROFILE", str(home))  # Redirect the home folder on Windows.
    monkeypatch.chdir(home)  # Remove the relative repository copy from the lookup.


def test_resolve_dictionary_prefers_environment(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The environment variable outranks every file path."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    wanted = tmp_path / "from-env.json"  # Name the file that the operator chose.
    wanted.write_text("{}", encoding="utf-8")  # Create the file so the existence test passes.
    other = tmp_path / "from-toml.json"  # Name a second file that must lose.
    other.write_text("{}", encoding="utf-8")  # Create the second file as well.
    monkeypatch.setenv("STE_DICTIONARY_PATH", str(wanted))  # Set the operator override.
    assert resolve_dictionary_path(str(other)) == str(wanted)  # The environment value wins.


def test_resolve_dictionary_uses_configured_path(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The configured path wins when no environment override exists."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    wanted = tmp_path / "from-toml.json"  # Name the file that the configuration chose.
    wanted.write_text("{}", encoding="utf-8")  # Create the file so the existence test passes.
    assert resolve_dictionary_path(str(wanted)) == str(wanted)  # The configured path wins.


def _write_user_copy(home: pathlib.Path) -> pathlib.Path:
    """Create the Windows user-level dictionary under the temporary home, and return its path."""
    user_copy = home / "local" / "ste-linter" / "ste_dictionary.json"  # Name the Windows location.
    user_copy.parent.mkdir(parents=True)  # Create the folder that holds the user-level copy.
    user_copy.write_text("{}", encoding="utf-8")  # Create the user-level dictionary file.
    return user_copy  # Give the caller the path that an implicit lookup finds.


def test_resolve_dictionary_missing_configured_path_has_no_fallback(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configured path that does not exist does not fall through to the user-level copy."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    _write_user_copy(tmp_path)  # Create a user-level copy that must lose.
    missing = str(tmp_path / "absent.json")  # Name a configured path that does not exist.
    assert resolve_dictionary_path(missing) == missing  # The explicit path wins, so the dictionary is off.


def test_resolve_dictionary_missing_environment_path_has_no_fallback(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An environment path that does not exist outranks the configured path and the user-level copy."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    _write_user_copy(tmp_path)  # Create a user-level copy that must lose.
    configured = tmp_path / "configured.json"  # Name a configured file that exists.
    configured.write_text("{}", encoding="utf-8")  # Create the configured file, which must lose too.
    monkeypatch.setenv("STE_DICTIONARY_PATH", "/nonexistent")  # Set the CI-parity override.
    assert resolve_dictionary_path(str(configured)) == "/nonexistent"  # The missing override wins.


def test_resolve_dictionary_empty_environment_is_no_override(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty environment value means that the operator set no override."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    user_copy = _write_user_copy(tmp_path)  # Create the user-level copy that the lookup finds.
    monkeypatch.setenv("STE_DICTIONARY_PATH", "")  # Set an empty override.
    assert resolve_dictionary_path() == str(user_copy)  # The implicit lookup runs.


def test_resolve_dictionary_keeps_stated_path_on_miss(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A complete miss keeps the stated path so the report can name it."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    missing = str(tmp_path / "absent.json")  # Name a configured path that does not exist.
    assert resolve_dictionary_path(missing) == missing  # The stated path survives the miss.


def test_load_keeps_missing_configured_dictionary(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The loader keeps a missing configured path, so the configuration key turns the dictionary off."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    _write_user_copy(tmp_path)  # Create a user-level copy that must lose.
    path = tmp_path / "pyproject.toml"  # Name the temporary configuration file.
    path.write_text('[tool.ste_linter]\ndictionary = "absent.json"\n', encoding="utf-8")  # State a missing path.
    config = LinterConfig.load(str(path))  # Load the configuration under test.
    assert config.dictionary_path == "absent.json"  # The loader kept the explicit path.


@pytest.mark.parametrize("first_existing", range(4))
def test_each_implicit_dictionary_lookup_tier(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, first_existing: int
) -> None:
    """With no explicit path, the first implicit location that exists wins."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    repository_tier = str(pathlib.Path("data", "ste_dictionary.json"))  # Build the tier with the native separator.
    candidates = [repository_tier, *user_dictionary_paths()]  # The implicit lookup order.
    for candidate in candidates[first_existing:]:  # Create this tier and each lower tier.
        path = pathlib.Path(candidate)  # Build the path of the tier.
        path.parent.mkdir(parents=True, exist_ok=True)  # Create the folder of the tier.
        path.write_text("{}", encoding="utf-8")  # Create the dictionary file of the tier.
    assert resolve_dictionary_path() == candidates[first_existing]  # The highest tier that exists wins.


def test_implicit_lookup_skips_directories(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An implicit location that is a folder does not count as a dictionary file."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    (tmp_path / "data" / "ste_dictionary.json").mkdir(parents=True)  # Put a folder at the repository location.
    user_copy = _write_user_copy(tmp_path)  # Create the user-level copy that the lookup finds.
    assert resolve_dictionary_path() == str(user_copy)  # The lookup skipped the folder.


def test_user_dictionary_paths_without_windows_variable(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_dictionary_env(monkeypatch, tmp_path)
    monkeypatch.delenv("LOCALAPPDATA")
    assert user_dictionary_paths() == (
        str(tmp_path / ".local" / "share" / "ste-linter" / "ste_dictionary.json"),
        str(tmp_path / ".ste-linter" / "ste_dictionary.json"),
    )


def test_load_finds_dictionary_without_toml(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate_dictionary_env(monkeypatch, tmp_path)
    wanted = pathlib.Path(user_dictionary_paths()[-1])
    wanted.parent.mkdir(parents=True)
    wanted.write_text("{}", encoding="utf-8")
    assert LinterConfig.load("missing.toml").dictionary_path == str(wanted)
    assert resolve_dictionary_path() == str(wanted)


@pytest.mark.parametrize("override", [None, "explicit.json", "missing.json"])
def test_cli_dictionary_lookup_and_strict_override(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    override: str | None,
) -> None:
    _isolate_dictionary_env(monkeypatch, tmp_path)
    records = {"entries": [{"keyword": "accuracy", "approved": False, "alternatives": ["precision"]}]}
    wanted = pathlib.Path(user_dictionary_paths()[-1])
    wanted.parent.mkdir(parents=True)
    wanted.write_text(json.dumps(records), encoding="utf-8")
    pathlib.Path("explicit.json").write_text(json.dumps(records), encoding="utf-8")
    pathlib.Path("input.md").write_text("Check the accuracy.\n", encoding="utf-8")
    pathlib.Path("pyproject.toml").write_text("[tool.ste_linter]\nprefer_spacy = false\n", encoding="utf-8")
    args = ["input.md", "--min-score", "0"]
    if override is not None:
        args.extend(["--dictionary", override])
    assert not pathlib.Path("data/ste_dictionary.json").exists()
    assert LinterCLI().run(args) == 0
    output = capsys.readouterr().out
    if override == "missing.json":
        assert "dictionary: skipped (path not found: missing.json)" in output
        assert "STE-S1-WORD" not in output
        assert "Skipped: missing.json (dictionary_unavailable)" in output
    else:
        assert "dictionary: used" in output
        assert "STE-S1-WORD" in output
    config = LinterCLI()._build_config(LinterCLI()._parse_args(args))
    assert config.dictionary_path == (override or str(wanted))


def _write_cli_inputs() -> None:
    """Create a user-level dictionary, an input file, and a configuration in the current folder."""
    records = {"entries": [{"keyword": "accuracy", "approved": False, "alternatives": ["precision"]}]}
    wanted = pathlib.Path(user_dictionary_paths()[-1])  # Name the simple home location.
    wanted.parent.mkdir(parents=True)  # Create the folder of the user-level copy.
    wanted.write_text(json.dumps(records), encoding="utf-8")  # Create a dictionary that the lookup finds.
    pathlib.Path("input.md").write_text("Check the accuracy.\n", encoding="utf-8")  # Write a graded word.
    pathlib.Path("pyproject.toml").write_text("[tool.ste_linter]\nprefer_spacy = false\n", encoding="utf-8")


def test_cli_environment_path_not_found_skips_dictionary(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """STE_DICTIONARY_PATH=/nonexistent turns the dictionary off with no HOME override."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    _write_cli_inputs()  # Create a user-level dictionary that must lose.
    monkeypatch.setenv("STE_DICTIONARY_PATH", "/nonexistent")  # Set the CI-parity override.
    assert LinterCLI().run(["input.md", "--min-score", "0"]) == 0  # Grade the file.
    output = capsys.readouterr().out  # Read the report.
    assert "dictionary: skipped (path not found: /nonexistent)" in output  # The report names the cause.
    assert "STE-S1-WORD" not in output  # No dictionary rule ran.


def test_cli_no_dictionary_flag_skips_dictionary(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The --no-dictionary flag turns off a dictionary that the lookup finds."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    _write_cli_inputs()  # Create a user-level dictionary that must lose.
    assert LinterCLI().run(["input.md", "--min-score", "0", "--no-dictionary"]) == 0  # Grade the file.
    output = capsys.readouterr().out  # Read the report.
    assert "dictionary: skipped (turned off by --no-dictionary)" in output  # The report names the flag.
    assert "STE-S1-WORD" not in output  # No dictionary rule ran.
    assert "(dictionary_disabled)" in output  # The coverage block records the skip.


def test_cli_no_dictionary_flag_reports_json_note(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The JSON summary names the cause of a dictionary skip."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    _write_cli_inputs()  # Create the inputs.
    LinterCLI().run(["input.md", "--no-dictionary", "--format", "json"])  # Grade with JSON output.
    payload = json.loads(capsys.readouterr().out)  # Parse the report.
    assert payload["results"][0]["dictionary_used"] is False  # No dictionary rule ran.
    assert payload["summary"]["dictionary_note"] == "turned off by --no-dictionary"  # The cause is named.


def test_cli_rejects_dictionary_and_no_dictionary_together(capsys: pytest.CaptureFixture[str]) -> None:
    """A run cannot name a dictionary and turn it off at the same time."""
    with pytest.raises(SystemExit) as stop:  # argparse stops on the conflict.
        LinterCLI().run(["input.md", "--dictionary", "a.json", "--no-dictionary"])  # Give both options.
    assert stop.value.code == 2  # The usage error code.
    assert "not allowed with" in capsys.readouterr().err  # argparse names the conflict.


def test_cli_unreadable_dictionary_reports_cause(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dictionary file that does not parse is skipped, and the report names the file."""
    _isolate_dictionary_env(monkeypatch, tmp_path)  # Start from an empty set of locations.
    _write_cli_inputs()  # Create the inputs.
    pathlib.Path("broken.json").write_text("{not json", encoding="utf-8")  # Write a file that does not parse.
    LinterCLI().run(["input.md", "--dictionary", "broken.json"])  # Grade with the broken file.
    assert "dictionary: skipped (file not readable: broken.json)" in capsys.readouterr().out  # The cause.
