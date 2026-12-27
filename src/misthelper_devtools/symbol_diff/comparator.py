"""The symbol table comparator.

Holds the ``SymbolTableComparator`` class and the ``SymbolDelta`` result record.
The class reads a base revision from git, reads the work tree from disk, and
reports the module-level names that the change lost and the names that it added.
"""

from __future__ import annotations  # Postponed annotations keep the type hints light.

import ast  # Parses source text and never runs it, so a broken file stays readable.
import logging  # Records each read and each comparison, per the action logging rule.
import shutil  # Resolves the git executable to an absolute path before the call.
import subprocess  # nosec B404 - The class queries git, and the call below uses shell=False.
from dataclasses import dataclass, field, replace  # Builds the immutable result record and copies it with changes.
from pathlib import Path  # Holds every path, so no code hardcodes a separator.

from misthelper_devtools.repository_root import resolve_repository_root  # One root answer for every tool here.

logger = logging.getLogger(__name__)  # Use a module logger so tests can identify this log source.

# The statement types that define a module-level name through a name attribute.
# An annotated assignment parses as ast.AnnAssign, not as ast.Assign. A tool that
# matches ast.Assign alone misses every annotated global, which is the exact
# defect that issue #1796 reports.
_DEFINITION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

# The statement types that define a method inside a class body.
_FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)

# A held git index lock or a credential prompt blocks a git call with no bound.
# This cap turns that stall into a clear message instead of a six-hour CI job.
_GIT_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class SymbolDelta:
    """One comparison result for one file."""

    path: str  # The repository path that the tool compared.
    lost: tuple[str, ...] = ()  # Names present in the base revision and absent now.
    added: tuple[str, ...] = ()  # Names absent in the base revision and present now.
    problems: tuple[str, ...] = ()  # Declared relocations that the head revision does not verify.
    relocated: tuple[str, ...] = ()  # Accepted moves, each shown as "NAME -> CLASS" in the report.
    accounted: tuple[tuple[str, str], ...] = ()  # (name, reason) pairs for added names that a declaration explains.

    def unaccounted_added(self) -> tuple[str, ...]:
        """Return the added names that no accepted declaration explains."""
        explained = {name for name, _reason in self.accounted}  # Names a verified declaration accounts for.
        return tuple(name for name in self.added if name not in explained)  # Only these fail the gate.


@dataclass(frozen=True)
class Relocation:
    """One declared move of a module-level function into a module-level class."""

    name: str  # The module-level function that the change moved.
    destination: str  # The module-level class that must hold a method of the same name.

    @classmethod
    def from_text(cls, text: str) -> Relocation:
        """Parse a NAME=CLASS declaration and reject any other shape."""
        name, separator, destination = text.partition("=")  # Split on the first equals sign only.
        if not separator or not name.isidentifier() or not destination.isidentifier():  # Both sides must be names.
            raise ValueError(f"expected NAME=CLASS with two identifiers, got {text!r}")  # Explain the expected shape.
        return cls(name=name, destination=destination)  # Build the immutable declaration.


@dataclass(frozen=True)
class BaseSnapshot:
    """The module-level names of one base file, and the subset that a def or async def binds."""

    names: set[str] = field(default_factory=set)  # Every module-level name, whatever binds it.
    functions: frozenset[str] = frozenset()  # Only the names that a top-level def or async def binds.


