"""Tests for the module-level symbol table comparator.

Issue #1796 reports that an automated comment sweep deleted a live declaration.
The declaration used an annotated assignment, which Python parses as
``ast.AnnAssign``. The annotated assignment case is therefore the most important
test in this file. A comparator that matches ``ast.Assign`` alone reports a clean
result on the exact defect that it exists to catch.
"""

from __future__ import annotations  # Postponed annotations keep the type hints light.

import subprocess  # Builds the temporary git repository for the integration cases.
from pathlib import Path  # Builds the temporary file path for the syntax error case.

import pytest  # Supplies the tmp_path fixture and the parametrize marker.

from misthelper_devtools.symbol_diff.__main__ import main as symbol_diff_main  # The CLI parser under test.
from misthelper_devtools.symbol_diff.comparator import (  # The code under test.
    Relocation,
    SymbolDelta,
    SymbolTableComparator,
)


@pytest.fixture(name="comparator")
def fixture_comparator() -> SymbolTableComparator:
    """Return a fresh comparator for one test."""
    return SymbolTableComparator()  # The class holds no state, so a plain instance is enough.


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("FAST_MODE_ENABLED: bool = False", "FAST_MODE_ENABLED"),  # The issue #1796 defect shape.
        ("PLAIN_NAME = 1", "PLAIN_NAME"),  # A plain assignment.
        ("class SampleClass:\n    pass", "SampleClass"),  # A class definition.
        ("def sample_function():\n    pass", "sample_function"),  # A function definition.
        ("async def sample_coroutine():\n    pass", "sample_coroutine"),  # An async function definition.
        ("import logging", "logging"),  # A plain import binds the root name.
        ("import os.path", "os"),  # A dotted import binds the root name only.
        ("import logging as log_module", "log_module"),  # An aliased import binds the alias.
        ("from pathlib import Path", "Path"),  # A from-import binds the imported name.
        ("FIRST, SECOND = 1, 2", "SECOND"),  # An unpacking target binds every nested name.
    ],
)
def test_collect_names_finds_each_definition_shape(
    comparator: SymbolTableComparator, source: str, expected: str
) -> None:
    """Every module-level definition shape contributes its bound name."""
    names = comparator.collect_names(source, "sample.py")  # Parse the one-statement module.
    assert names is not None  # A valid source always parses.
    assert expected in names  # The parser reports the bound name.


def test_collect_names_ignores_a_nested_definition(comparator: SymbolTableComparator) -> None:
    """A name bound inside a function is not a module-level name."""
    source = "def outer():\n    inner_name = 1\n    return inner_name"  # inner_name is a local name.
    names = comparator.collect_names(source, "sample.py")  # Parse the module.
    assert names == {"outer"}  # Only the function name reaches module level.


def test_collect_names_reports_a_syntax_error_without_raising(
    comparator: SymbolTableComparator, capsys: pytest.CaptureFixture[str]
) -> None:
    """An uncompilable file yields None and a message that names the file and the line."""
    names = comparator.collect_names("--- not python ---", "broken.py")  # Defect 2 of issue #1796.
    assert names is None  # None means "unreadable", which differs from an empty set.
    captured = capsys.readouterr().out  # Read the printed message.
    assert "broken.py" in captured  # The message names the file.
    assert "line" in captured  # The message names the line.


def test_compare_reports_a_lost_annotated_global(comparator: SymbolTableComparator) -> None:
    """A deleted annotated declaration appears in the lost names."""
    base = comparator.collect_names("FAST_MODE_ENABLED: bool = False\n", "base")  # Before the sweep.
    head = comparator.collect_names("\n", "head")  # After the sweep deleted the declaration.
    assert base is not None and head is not None  # Both sides parse.
    delta = comparator.compare(base, head, "MistHelper.py")  # Compare the two symbol tables.
    assert delta.lost == ("FAST_MODE_ENABLED",)  # The comparator names the lost declaration.
    assert delta.added == ()  # The sweep added no name.


