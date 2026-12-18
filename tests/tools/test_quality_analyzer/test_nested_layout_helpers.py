"""Regression tests for test helpers in a nested src-layout package.

A real test under ``<root>/tests`` treats only imported symbols as source under test.
"""

from __future__ import annotations  # Defer annotation evaluation for cleaner typing.

import ast  # Parse each synthetic test module.
from pathlib import Path  # Build the nested repository layout.

import pytest  # Fixtures for the scratch repository and the working directory.

from misthelper_devtools.test_quality_analyzer.detection import missing_edge_case, missing_failure_mode

_TEST_PATH = "framework/tests/test_build.py"  # Relative path, as the gate passes it from the repository root.

_LOCAL_HELPER_TEST = """
def build(ports=None):
    return ports or []


def test_build_keeps_ports():
    assert build(ports=[1]) == [1]
"""

_IMPORTED_SOURCE_TEST = """
from vmm_topology.sut import build


def test_build_keeps_ports():
    assert build(ports=[1]) == [1]
"""

_LOCAL_JSON_HELPER_TEST = """
def read_payload(response):
    return response.json()


def test_read_payload_returns_mapping(response):
    assert read_payload(response) == {}
"""


_CLI_SOURCE = (  # Source constructor with a keyword-only optional parameter, and a function with an optional label.
    "class CloneSelectionCli:\n"
    "    def __init__(self, name: str, *, console: str | None = None) -> None:\n"
    "        self.name = name\n"
    "        self.console = console\n"
    "\n"
    "\n"
    "def select_ports(name: str, label: str | None = None) -> str:\n"
    "    return label or name\n"
)
_FAKES_SOURCE = (  # Fixture, mock, and fake classes that a source package can also contain.
    "class FakeConsole:\n"
    "    def __init__(self, *, console: str | None = None) -> None:\n"
    "        self.console = console\n"
    "\n"
    "\n"
    "class MockConsole:\n"
    "    def __init__(self, *, console: str | None = None) -> None:\n"
    "        self.console = console\n"
    "\n"
    "\n"
    "class ConsoleFixture:\n"
    "    def __init__(self, *, console: str | None = None) -> None:\n"
    "        self.console = console\n"
)
_SUPPORT_DOUBLE_SOURCE = (  # Test double in the tests folder, where real test support code lives.
    "class ScriptedConsole:\n"
    "    def __init__(self, answers: list[str]) -> None:\n"
    "        self.answers = answers\n"
)
_SOURCE_CONSTRUCTOR_TEST = """
from vmm_topology.cli import CloneSelectionCli, select_ports


def test_selection_with_label():
    assert select_ports("alpha", label="gamma") == "gamma"


def test_constructor_accepts_missing_console():
    assert CloneSelectionCli("alpha", console=None).name == "alpha"
"""
_KEYWORD_ONLY_CONSTRUCTOR_TEST = """
from vmm_topology.cli import CloneSelectionCli


def test_constructor_with_console():
    assert CloneSelectionCli("alpha", console="gamma").name == "alpha"
"""
_FIXTURE_CONSTRUCTOR_TEST = """
from vmm_topology.cli import select_ports
from vmm_topology.fakes import ConsoleFixture, FakeConsole, MockConsole


def test_selection_with_label():
    assert select_ports("alpha", label="gamma") == "gamma"


def test_fixtures_accept_missing_console():
    assert FakeConsole(console=None).console is None
    assert MockConsole(console=None).console is None
    assert ConsoleFixture(console=None).console is None
"""
_BINDING_TEST_TEMPLATE = """
from vmm_topology.cli import select_ports


def test_candidate():
    {call}


def test_selection_with_label():
    assert select_ports("alpha", label="gamma") == "gamma"
"""
_SUPPORT_DOUBLE_TEST = """
from tests.support_doubles import ScriptedConsole


def test_console_replays_answers():
    assert ScriptedConsole(["1"]).answers == ["1"]
"""