class SymbolTableComparator:
    """Compares the module-level symbol table of a base revision against the work tree."""

    def __init__(self, repository_root: Path | str | None = None) -> None:
        """Store the repository this comparator reads.

        Args:
            repository_root: The checkout to read. Omit it to search upward
                from the working directory for the nearest ``.git`` entry.
        """
        self.repository_root = resolve_repository_root(repository_root)  # Every read joins this root.
        logger.debug("The comparator reads the repository at %s", self.repository_root)  # Log the root.

    def collect_names(self, source: str, label: str) -> set[str] | None:
        """Return the module-level names in the source, or None when it does not parse."""
        logger.debug("Parsing the module-level symbol table of %s", label)  # Log before the parse.
        try:
            tree = ast.parse(source)  # ast.parse reads text, so an uncompilable file stays readable.
        except SyntaxError as error:  # Defect 2 of issue #1796 left a file that does not compile.
            print(f"symbol_diff: {label} line {error.lineno or 0}: {error.msg}")  # Name the file and line.
            logging.warning("Skipped %s because the source does not parse", label)  # Log after the failure.
            return None  # A caller reads None as "unreadable", not as "no names".
        names: set[str] = set()  # Accumulates the module-level names.
        for node in tree.body:  # Only a top-level statement defines a module-level name.
            names.update(self._names_of(node))  # Each statement contributes zero or more names.
        logger.debug("Collected %d module-level names from %s", len(names), label)  # Log after the parse.
        return names  # The caller compares this set against the other revision.

    def collect_function_names(self, source: str) -> frozenset[str]:
        """Return the module-level names that a top-level def or async def binds in the source."""
        tree = ast.parse(source)  # The caller already parsed this text, so it parses again without error.
        return frozenset(node.name for node in tree.body if isinstance(node, _FUNCTION_NODES))  # Functions only.

    def _run_git(self, arguments: list[str]) -> subprocess.CompletedProcess[str] | None:
        """Run one git command in the repository, or return None when git cannot run it."""
        git_path = shutil.which("git")  # Resolve an absolute path, so the call passes no bare name.
        if git_path is None:  # A host without git cannot supply any revision.
            print("symbol_diff: PATH holds no git executable")  # Tell the operator what is missing.
            return None  # The caller reports the unreadable input.
        try:
            return subprocess.run(  # nosec B603 - shutil.which resolved the path and the subcommand is a literal.
                [git_path, *arguments],  # A fixed argument list, so no shell parses the revision.
                capture_output=True,  # Capture the output text from stdout and stderr.
                text=True,  # Decode to str, because ast.parse reads text.
                check=False,  # The caller reads the return code and reports the failure itself.
                cwd=self.repository_root,  # Read the repository, not the caller working directory.
                timeout=_GIT_TIMEOUT_SECONDS,  # A credential prompt must not stall the gate forever.
            )
        except subprocess.TimeoutExpired:  # git held the pipe past the bound.
            # Name the bound, so the operator can tell a stall from a crash.
            print(f"symbol_diff: git {arguments[0]} passed {_GIT_TIMEOUT_SECONDS}s and was stopped")
            logging.warning("The git %s command passed the %ds bound", arguments[0], _GIT_TIMEOUT_SECONDS)
            return None  # The caller reports the unreadable input.

    def path_presence(self, revision: str, path: Path) -> bool | None:
        """Return whether the revision lists the exact path, or None when the listing cannot be read."""
        resolved = self._run_git(["rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}"])  # Confirm revision.
        if resolved is None or resolved.returncode != 0:  # An unknown revision must not look like a new file.
            print(f"symbol_diff: cannot resolve revision {revision}")  # Name the unresolved revision.
            return None  # The caller reports the unreadable base.
        logger.info("Listing the paths that %s holds", revision)  # Log before the listing.
        listing = self._run_git(["ls-tree", "-r", "-z", "--name-only", revision])  # Every path, as written.
        if listing is None or listing.returncode != 0:  # A failed listing is unreadable, never an absent file.
            print(f"symbol_diff: cannot list the paths of {revision}")  # Name the failed listing.
            return None  # The caller reports the unreadable base.
        entries = set(listing.stdout.split("\0"))  # Each NUL-terminated entry is one exact path.
        logger.debug("The revision %s lists %d path(s)", revision, len(entries))  # Log the listing size.
        return path.as_posix() in entries  # Exact string match, so no pattern or prefix can mislead.

    def read_revision(self, revision: str, path: Path) -> str | None:
        """Return the text of the path at the revision, or None when git cannot read it."""
        target = f"{revision}:{path.as_posix()}"  # git wants a forward-slash path on every platform.
        logger.info("Reading %s from git", target)  # Log before the read.
        completed = self._run_git(["show", target])  # Read the blob, never the work tree.
        if completed is None or completed.returncode != 0:  # A missing git, a stall, or a bad target stops the read.
            print(f"symbol_diff: cannot read {target}")  # Name the unreadable target.
            logger.warning("The git show command failed for %s", target)  # Log after the failure.
            return None  # The caller treats the input as unreadable.
        logger.debug("Read %d characters from %s", len(completed.stdout), target)  # Log after the read.
        return completed.stdout  # The caller parses this text.

    def _base_snapshot(self, base: str, path: Path) -> BaseSnapshot | None:
        """Return the base names and functions, an empty snapshot for a new file, or None when unreadable."""
        presence = self.path_presence(base, path)  # Separate an absent new file from an unreadable revision.
        if presence is None:  # The revision itself could not be read, so no base set exists.
            return None  # The caller fails the run.
        if not presence:  # A file that the base lacks is new, so each of its names counts as added.
            print(f"symbol_diff: {path.as_posix()} is new since {base}; its names count as added")  # Say so.
            return BaseSnapshot()  # An empty snapshot makes every module-level name an added name.
        base_source = self.read_revision(base, path)  # The base text comes from git, not from disk.
        if base_source is None:  # An unreadable blob must never become an empty base set.
            return None  # The caller fails the run.
        names = self.collect_names(base_source, f"{base}:{path.as_posix()}")  # Names before the change.
        if names is None:  # An unparseable base yields no trusted set.
            return None  # The caller fails the run.
        return BaseSnapshot(names=names, functions=self.collect_function_names(base_source))  # Both kinds.

    def compare(self, base_names: set[str], head_names: set[str], path: str) -> SymbolDelta:
        """Return the names that the change lost and the names that it added."""
        logger.debug("Comparing the symbol table of %s", path)  # Log before the comparison.
        lost = tuple(sorted(base_names - head_names))  # A lost name is the defect of issue #1796.
        added = tuple(sorted(head_names - base_names))  # An added name can shadow an import.
        logger.info("Found %d lost and %d added names in %s", len(lost), len(added), path)  # Log after.
        return SymbolDelta(path=path, lost=lost, added=added)  # The report method prints this record.

    def report(self, deltas: list[SymbolDelta]) -> int:
        """Print every delta and return 1 when any file lost a name, added an unaccounted name, or failed a move."""
        shown = [
            delta for delta in deltas if delta.lost or delta.added or delta.problems or delta.relocated
        ]  # Skip quiet files.
        for delta in shown:  # One group of lines for each file keeps the output readable.
            print(f"symbol_diff: {delta.path}")  # Name the file before its names.
            print(f"  lost:  {', '.join(delta.lost) or '(none)'}")  # A lost name blocks the sweep.
            print(f"  added: {', '.join(delta.added) or '(none)'}")  # Every added name is shown, accounted or not.
            for name, reason in delta.accounted:  # An added name that a declaration explains is named as such.
                print(f"  accounted addition: {name} ({reason})")  # Keep it visible, with its reason.
            for move in delta.relocated:  # Every accepted move is named, so no move passes silently.
                print(f"  relocated: {move} (method present in head; behavior not verified)")  # State the limit.
            for problem in delta.problems:  # Each failed declaration names its own reason.
                print(f"  problem: {problem}")  # State why the declared move was not accepted.
        if not shown:  # Every compared file holds the same module-level names.
            print("symbol_diff: no module-level name changed")  # State the clean result plainly.
            return 0  # Exit code 0 lets the sweep continue.
        if not any(
            delta.lost or delta.unaccounted_added() or delta.problems for delta in shown
        ):  # Only accounted changes.
            print("symbol_diff: no unaccounted module-level name change")  # Never claim an unchanged table here.
            return 0  # Accepted moves and their accounted additions do not block the sweep.
        logger.info("Reported a symbol table change in %d file(s)", len(shown))  # Log the outcome.
        return 1  # Exit code 1 stops a sweep that changed the symbol table without accounting.

    def run(
        self,
        base: str,
        paths: list[str],
        relocations: tuple[Relocation, ...] = (),
        intended_additions: tuple[str, ...] = (),
    ) -> int:
        """Compare every path against the base revision and return the process exit code.

        Exit code 2 marks an input or usage failure. It wins over a clean or changed report,
        because a comparison that did not run cannot prove that the symbol table is intact.
        """
        if base.startswith("-"):  # A dash-led value reads as a git option, so it is a usage error.
            print("symbol_diff: the base revision must not start with a dash")  # Name the rule.
            self._summary(len(paths), 0)  # Report the counts even for a usage error.
            return 2  # Exit code 2 marks a usage error.
        if (relocations or intended_additions) and len(paths) != 1:  # A declaration names one file only.
            print("symbol_diff: --relocate and --add need exactly one path")  # Name the usage error.
            self._summary(len(paths), 0)  # Report the counts even for a usage error.
            return 2  # Exit code 2 marks a usage error, not a comparison result.
        logger.info("Comparing %d path(s) against base revision %s", len(paths), base)  # Log before.
        deltas: list[SymbolDelta] = []  # Collects each comparison that completed.
        for name in paths:  # Each path is compared or counted as unreadable, and none is dropped silently.
            delta = self._inspect(base, Path(name), relocations, intended_additions)  # Compare one path.
            if delta is not None:  # A None result already printed the reason.
                deltas.append(delta)  # Keep the completed comparison.
        unreadable = len(paths) - len(deltas)  # Each path that did not compare counts as a failure.
        logger.debug("Collected %d comparable delta(s), %d unreadable", len(deltas), unreadable)  # Log after.
        self._summary(len(paths), len(deltas))  # Always state how many paths were requested and compared.
        if not deltas:  # Zero comparisons is never a success, even when paths were named.
            print("symbol_diff: no path was compared")  # State why the run fails.
            return 2  # Exit code 2 marks an input failure.
        exit_code = self.report(deltas)  # Print every comparison that did complete.
        if unreadable:  # One unreadable input fails the run after the completed comparisons print.
            print(f"symbol_diff: {unreadable} of {len(paths)} path(s) could not be compared")  # Name the count.
            return 2  # Exit code 2 marks an input failure.
        return exit_code  # The report method owns the 0 and 1 results.

    def _summary(self, requested: int, compared: int) -> None:
        """Print the requested and compared path counts, so a partial run is never mistaken for a full one."""
        print(f"symbol_diff: requested {requested} path(s), compared {compared}")  # One line on every run.

    def _inspect(
        self,
        base: str,
        path: Path,
        relocations: tuple[Relocation, ...],
        intended_additions: tuple[str, ...],
    ) -> SymbolDelta | None:
        """Return the delta for one path, or None when either side cannot be read or parsed."""
        head_source = self._read_worktree(path)  # The head text comes from the work tree, read first.
        if head_source is None:  # A missing head file must not be reported as a new file.
            return None  # The reason is already printed, and the run counts this path as unreadable.
        base_side = self._base_snapshot(base, path)  # None when the base is unreadable or does not parse.
        if base_side is None:  # One side is missing, so no comparison is honest.
            return None  # The reason is already printed, and the run counts this path as unreadable.
        head_names = self.collect_names(head_source, path.as_posix())  # Names after the change.
        if head_names is None:  # A head file that does not parse yields no trusted set.
            return None  # The collect_names method already named the file and the line.
        delta = self.compare(base_side.names, head_names, path.as_posix())  # Both sides parsed, so compare them.
        moved = self.apply_relocations(delta, head_source, relocations, base_side)  # Only verified moves count.
        return self.apply_intended_additions(moved, intended_additions)  # Then account for each declared addition.

    def collect_class_methods(self, source: str, class_name: str) -> set[str] | None:
        """Return the method names of a module-level class, or None when no such class exists."""
        tree = ast.parse(source)  # The caller already parsed this text, so it parses again without error.
        for node in tree.body:  # Only a top-level statement can define a module-level class.
            if isinstance(node, ast.ClassDef) and node.name == class_name:  # The declared destination class.
                return {member.name for member in node.body if isinstance(member, _FUNCTION_NODES)}  # Methods only.
        return None  # The class is absent, so no move can land in it.

    def apply_relocations(
        self,
        delta: SymbolDelta,
        head_source: str,
        relocations: tuple[Relocation, ...],
        base_side: BaseSnapshot,
    ) -> SymbolDelta:
        """Remove each verified move from the lost and added names and report each failed declaration."""
        logger.info("Verifying %d declared relocation(s) in %s", len(relocations), delta.path)  # Log before.
        lost = set(delta.lost)  # Mutable copy, so an accepted move can leave the lost set.
        added = set(delta.added)  # Added names stay visible; only the accounting below changes.
        problems = list(delta.problems)  # Keep the problems that the comparison already holds.
        accepted: list[str] = []  # Each verified move, named for the report.
        destinations: set[str] = set()  # Classes that an accepted move explains, for the accounted-addition list.
        for relocation in relocations:  # Each declaration stands on its own and is verified alone.
            problem = self._relocation_problem(relocation, lost, head_source, base_side)  # Check the declared move.
            if problem is None:  # The head revision holds the method in the destination class.
                lost.discard(relocation.name)  # The name did not vanish, so it is not lost.
                destinations.add(relocation.destination)  # Mark the destination as explained by this move.
                accepted.append(f"{relocation.name} -> {relocation.destination}")  # Keep the move visible.
            else:  # A declaration that the head does not support is a failure, not a skip.
                problems.append(problem)  # Record the reason for the report.
        logger.debug("Verified relocations leave %d lost and %d added name(s)", len(lost), len(added))  # Log after.
        return SymbolDelta(
            path=delta.path,
            lost=tuple(sorted(lost)),
            added=tuple(sorted(added)),
            problems=tuple(problems),
            relocated=tuple(accepted),
            accounted=tuple((name, "destination of a verified relocation") for name in sorted(destinations & added)),
        )  # Return the adjusted record for the report.

    def apply_intended_additions(self, delta: SymbolDelta, intended: tuple[str, ...]) -> SymbolDelta:
        """Account for each declared addition that the head adds, and fail each one that it does not add."""
        logger.info("Verifying %d declared intended addition(s) in %s", len(intended), delta.path)  # Log before.
        accounted = list(delta.accounted)  # Keep the accounted names that a move already explained.
        problems = list(delta.problems)  # Keep the problems that the earlier checks already hold.
        explained = {name for name, _reason in accounted}  # Names that a move or an earlier declaration covers.
        for name in intended:  # Each declaration stands on its own.
            if name not in delta.added:  # The head does not add this name, so the declaration is stale.
                problems.append(f"stale intended addition: {name} is not a new module-level name")  # Say why.
            elif name not in explained:  # A new name that no earlier check accounted for.
                accounted.append((name, "declared intended addition"))  # Keep the addition visible as declared.
                explained.add(name)  # Stop a duplicate declaration from listing the name twice.
        logger.debug("Declared additions leave %d accounted and %d problem(s)", len(accounted), len(problems))  # Log.
        return replace(delta, accounted=tuple(accounted), problems=tuple(problems))  # Return the adjusted record.

    def _relocation_problem(
        self, relocation: Relocation, lost: set[str], head_source: str, base_side: BaseSnapshot
    ) -> str | None:
        """Return why a declared move is not verified, or None when the head holds the method."""
        if relocation.name not in lost:  # The base name survived at module level, so the declaration is stale.
            return f"stale relocation: {relocation.name} is not a lost name"  # Ask the operator to drop it.
        if relocation.name not in base_side.functions:  # Only a def or async def can move into a method.
            return f"relocation unverified: {relocation.name} is not a module-level function in base"  # Say why.
        members = self.collect_class_methods(head_source, relocation.destination)  # Read the destination class.
        if members is None:  # No module-level class of that name exists in the head revision.
            return f"relocation unverified: class {relocation.destination} is absent"  # Name the missing class.
        if relocation.name not in members:  # The class exists, but the function was not moved into it.
            return f"relocation unverified: {relocation.name} is not a method of {relocation.destination}"  # Name it.
        return None  # The head revision holds the method in the destination class.

    def _read_worktree(self, path: Path) -> str | None:
        """Return the work tree text of the path, or None when the read fails."""
        logger.debug("Reading %s from the work tree", path.as_posix())  # Log before the read.
        absolute = path if path.is_absolute() else self.repository_root / path  # Match the git side.
        try:
            return absolute.read_text(encoding="utf-8")  # UTF-8 matches the project source encoding.
        except OSError as error:  # A deleted path or a permission error reaches this branch.
            print(f"symbol_diff: cannot read {path.as_posix()}: {error}")  # Name the unreadable path.
            return None  # The caller skips this file.

    def _names_of(self, node: ast.stmt) -> set[str]:
        """Return the module-level names that one top-level statement defines."""
        if isinstance(node, _DEFINITION_NODES):  # A function, an async function, or a class.
            return {node.name}  # Each of the three node types carries one name attribute.
        if isinstance(node, (ast.Import, ast.ImportFrom)):  # An import binds a name at module level.
            return {alias.asname or alias.name.split(".")[0] for alias in node.names}  # Bind the root name.
        if isinstance(node, ast.AnnAssign):  # An annotated assignment, such as NAME: bool = False.
            return self._target_names([node.target])  # One target only, per the Python grammar.
        if isinstance(node, ast.Assign):  # A plain assignment, such as NAME = False.
            return self._target_names(node.targets)  # A chained assignment carries several targets.
        return set()  # Any other statement defines no module-level name.

    def _target_names(self, targets: list[ast.expr]) -> set[str]:
        """Return the bound names inside an assignment target list."""
        names: set[str] = set()  # Accumulates the bound names.
        for target in targets:  # A target list holds one entry for each chained assignment.
            if isinstance(target, ast.Name):  # The common case binds one plain name.
                names.add(target.id)  # Record the bound name.
            elif isinstance(target, (ast.Tuple, ast.List)):  # An unpacking target binds several names.
                names.update(self._target_names(list(target.elts)))  # Recurse into the nested targets.
        return names  # The caller adds these names to the module set.