def test_compare_reports_an_added_name(comparator: SymbolTableComparator) -> None:
    """A new module-level name appears in the added names, because it can shadow an import."""
    base = comparator.collect_names("import logging\n", "base")  # Before the change.
    head = comparator.collect_names("import logging\nlogging_helper = 1\n", "head")  # After the change.
    assert base is not None and head is not None  # Both sides parse.
    delta = comparator.compare(base, head, "sample.py")  # Compare the two symbol tables.
    assert delta.added == ("logging_helper",)  # The comparator names the added declaration.
    assert delta.lost == ()  # The change lost no name.


def test_report_returns_zero_when_no_name_changed(
    comparator: SymbolTableComparator, capsys: pytest.CaptureFixture[str]
) -> None:
    """A clean comparison returns exit code 0, so a sweep continues."""
    exit_code = comparator.report([SymbolDelta(path="sample.py")])  # No lost and no added name.
    assert exit_code == 0  # Exit code 0 lets the sweep continue.
    assert "no module-level name changed" in capsys.readouterr().out  # The clean result is stated.


def test_report_returns_one_and_names_the_lost_symbol(
    comparator: SymbolTableComparator, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lost name returns exit code 1 and prints the name, so a sweep stops."""
    delta = SymbolDelta(path="MistHelper.py", lost=("FAST_MODE_ENABLED",))  # The issue #1796 case.
    exit_code = comparator.report([delta])  # Print the report and read the exit code.
    assert exit_code == 1  # Exit code 1 stops a sweep that changed the symbol table.
    captured = capsys.readouterr().out  # Read the printed report.
    assert "MistHelper.py" in captured  # The report names the file.
    assert "FAST_MODE_ENABLED" in captured  # The report names the lost declaration.


def test_read_revision_returns_none_for_an_unknown_path(comparator: SymbolTableComparator) -> None:
    """git cannot read a path that no revision holds, so the method returns None."""
    text = comparator.read_revision("HEAD", Path("no_such_file_for_symbol_diff.py"))  # Unknown path.
    assert text is None  # The method reports the failure instead of raising.


def test_read_revision_reads_a_tracked_file(comparator: SymbolTableComparator) -> None:
    """git reads a tracked file at HEAD, which proves the base side of a comparison."""
    text = comparator.read_revision("HEAD", Path("pyproject.toml"))  # A file every revision holds.
    assert text is not None  # git resolved the revision and the path.
    assert "[tool.ruff]" in text  # The text is the project configuration, not an error message.


def test_run_reports_a_clean_tree_for_an_unchanged_file(
    comparator: SymbolTableComparator, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tracked file that the work tree did not change holds the same names, so the run exits 0."""
    exit_code = comparator.run("HEAD", ["src/misthelper_devtools/ste_linter/scoring.py"])  # A tracked, unchanged file.
    captured = capsys.readouterr().out  # Read the printed report.
    assert exit_code == 0  # An unchanged file changes no module-level name.
    assert "no module-level name changed" in captured  # The run compared the file rather than skipping it.
    assert "cannot read" not in captured  # Prove that git resolved the path, so the pass is not vacuous.


def test_run_fails_when_the_work_tree_lacks_the_path(
    comparator: SymbolTableComparator, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """An unreadable head path is a failed input, so the run exits 2 and never reports a clean result (issue #111)."""
    missing = tmp_path / "absent.py"  # A path that no file backs.
    exit_code = comparator.run("HEAD", [str(missing)])  # Compare a path that nobody can read.
    captured = capsys.readouterr().out  # Read the printed report.
    assert exit_code == 2  # An unreadable input never passes the gate.
    assert "cannot read" in captured  # The run states why it failed.
    assert "no module-level name changed" not in captured  # A failed comparison is not a clean one.
    assert "is new since" not in captured  # A missing head file is never described as a new file.


BASE_MODULE = (
    "def _parse_canonical_address(text):\n    return text.strip()\n\n\n"
    "def _reject_scope(scope):\n    if not scope:\n        raise ValueError('scope')\n    return scope\n\n\n"
    "def keep_public(value):\n    return value\n"
)  # The committed module with two private functions and one public function.
MOVED_MODULE = (
    "class CanonicalAddressRules:\n"
    "    def _parse_canonical_address(self, text):\n        return text.strip()\n\n"
    "    def _reject_scope(self, scope):\n"
    "        if not scope:\n            raise ValueError('scope')\n        return scope\n\n"
    "\n"
    "def keep_public(value):\n    return value\n"
)  # The same behavior after both private functions moved into a class.


def _git(repository: Path, *arguments: str) -> None:
    """Run one git command in the test repository with a fixed argument list."""
    subprocess.run(
        ["git", *arguments], cwd=repository, check=True, capture_output=True
    )  # nosec B603 B607 - fixed args.


@pytest.fixture(name="repository")
def fixture_repository(tmp_path: Path) -> Path:
    """Return a repository whose HEAD holds BASE_MODULE as module.py."""
    _git(tmp_path, "init", "-q")  # Create an empty repository in the temporary directory.
    _git(tmp_path, "config", "user.email", "test@example.com")  # Local identity for the seed commit.
    _git(tmp_path, "config", "user.name", "Test")  # Local identity for the seed commit.
    _git(tmp_path, "config", "commit.gpgsign", "false")  # A host signing policy must not block the seed commit.
    (tmp_path / "module.py").write_text(BASE_MODULE, encoding="utf-8")  # The base side of every comparison.
    _git(tmp_path, "add", "-A")  # Stage the seed file.
    _git(tmp_path, "commit", "-q", "-m", "seed")  # Commit the base revision that HEAD names.
    return tmp_path


def _write_work_tree(repository: Path, name: str, text: str) -> None:
    """Write the head text of one file, without committing it, so the comparison reads the work tree."""
    (repository / name).write_text(text, encoding="utf-8")  # The head side of the comparison.


@pytest.mark.parametrize("text", ["NAME", "=CLASS", "NAME=", "A=B=C", "1BAD=Class", "NAME=bad-class"])
def test_relocation_rejects_a_malformed_declaration(text: str) -> None:
    """Every shape other than NAME=CLASS with two identifiers is refused before any comparison."""
    with pytest.raises(ValueError):
        Relocation.from_text(text)  # The parser must raise on the malformed text.


def test_relocation_parses_a_name_and_a_destination() -> None:
    """A well-formed declaration keeps the function name and the destination class."""
    relocation = Relocation.from_text("_reject_scope=CanonicalAddressRules")  # One valid declaration.
    assert relocation == Relocation(name="_reject_scope", destination="CanonicalAddressRules")  # Both sides kept.


def test_run_fails_on_an_undeclared_move(repository: Path) -> None:
    """Without a declaration, a function that moved into a class is still a lost name."""
    _write_work_tree(repository, "module.py", MOVED_MODULE)  # The intentional move, undeclared.
    assert SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"]) == 1  # The gate stays closed.


def test_run_accepts_every_verified_move(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Each declared move that the head verifies leaves the lost and added names, so the run exits 0."""
    _write_work_tree(repository, "module.py", MOVED_MODULE)  # The intentional move.
    relocations = (
        Relocation(name="_parse_canonical_address", destination="CanonicalAddressRules"),
        Relocation(name="_reject_scope", destination="CanonicalAddressRules"),
    )  # One declaration for each moved function.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    captured = capsys.readouterr().out  # Read the printed report.
    assert exit_code == 0  # Every removal is accounted for, and the class addition is explained by a move.
    assert "no unaccounted module-level name change" in captured  # The clean result is stated accurately.
    assert "no module-level name changed" not in captured  # A relocation must never claim an unchanged table.
    assert "relocated: _parse_canonical_address -> CanonicalAddressRules" in captured  # Each move is named.
    assert "relocated: _reject_scope -> CanonicalAddressRules" in captured  # Each move is named.
    assert "accounted addition: CanonicalAddressRules" in captured  # The class addition stays visible.


def test_run_keeps_an_undeclared_added_name_as_a_finding(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An added name that no accepted move explains still fails the gate and stays in the report."""
    _write_work_tree(repository, "module.py", MOVED_MODULE + "\nEXTRA_NAME = 1\n")  # Unexplained addition.
    relocations = (
        Relocation(name="_parse_canonical_address", destination="CanonicalAddressRules"),
        Relocation(name="_reject_scope", destination="CanonicalAddressRules"),
    )  # Both moves are real, so only EXTRA_NAME is unaccounted.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    captured = capsys.readouterr().out  # Read the printed report.
    assert exit_code == 1  # The unexplained addition blocks the sweep.
    assert "added: CanonicalAddressRules, EXTRA_NAME" in captured  # Every added name is listed.
    assert "no unaccounted module-level name change" not in captured  # The finding is not hidden.


def test_run_reports_the_exact_three_relocation_command(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The three moves from issue #5181 exit 0, name the class addition, and list all three moves."""
    base = (
        "def _parse_canonical_address(text):\n    return text\n\n\n"
        "def _parse_canonical_network(text):\n    return text\n\n\n"
        "def _reject_scope(scope):\n    return scope\n"
    )  # The three private functions before the restructuring.
    _git(repository, "rm", "-q", "module.py")  # Drop the seed so the base holds the three functions.
    (repository / "module.py").write_text(base, encoding="utf-8")  # Recreate the base content.
    _git(repository, "add", "module.py")  # Stage the base content.
    _git(repository, "commit", "-q", "-m", "base three functions")  # Commit the base revision for HEAD.
    head = (
        "class CanonicalAddressRules:\n"
        "    def _parse_canonical_address(self, text):\n        return text\n\n"
        "    def _parse_canonical_network(self, text):\n        return text\n\n"
        "    def _reject_scope(self, scope):\n        return scope\n"
    )  # The restructured module, with each function now a method.
    _write_work_tree(repository, "module.py", head)  # The head side of the comparison.
    relocations = tuple(
        Relocation(name=name, destination="CanonicalAddressRules")
        for name in ("_parse_canonical_address", "_parse_canonical_network", "_reject_scope")
    )  # The exact three declarations from the issue.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    captured = capsys.readouterr().out  # Read the decision output.
    assert exit_code == 0  # Each lost name is a verified move, and the added class is explained.
    assert "accounted addition: CanonicalAddressRules" in captured  # The class addition is reported, not hidden.
    assert captured.count("relocated: ") == 3  # All three accepted moves are named.


def test_run_fails_when_a_moved_name_is_not_declared(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A declaration covers only its own name, so the other undeclared removal still fails the run."""
    _write_work_tree(repository, "module.py", MOVED_MODULE)  # Both functions moved.
    relocations = (Relocation(name="_parse_canonical_address", destination="CanonicalAddressRules"),)  # Only one.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    assert exit_code == 1  # The undeclared removal blocks the sweep.
    assert "_reject_scope" in capsys.readouterr().out  # The report names the unaccounted name.


def test_run_fails_when_the_destination_lacks_the_method(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A declared class without the named method does not verify the move, so the name stays lost."""
    head = "class CanonicalAddressRules:\n    def _parse_canonical_address(self, text):\n        return text\n"
    _write_work_tree(repository, "module.py", head + "\n\ndef keep_public(value):\n    return value\n")  # No _reject.
    relocations = (Relocation(name="_reject_scope", destination="CanonicalAddressRules"),)  # A false declaration.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    captured = capsys.readouterr().out  # Read the printed report.
    assert exit_code == 1  # An unverified move fails the gate.
    assert "relocation unverified: _reject_scope is not a method of CanonicalAddressRules" in captured  # Reason stated.


def test_run_fails_when_the_destination_class_is_absent(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A declared destination that the head does not define fails the run and names the missing class."""
    _write_work_tree(repository, "module.py", "def keep_public(value):\n    return value\n")  # Both names gone.
    relocations = (Relocation(name="_parse_canonical_address", destination="Missing"),)  # No such class.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    assert exit_code == 1  # The unverified move fails the gate.
    assert "relocation unverified: class Missing is absent" in capsys.readouterr().out  # Reason stated.


def test_run_fails_on_a_stale_declaration(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A declaration for a name that the head still defines at module level is stale, so it fails."""
    relocations = (Relocation(name="_reject_scope", destination="CanonicalAddressRules"),)  # Nothing moved.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    assert exit_code == 1  # A stale declaration must not linger silently.
    assert "stale relocation: _reject_scope is not a lost name" in capsys.readouterr().out  # Reason stated.


def test_run_rejects_relocations_across_several_paths(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A declaration names one file, so it cannot be applied to a multi-path run."""
    relocations = (Relocation(name="_reject_scope", destination="CanonicalAddressRules"),)  # One declaration.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py", "other.py"], relocations)
    assert exit_code == 2  # A usage error, not a comparison result.
    assert "need exactly one path" in capsys.readouterr().out  # The reason is stated.


def test_run_fails_when_the_base_revision_is_unknown(repository: Path) -> None:
    """An unresolvable base revision is an input failure, never an empty base set (issue #111)."""
    assert SymbolTableComparator(repository_root=repository).run("no-such-revision", ["module.py"]) == 2  # Fails.


def test_run_fails_when_no_path_is_named(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Zero comparisons is never a success, so an empty path list exits 2."""
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", [])  # Nothing to compare.
    assert exit_code == 2  # A run that compared nothing must not pass.
    assert "no path was compared" in capsys.readouterr().out  # The reason is stated.


def test_run_fails_on_a_head_file_that_does_not_parse(repository: Path) -> None:
    """An unparseable head file is an unreadable input, so the run exits 2."""
    _write_work_tree(repository, "module.py", "def broken(:\n")  # A syntax error on the head side.
    assert SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"]) == 2  # Input failure.


def test_run_counts_a_new_file_names_as_added(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A file that the base lacks is explicit: it is named as new and every name counts as added."""
    _write_work_tree(repository, "fresh.py", "def fresh():\n    return 1\n")  # Absent at HEAD, present now.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["fresh.py"])  # Compare it.
    captured = capsys.readouterr().out  # Read the printed report.
    assert exit_code == 1  # An added name still blocks the sweep, as before.
    assert "fresh.py is new since HEAD" in captured  # The new-file treatment is stated.
    assert "added: fresh" in captured  # The added name is reported.


def test_run_fails_when_the_base_does_not_parse(repository: Path) -> None:
    """An unparseable base file is an unreadable input, so the run exits 2 instead of comparing a false set."""
    _git(repository, "rm", "-q", "module.py")  # Drop the valid seed from the index.
    (repository / "module.py").write_text("def broken(:\n", encoding="utf-8")  # The committed base is invalid.
    _git(repository, "add", "module.py")  # Stage the broken base.
    _git(repository, "commit", "-q", "-m", "broken base")  # Commit the revision that HEAD names.
    _write_work_tree(repository, "module.py", BASE_MODULE)  # A valid head side.
    assert SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"]) == 2  # Fail closed.


def _commit_base(repository: Path, text: str) -> None:
    """Commit the text as module.py so that HEAD holds it, for a relocation control."""
    (repository / "module.py").write_text(text, encoding="utf-8")  # The new base content.
    _git(repository, "add", "module.py")  # Stage the base content.
    _git(repository, "commit", "-q", "-m", "base variant")  # Commit the base revision that HEAD names.


def test_run_states_requested_and_compared_counts_on_success(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A clean run prints the requested and compared counts, so the result shows what was checked."""
    SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"])  # One clean comparison.
    assert "symbol_diff: requested 1 path(s), compared 1" in capsys.readouterr().out  # Counts on success.


def test_run_states_requested_and_compared_counts_on_partial_failure(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run with one unreadable path prints requested 2 and compared 1, and exits 2."""
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py", "absent.py"])
    assert exit_code == 2  # The unreadable path fails the run.
    assert "symbol_diff: requested 2 path(s), compared 1" in capsys.readouterr().out  # Counts on failure.


def test_run_states_zero_compared_when_no_path_is_named(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An empty path list prints requested 0 and compared 0, and exits 2."""
    assert SymbolTableComparator(repository_root=repository).run("HEAD", []) == 2  # Zero is never a pass.
    assert "symbol_diff: requested 0 path(s), compared 0" in capsys.readouterr().out  # Counts stated.


def test_run_fails_when_the_path_listing_cannot_be_read(
    repository: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed git listing is an unreadable base, so it exits 2 and never looks like a new file."""
    original = SymbolTableComparator._run_git  # Keep the real git call for every other command.

    def failing_listing(self: SymbolTableComparator, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        """Fail only the presence listing, and pass every other git command through."""
        if arguments[0] == "ls-tree":  # Only the listing that establishes absence fails.
            return subprocess.CompletedProcess(arguments, 128, stdout="", stderr="fatal: simulated")
        return original(self, arguments)  # Every other command runs for real.

    monkeypatch.setattr(SymbolTableComparator, "_run_git", failing_listing)  # Inject the failure.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"])
    captured = capsys.readouterr().out  # Read the decision output.
    assert exit_code == 2  # A failed read is never a clean result.
    assert "cannot list the paths of HEAD" in captured  # The failed listing is named.
    assert "is new since" not in captured  # A git error must not become a new file.


def test_relocation_rejects_a_moved_assignment(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A module-level assignment is not a function, so a method of the same name is not a verified move."""
    _commit_base(repository, "_helper = 1\n\n\ndef keep_public(value):\n    return value\n")  # Assignment base.
    _write_work_tree(
        repository,
        "module.py",
        "class Rules:\n    def _helper(self):\n        return 1\n\n\ndef keep_public(value):\n    return value\n",
    )  # The same name moved into a method.
    relocations = (Relocation(name="_helper", destination="Rules"),)  # A declaration for the assignment.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    captured = capsys.readouterr().out  # Read the decision output.
    assert exit_code == 1  # The unverified move blocks the sweep.
    assert "lost:  _helper" in captured  # The original loss stays visible.
    assert "relocation unverified: _helper is not a module-level function in base" in captured  # Reason stated.


def test_relocation_rejects_a_moved_import(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A module-level import is not a function, so a method of the same name is not a verified move."""
    _commit_base(repository, "from os import _helper\n\n\ndef keep_public(value):\n    return value\n")  # Import base.
    _write_work_tree(
        repository,
        "module.py",
        "class Rules:\n    def _helper(self):\n        return 1\n\n\ndef keep_public(value):\n    return value\n",
    )  # The same name moved into a method.
    relocations = (Relocation(name="_helper", destination="Rules"),)  # A declaration for the import.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    captured = capsys.readouterr().out  # Read the decision output.
    assert exit_code == 1  # The unverified move blocks the sweep.
    assert "lost:  _helper" in captured  # The original loss stays visible.
    assert "relocation unverified: _helper is not a module-level function in base" in captured  # Reason stated.


def test_relocation_accepts_a_moved_async_function(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An async def that moves into a method of the same name is a verified move, so the run exits 0."""
    _commit_base(
        repository, "async def _helper(value):\n    return value\n\n\ndef keep_public(value):\n    return value\n"
    )
    _write_work_tree(
        repository,
        "module.py",
        "class Rules:\n    async def _helper(self, value):\n        return value\n\n\n"
        "def keep_public(value):\n    return value\n",
    )  # The async function moved into a method.
    relocations = (Relocation(name="_helper", destination="Rules"),)  # A declaration for the async function.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"], relocations)
    assert exit_code == 0  # A verified async move is accepted.
    assert "relocated: _helper -> Rules" in capsys.readouterr().out  # The accepted move is named.


def test_run_passes_an_empty_new_file(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A new file with no module-level names is compared and reported clean, not skipped."""
    _write_work_tree(repository, "empty.py", "")  # New and empty.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["empty.py"])  # Compare it.
    assert exit_code == 0  # No name was lost or added.
    assert "no module-level name changed" in capsys.readouterr().out  # The clean result is stated.


IMPORT_HEAD = BASE_MODULE + "\nfrom component_selection import ComponentSelectionCli\n"  # A legitimate new import.


def test_run_fails_on_an_undeclared_import(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A new import with no declaration still fails the gate, as before."""
    _write_work_tree(repository, "module.py", IMPORT_HEAD)  # The import, undeclared.
    exit_code = SymbolTableComparator(repository_root=repository).run("HEAD", ["module.py"])  # No declaration.
    assert exit_code == 1  # The undeclared addition blocks the sweep.
    assert "added: ComponentSelectionCli" in capsys.readouterr().out  # The addition is reported.


def test_run_accepts_a_declared_intended_addition(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A declared import that the head adds is shown as a declared addition, so the run exits 0."""
    _write_work_tree(repository, "module.py", IMPORT_HEAD)  # The intended import.
    exit_code = SymbolTableComparator(repository_root=repository).run(
        "HEAD", ["module.py"], intended_additions=("ComponentSelectionCli",)
    )
    captured = capsys.readouterr().out  # Read the decision output.
    assert exit_code == 0  # The declared addition is explained.
    assert "accounted addition: ComponentSelectionCli (declared intended addition)" in captured  # Stays visible.
    assert "no unaccounted module-level name change" in captured  # Accurate clean line.
    assert "no module-level name changed" not in captured  # The table did change, so do not claim otherwise.


def test_run_keeps_a_removal_failing_beside_a_declared_addition(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared addition does not excuse a lost function, so the removal still exits 1."""
    head = "from component_selection import ComponentSelectionCli\n\n\ndef keep_public(value):\n    return value\n"
    _write_work_tree(repository, "module.py", head)  # Both private functions removed, one import added.
    exit_code = SymbolTableComparator(repository_root=repository).run(
        "HEAD", ["module.py"], intended_additions=("ComponentSelectionCli",)
    )
    captured = capsys.readouterr().out  # Read the decision output.
    assert exit_code == 1  # The unaccounted removal blocks the sweep.
    assert "lost:  _parse_canonical_address, _reject_scope" in captured  # Every removal is still named.


def test_run_fails_on_a_stale_intended_addition(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A declared addition that the head does not add is stale, so it fails instead of passing silently."""
    exit_code = SymbolTableComparator(repository_root=repository).run(
        "HEAD", ["module.py"], intended_additions=("NeverAdded",)
    )
    assert exit_code == 1  # A stale declaration must not linger.
    assert "stale intended addition: NeverAdded is not a new module-level name" in capsys.readouterr().out


def test_run_rejects_intended_additions_across_several_paths(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared addition names one file, so it cannot apply to a multi-path run."""
    exit_code = SymbolTableComparator(repository_root=repository).run(
        "HEAD", ["module.py", "other.py"], intended_additions=("ComponentSelectionCli",)
    )
    assert exit_code == 2  # A usage error, not a comparison result.
    assert "--relocate and --add need exactly one path" in capsys.readouterr().out  # Reason stated.


def test_cli_rejects_an_add_value_that_is_not_an_identifier() -> None:
    """The --add value must be a bare identifier, so a dashed name fails at parse time."""
    with pytest.raises(SystemExit) as failure:  # argparse exits with status 2 on a bad value.
        symbol_diff_main(["--base", "HEAD", "--add", "bad-name", "module.py"])  # One invalid value.
    assert failure.value.code == 2  # The parser rejected the value before any comparison.