@pytest.fixture
def nested_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a nested package with src, pyproject.toml, tests, and source modules, then enter it."""
    package = tmp_path / "framework"  # Nested package root, as the gate sees it.
    (package / "src").mkdir(parents=True)  # The src directory marks the package root.
    (package / "pyproject.toml").write_text("[project]\nname = 'framework'\n", encoding="utf-8")  # Root marker.
    (package / "tests").mkdir()  # Real tests live under this directory.
    (package / "vmm_topology").mkdir()  # Imported source package for the true-positive case.
    source = "def build(ports=None):\n    return ports or []\n"  # Source with an optional parameter.
    (package / "vmm_topology" / "sut.py").write_text(source, encoding="utf-8")  # Resolvable source module.
    (package / "vmm_topology" / "cli.py").write_text(_CLI_SOURCE, encoding="utf-8")  # Source constructor module.
    (package / "vmm_topology" / "fakes.py").write_text(_FAKES_SOURCE, encoding="utf-8")  # Fixture and mock classes.
    (package / "tests" / "support_doubles.py").write_text(_SUPPORT_DOUBLE_SOURCE, encoding="utf-8")  # Test double.
    monkeypatch.chdir(tmp_path)  # Resolve the relative test path from the repository root.
    return tmp_path


def _edge_rules(source: str) -> list[str]:
    """Return the edge-case rule identifiers that the detector reports for one test module."""
    tree = ast.parse(source)  # Parse the synthetic test module once.
    findings = missing_edge_case.MissingEdgeCaseDetector().detect(Path(_TEST_PATH), tree, source)  # Run the rule.
    return [finding.rule_id for finding in findings]  # Keep the rule identifiers for comparison.


def _failure_mode_rules(source: str) -> list[str]:
    """Return the failure-mode rule identifiers that the detector reports for one test module."""
    tree = ast.parse(source)  # Parse the synthetic test module once.
    detector = missing_failure_mode.MissingFailureModeDetector()  # Fresh detector for this module.
    findings = detector.detect(Path(_TEST_PATH), tree, source)  # Run the failure-mode rule.
    return [finding.rule_id for finding in findings]  # Keep the rule identifiers for comparison.


@pytest.mark.usefixtures("nested_repository")
def test_local_helper_is_not_source_under_test() -> None:
    """A helper that a real test defines is not source under test in a nested layout."""
    assert _edge_rules(_LOCAL_HELPER_TEST) == []  # The helper's optional parameter is outside the contract.


@pytest.mark.usefixtures("nested_repository")
def test_imported_source_is_still_source_under_test() -> None:
    """An imported source function keeps its None-input obligation in a nested layout."""
    assert "missing_ec_none_input" in _edge_rules(_IMPORTED_SOURCE_TEST)  # The import defines the contract.


@pytest.mark.usefixtures("nested_repository")
def test_local_json_helper_is_not_failure_mode_source() -> None:
    """A helper that a real test defines does not create a malformed-JSON obligation in a nested layout."""
    assert "missing_fm_malformed_json" not in _failure_mode_rules(_LOCAL_JSON_HELPER_TEST)  # Test-only helper.


@pytest.mark.usefixtures("nested_repository")
def test_source_constructor_none_argument_satisfies_optional_edge() -> None:
    """A None argument to a source constructor's optional parameter is None-input evidence."""
    assert _edge_rules(_SOURCE_CONSTRUCTOR_TEST) == []  # The constructor supplies the None case for the label test.


@pytest.mark.usefixtures("nested_repository")
def test_source_constructor_keyword_only_parameter_requires_none_input() -> None:
    """A keyword-only optional constructor parameter that receives a value still needs a None test."""
    assert _edge_rules(_KEYWORD_ONLY_CONSTRUCTOR_TEST) == ["missing_ec_none_input"]  # No None reaches console.


@pytest.mark.usefixtures("nested_repository")
def test_fixture_and_mock_constructors_are_not_source_evidence() -> None:
    """Fake, mock, and fixture classes from a source package do not supply None-input evidence."""
    assert _edge_rules(_FIXTURE_CONSTRUCTOR_TEST) == ["missing_ec_none_input"]  # Only the source call counts.


@pytest.mark.usefixtures("nested_repository")
def test_test_support_constructor_is_not_source_under_test() -> None:
    """A test double constructor from the tests folder does not create a source obligation."""
    assert _edge_rules(_SUPPORT_DOUBLE_TEST) == []  # The list argument belongs to the test double, not the source.


@pytest.mark.usefixtures("nested_repository")
@pytest.mark.parametrize(
    ("candidate_call", "expected_rules"),
    [
        ('select_ports(None, label="gamma")', ["missing_ec_none_input"]),  # None fills the required name.
        ("select_ports(*pair, None)", ["missing_ec_none_input"]),  # A starred argument hides the None position.
        ('select_ports("alpha", label=None)', []),  # None reaches the optional label.
    ],
)
def test_none_argument_counts_only_for_the_parameter_it_binds(candidate_call: str, expected_rules: list[str]) -> None:
    """A None argument is evidence only when it binds to an optional parameter."""
    source = _BINDING_TEST_TEMPLATE.format(call=candidate_call)  # Insert one candidate call into the test module.
    assert _edge_rules(source) == expected_rules  # Compare the rule identifiers exactly.
