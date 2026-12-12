"""CLI entrypoint for `python -m misthelper_devtools.test_quality_analyzer` (T041).

Implements `TestQualityCLI` per specs/1019-test-quality-analyzer/contracts/cli.md.

This is US1 scope only: full audit run with report + summary output. Gate mode
and baseline logic (--gate, --write-baseline) land in T046+.

Pipeline:

    1. Parse CLI flags via argparse.
    2. Load config via ConfigLoader (ConfigError -> exit 2).
       With --changed-from, replace the roots with the changed test files
       (see changed_scope.py). When the Mist-API predicate excludes every one
       of them, scan every root instead. Stop early when no test file changed.
    3. Discover test files via TestFileDiscoverer.
    4. Import all 5 detector modules to trigger DetectorRegistry registration.
    5. For each discovered file:
         - Parse AST (SyntaxError -> ParseError record, non-fatal).
         - Check MistApiExcluder (unless --include-mist-api). Excluded -> SkippedFile.
         - Feed the parsed tree to every non-Untested detector.
    6. Call UntestedDetector.analyze() over all parsed non-excluded test files.
    7. Filter findings by --disable-rule and apply severity overrides.
    8. Build the Report; write JSON + Markdown to the requested output paths.
    9. Print the one-line stdout summary.
   10. Return 0 on success; 2 on any engine error.
"""

from __future__ import annotations  # Postponed annotations for cleaner typing.

import argparse  # Stdlib CLI parser (contract mandates argparse).
import ast  # Parses each discovered test file into an AST.
import logging  # Structured logging per Constitution Principle VII.
import sys  # sys.exit / sys.stderr for the module-run form.
from collections.abc import Mapping, Sequence  # Structural annotations for inputs and metrics.
from datetime import UTC, datetime  # UTC timestamp for --generated_at fallback.
from pathlib import Path  # Path arithmetic for outputs and discovery.

from misthelper_devtools.test_quality_analyzer import __version__ as _ENGINE_VERSION  # Report envelope.
from misthelper_devtools.test_quality_analyzer.baseline import (  # US2 baseline load/diff/write.
    BaselineDiffer,
    evaluate_gate,
)
from misthelper_devtools.test_quality_analyzer.changed_scope import (  # --changed-from scope selection.
    ChangedScopeError,
    ChangedScopeResolver,
)
from misthelper_devtools.test_quality_analyzer.config import ConfigError, ConfigLoader, RuleIdResolver  # Config loader.
from misthelper_devtools.test_quality_analyzer.detection import (
    Baseline,
    ConfigSnapshot,
    DetectorRegistry,
    Finding,
    ParseError,
    Report,
    SkippedFile,
)

# Import every detector module by reference so each one appends itself to DetectorRegistry on import.
# The tuple below both documents the registered detectors AND keeps the imports from being pruned by F401.
from misthelper_devtools.test_quality_analyzer.detection import missing_edge_case as _detector_missing_edge_case
from misthelper_devtools.test_quality_analyzer.detection import missing_failure_mode as _detector_missing_failure_mode
from misthelper_devtools.test_quality_analyzer.detection import tautological as _detector_tautological
from misthelper_devtools.test_quality_analyzer.detection import untested as _detector_untested
from misthelper_devtools.test_quality_analyzer.detection import weak_assertion as _detector_weak_assertion
from misthelper_devtools.test_quality_analyzer.detection.untested import UntestedDetector  # Cross-file detector.

# Reference all detector modules so their DetectorRegistry.append() side effects are guaranteed at import.
_REGISTERED_DETECTOR_MODULES = (
    _detector_missing_edge_case,
    _detector_missing_failure_mode,
    _detector_tautological,
    _detector_untested,
    _detector_weak_assertion,
)

from misthelper_devtools.test_quality_analyzer.discovery import (  # Discovery + Mist-API exclusion.
    MistApiExcluder,
    TestFileDiscoverer,
)
from misthelper_devtools.test_quality_analyzer.reporting import (  # Report + Markdown emitters.
    MarkdownRenderer,
    ReportBuilder,
)

_LOGGER = logging.getLogger(__name__)  # Module-scoped logger (name matches the CLI).
DEFAULT_BASELINE = ".github/test-quality-baseline.json"  # Each repository commits its own accepted findings.


class TestQualityCLI:
    """Test Quality Analyzer CLI orchestrator (T041 US1 scope)."""

    # -----------------------------------------------------------------------
    # Public entry point
    # -----------------------------------------------------------------------

    def run(self, argv: Sequence[str] | None = None) -> int:
        """Execute a single analyzer run. Return the process exit code."""
        # Parse CLI arguments up-front; argparse handles --help by raising SystemExit.
        args = self._parse_args(argv)  # Namespace of parsed CLI arguments.
        # Configure logging as the very first side effect so subsequent code emits records.
        self._configure_logging(args.log_level)  # Wire stderr handler at the requested level.
        _LOGGER.info("test_quality_analyzer starting; engine_version=%s", _ENGINE_VERSION)
        # Wrap the pipeline so any exception downgrades to exit 2 with a stderr message.
        try:
            return self._run_pipeline(args)  # Full US1 pipeline.
        except ConfigError as exc:
            # ConfigError maps to exit 2 per FR-021 / contracts/cli.md.
            _LOGGER.error("Configuration error: %s", exc)
            sys.stderr.write("test_quality_analyzer: config error: %s\n" % exc)
            return 2  # Engine error exit code.
        except OSError as exc:
            # IO / filesystem errors also map to exit 2 per the CLI contract.
            _LOGGER.error("IO error during analyzer run: %s", exc)
            sys.stderr.write("test_quality_analyzer: IO error: %s\n" % exc)
            return 2  # Engine error exit code.

    # -----------------------------------------------------------------------
    # Argument parsing
    # -----------------------------------------------------------------------

    def _parse_args(self, argv: Sequence[str] | None) -> argparse.Namespace:
        """Build the argparse parser and return the parsed Namespace."""
        # Build the parser with the exact flag surface documented in contracts/cli.md.
        parser = argparse.ArgumentParser(  # Program-scoped parser.
            prog="test_quality_analyzer",  # Matches the module path for --help.
            description="Static-analysis auditor for the MistHelper test suite.",
        )
        # --roots: repeatable path list; default `tests/` per contract.
        parser.add_argument(
            "--roots",
            nargs="+",  # One or more paths accepted.
            default=None,  # None means discover every tests directory in the repository.
            help="Test roots to analyze (default: every tests directory).",
        )
        # --config: path to the TOML config file.
        parser.add_argument(
            "--config",
            default=str(Path(__file__).resolve().parent / "config.toml"),
            help="Analyzer config TOML (default: the installed package config).",
        )
        # --baseline: path to baseline JSON, or empty string to disable. The package ships no baseline.
        parser.add_argument(
            "--baseline",
            default=DEFAULT_BASELINE,
            help='Baseline JSON path; "" disables baseline comparison (default: %s).' % DEFAULT_BASELINE,
        )
        # --report: path to write the JSON report to.
        parser.add_argument(
            "--report",
            default="test_quality_analyzer_output/report.json",
            help="Where to write the JSON report (default: test_quality_analyzer_output/report.json).",
        )
        # --summary: path to write the Markdown summary to.
        parser.add_argument(
            "--summary",
            default="test_quality_analyzer_output/summary.md",
            help="Where to write the Markdown summary (default: test_quality_analyzer_output/summary.md).",
        )
        # --gate: US2 -- exit 1 on new findings vs baseline. Mutually exclusive with --write-baseline.
        parser.add_argument(
            "--gate",
            action="store_true",  # Enables gate exit-code semantics per contracts/cli.md.
            help="Gate mode -- exit 1 if any new finding vs baseline, 2 on parse errors.",
        )
        # --write-baseline: US2 -- overwrite baseline with current findings and exit 0.
        parser.add_argument(
            "--write-baseline",
            action="store_true",  # Overwrite baseline path per contracts/cli.md.
            help="Overwrite baseline with current findings and exit 0.",
        )
        # --prune-baseline: issue #1769 -- drop entries the scan can no longer reach.
        parser.add_argument(
            "--prune-baseline",
            action="store_true",  # Rewrites the baseline without the stale entries.
            help="Drop stale baseline entries, keep every other entry, and exit 0.",
        )
        # --changed-from: scan only the test files that changed since a git revision.
        parser.add_argument(
            "--changed-from",
            default=None,  # Unset -> scan the roots.
            metavar="REVISION",
            help=(
                "Scan only the test files that changed between REVISION and HEAD. "
                "A change to a trigger path scans every root."
            ),
        )
        # --full-gate-path: repeatable trigger path for --changed-from.
        parser.add_argument(
            "--full-gate-path",
            action="append",  # Repeatable flag accumulates into a list.
            default=[],  # The baseline and the config are always trigger paths.
            metavar="PATH",
            help="With --changed-from, a change to PATH scans every root (may be repeated).",
        )
        # --disable-rule: repeatable rule id filter.
        parser.add_argument(
            "--disable-rule",
            action="append",  # Repeatable flag accumulates into a list.
            default=[],  # Empty default -- no rules disabled.
            metavar="RULE_ID",
            help="Runtime rule disable (may be repeated).",
        )
        # --include-mist-api: override the Mist-API exclusion for this run only.
        parser.add_argument(
            "--include-mist-api",
            action="store_true",  # Absent by default: predicate is active.
            help="Bypass Mist-API exclusion predicate for this run only.",
        )
        # --fixed-timestamp: freezes the report envelope timestamp for determinism tests.
        parser.add_argument(
            "--fixed-timestamp",
            default=None,  # Unset -> compute now(UTC) at report-build time.
            metavar="ISO8601",
            help="Fixed ISO-8601 UTC timestamp; used only by determinism tests.",
        )
        # --log-level: standard logging level name; forwarded to logging.getLevelName.
        parser.add_argument(
            "--log-level",
            default="INFO",  # Contract default.
            choices=("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG", "NOTSET"),
            help="Logging level (default: INFO).",
        )
        # Return the parsed namespace; argparse handles --help internally.
        return parser.parse_args(argv)  # SystemExit for --help / parse errors.

    # -----------------------------------------------------------------------
    # Logging plumbing
    # -----------------------------------------------------------------------

    def _configure_logging(self, level_name: str) -> None:
        """Wire a stderr handler at the requested level; idempotent across runs."""
        # Resolve the level name defensively; argparse choices already validated the input.
        level = logging.getLevelName(level_name)  # int or -1 sentinel.
        # Root logger is what pytest capture and console output both attach to.
        root = logging.getLogger()  # Root logger governs both our namespace and dependencies.
        root.setLevel(level if isinstance(level, int) else logging.INFO)
        # Skip re-adding a handler on repeat invocations (unit-test invocations reuse process).
        if root.handlers:
            return  # Idempotent -- previous run wired handlers already.
        # Attach a plain stderr handler; stdout is reserved for the one-line summary.
        handler = logging.StreamHandler(stream=sys.stderr)  # Contract: logs go to stderr.
        handler.setFormatter(  # ASCII-only single-line log format.
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"),
        )
        root.addHandler(handler)  # Register once per process.

    # -----------------------------------------------------------------------
    # Pipeline
    # -----------------------------------------------------------------------

    def _run_pipeline(self, args: argparse.Namespace) -> int:
        """Full US1+US2 pipeline; returns exit code (0/1/2 per contracts/cli.md)."""
        # Validate the mode flags up-front; more than one mode is invalid CLI usage.
        conflict = self._mode_conflict(args)  # None when at most one mode flag is set.
        if conflict is None:
            conflict = self._changed_scope_conflict(args)  # None when --changed-from fits the other options.
        if conflict is not None:
            sys.stderr.write(conflict)  # The contract puts the reason on stderr.
            return 2  # Invalid CLI usage per contract exit code 2.
        # 1. Load the config; ConfigError bubbles up to run() and maps to exit 2.
        _LOGGER.info("Loading config from %s", args.config)
        config_snapshot = ConfigLoader().load(Path(args.config))  # Immutable snapshot.
        # 1b. --changed-from: replace the roots with the changed test files, or stop when none changed.
        if args.changed_from is not None:
            scope_exit = self._apply_changed_scope(args, config_snapshot)  # None means the pipeline continues.
            if scope_exit is not None:
                return scope_exit  # No test file changed, or git cannot list the changes.
        # 2. Discover test files under the requested roots.
        roots = self._resolve_roots(args.roots)  # Roots as Path objects for discovery.
        _LOGGER.info("Discovering test files under %s", [str(r) for r in roots])
        test_files = TestFileDiscoverer().discover(roots)  # POSIX-normalized paths list.
        # 3. Parse every test file into an AST; segregate skipped vs analyzable.
        parsed_files, skipped, parse_errors = self._parse_and_partition(
            test_files=test_files,
            include_mist_api=args.include_mist_api,
            config_snapshot=config_snapshot,
        )
        skipped.extend(self._omitted_test_roots(roots))  # Make unmeasured test roots visible.
        skipped.extend(self._missing_root_skips(roots))  # Make explicit missing roots fail visibly.
        _LOGGER.info(
            "Parsed %s file(s); %s skipped; %s parse error(s)",
            len(parsed_files),
            len(skipped),
            len(parse_errors),
        )
        # 4. Run per-file detectors (everything except UntestedDetector).
        findings, detector_metrics = self._run_per_file_detectors(parsed_files)
        # 5. Run the cross-file UntestedDetector once against the parsed corpus and roots.
        untested_findings, untested_metrics = self._run_untested_detector(parsed_files, roots)  # Run cross-file rule.
        findings.extend(untested_findings)  # Merge cross-file findings into the shared report list.
        detector_metrics.update(untested_metrics)  # Merge cross-file scope proof into the guard-visible metrics.
        # 6. Apply --disable-rule filtering and config severity overrides.
        detected_findings = tuple(findings)  # Detector output before filters; stale and prune judge this set.
        findings = self._apply_config_filters(
            findings,
            disabled_rules=list(args.disable_rule),
            config_snapshot=config_snapshot,
        )
        _LOGGER.info("Total findings after config filters: %s", len(findings))
        # 7. Resolve baseline path (empty string disables baseline logic entirely).
        baseline_arg = str(args.baseline) if args.baseline is not None else ""
        baseline_enabled = baseline_arg != ""  # Empty string disables per contract.
        baseline_path = Path(baseline_arg) if baseline_enabled else None
        # 8. --write-baseline short-circuit: write findings, emit summary, exit 0.
        if args.write_baseline:
            if baseline_path is None:  # An empty --baseline leaves no path to write, so fail closed.
                sys.stderr.write(
                    "test_quality_analyzer: --write-baseline requires --baseline path\n",
                )
                return 2  # Invalid usage.
            BaselineDiffer().write(baseline_path, findings)  # Overwrite baseline in place.
            _LOGGER.info("Wrote baseline (%s findings) to %s", len(findings), baseline_path)
            # Still emit the standard report/summary/stdout artifacts for auditability.
            report = self._build_report(
                findings=findings,
                skipped=skipped,
                parse_errors=parse_errors,
                stale_baseline_entries=(),
                config_snapshot=config_snapshot,
                args=args,
                analyzed_files=[path.as_posix() for path, _tree, _source in parsed_files],
                detector_metrics=detector_metrics,
            )
            self._write_outputs(report=report, report_path=Path(args.report), summary_path=Path(args.summary))
            self._emit_detector_metrics(detector_metrics)  # Print scope proof before the contract summary.
            self._emit_stdout_summary(findings=findings, skipped=skipped, parse_errors=parse_errors)
            return 0  # --write-baseline always exits 0 per contract.
        # 9. Load baseline + compute diff/stale entries when enabled.
        diff = None  # BaselineDiff | None -- populated only when baseline is enabled.
        gate_evaluation = None  # GateEvaluation | None -- populated only in --gate mode.
        stale_entries: tuple[str, ...] = ()  # Absent-file advisory entries.
        if baseline_path is not None:  # Compare only when a baseline path exists; an empty path disables it.
            if args.gate:
                gate_evaluation = evaluate_gate(findings, baseline_path)  # Validate the required baseline first.
                if gate_evaluation.exit_code == 2:
                    sys.stderr.write(gate_evaluation.stderr_line)  # State why the gate cannot compare.
                    return 2  # Required gate inputs must fail closed.
                # A successful gate always carries a baseline and a diff, so fail closed when one is missing.
                if gate_evaluation.baseline is None or gate_evaluation.diff is None:
                    sys.stderr.write("test_quality_analyzer: the gate evaluation returned no baseline or diff\n")
                    return 2  # Engine error exit code.
                baseline = gate_evaluation.baseline  # Reuse the parsed baseline for stale-entry checks.
                diff = gate_evaluation.diff  # Reuse the tested diff for the final gate result.
            else:
                baseline = BaselineDiffer().load(baseline_path)  # Empty Baseline if file missing.
                diff = BaselineDiffer().diff(findings, baseline)  # Set-difference on canonical key.
            # Stale advisory cross-references baseline paths against scanned test paths.
            scanned_posix = {p.as_posix() for p, _t, _s in parsed_files}
            # Include skipped files too -- they were scanned even though excluded from detection.
            scanned_posix.update(s.file_path for s in skipped)
            stale_entries = BaselineDiffer().stale_entries(baseline, scanned_posix, detected_findings)
            # 9b. --prune-baseline rewrites the file without the stale entries (issue #1769).
            if args.prune_baseline:
                self._prune_baseline(baseline, scanned_posix, detected_findings, baseline_path)
                stale_entries = ()  # The rewritten file holds no stale entry.
        elif args.prune_baseline:
            # A prune needs a file to rewrite, so an empty --baseline is invalid usage.
            sys.stderr.write(
                'test_quality_analyzer: --prune-baseline requires --baseline (got "")\n',
            )
            return 2  # Invalid usage per contract exit code 2.
        # 10. Build the Report envelope with stale-baseline entries populated.
        report = self._build_report(
            findings=findings,
            skipped=skipped,
            parse_errors=parse_errors,
            stale_baseline_entries=stale_entries,
            config_snapshot=config_snapshot,
            args=args,
            analyzed_files=[path.as_posix() for path, _tree, _source in parsed_files],
            detector_metrics=detector_metrics,
        )
        # 11. Serialize + write both artifacts.
        self._write_outputs(report=report, report_path=Path(args.report), summary_path=Path(args.summary))
        # 12. Print the one-line stdout summary per contracts/cli.md.
        self._emit_detector_metrics(detector_metrics)  # Print scope proof for detector-specific guards.
        if args.gate:
            self._emit_gate_scope(files_checked=len(test_files), findings_checked=len(findings))  # Print scope counts.
        self._emit_stdout_summary(findings=findings, skipped=skipped, parse_errors=parse_errors)
        if any(item.reason == "missing_root" for item in skipped):  # Missing explicit roots make coverage invalid.
            sys.stderr.write("test_quality_analyzer: missing root skipped\n")  # State the skip failure.
            return 2  # Usage-error exit code.
        if failed_metric := self._zero_detector_scope_metric(  # Real runs must measure detector scope.
            roots,
            detector_metrics,
            explicit_roots=args.roots is not None,
        ):
            sys.stderr.write(
                "test_quality_analyzer: %s inspected zero real modules under: %s\n"
                % (failed_metric, ", ".join(root.as_posix() for root in roots)),  # Name each root that was searched.
            )
            return 2  # A guard that measures nothing is an engine failure.
        # 13. Gate-mode exit logic (FR-018 + contracts/cli.md).
        if args.gate:
            # Parse errors are fatal in gate mode per FR-018.
            if parse_errors:
                sys.stderr.write(
                    "test_quality_analyzer: %d parse error(s) in gate mode\n" % len(parse_errors),
                )
                return 2  # Engine error exit code.
            # diff is only None when baseline was disabled; without a baseline, gate has no comparator.
            if diff is None:
                sys.stderr.write(
                    'test_quality_analyzer: --gate requires --baseline (got "")\n',
                )
                return 2  # Invalid usage in gate mode without a baseline.
            if gate_evaluation is None:
                if baseline_path is None:  # A non-disabled gate always has a comparator path here.
                    sys.stderr.write('test_quality_analyzer: --gate requires --baseline (got "")\n')
                    return 2  # Invalid usage in gate mode without a baseline.
                gate_evaluation = evaluate_gate(findings, baseline_path)  # Defensive fallback for future callers.
            sys.stdout.write(gate_evaluation.stdout_line)  # Print the ratchet comparison result.
            if gate_evaluation.exit_code == 1:
                self._emit_new_gate_findings(diff.new_findings)  # Print enough detail to repair the baseline.
            _LOGGER.debug(
                "Gate result: new=%s removed=%s unchanged=%s",
                len(diff.new_findings),
                len(diff.removed_findings),
                diff.unchanged_count,
            )
            return gate_evaluation.exit_code  # Contract exit codes.
        # 14. Non-gate success exit.
        _LOGGER.debug("Analyzer run completed successfully")
        return 0  # Non-gate runs always exit 0 on a clean pipeline.

    # -----------------------------------------------------------------------
    # Mode helpers
    # -----------------------------------------------------------------------

    def _mode_conflict(self, args: argparse.Namespace) -> str | None:
        """Return an error line when the run asks for more than one mode."""
        # Each pair names the flag and states whether the caller set it.
        modes = (
            ("--gate", args.gate),  # Compare against the baseline.
            ("--write-baseline", args.write_baseline),  # Replace the baseline.
            ("--prune-baseline", args.prune_baseline),  # Clean the baseline.
        )
        # Keep the flags the caller set, because only those can conflict.
        selected = [name for name, enabled in modes if enabled]
        # One mode or no mode is valid, so the run continues.
        if len(selected) < 2:
            return None
        # More than one mode is invalid usage, so the message names each one.
        return "test_quality_analyzer: %s are mutually exclusive\n" % " and ".join(selected)

    def _changed_scope_conflict(self, args: argparse.Namespace) -> str | None:
        """Return an error line when --changed-from meets an option that it cannot scope."""
        if args.changed_from is None:  # The option is absent, so nothing can conflict.
            return None
        # --roots names the scope too, and a baseline rewrite from a partial scan drops real entries.
        clashes = (
            ("--roots", args.roots is not None),  # Two scope sources are ambiguous.
            ("--write-baseline", args.write_baseline),  # A partial scan must not replace the baseline.
            ("--prune-baseline", args.prune_baseline),  # A partial scan makes every other entry look stale.
        )
        selected = [name for name, enabled in clashes if enabled]  # Keep only the options the caller set.
        if not selected:  # --changed-from fits the rest of the command.
            return None
        return "test_quality_analyzer: --changed-from cannot be used with %s\n" % " or ".join(selected)

    def _apply_changed_scope(self, args: argparse.Namespace, config_snapshot: ConfigSnapshot) -> int | None:
        """Scope the run to the changed test files; return an exit code when the run must stop."""
        triggers = [*args.full_gate_path, str(args.baseline or ""), str(args.config)]  # Gate inputs always count.
        _LOGGER.info("Selecting the scan scope from the changes since %s", args.changed_from)  # Log before git.
        try:
            scope = ChangedScopeResolver(args.changed_from, triggers).resolve()  # Read the diff from git.
        except ChangedScopeError as exc:
            _LOGGER.error("Cannot list the changed files: %s", exc)  # Log the failed git call.
            sys.stderr.write("test_quality_analyzer: changed-file scope error: %s\n" % exc)
            return 2  # Fail closed: an unknown scope must not pass the gate.
        if scope.scans_every_root:  # A trigger path can change a finding in any test file.
            _LOGGER.info("%s changed, so the run scans every test root", scope.full_gate_trigger)
            return None  # Continue with the default roots.
        if scope.test_files:  # Scan the changed test files only.
            excluded_count = self._count_excluded_changed_tests(scope.test_files, args, config_snapshot)
            if excluded_count:  # A scope of excluded tests inspects no module, so widen it to every root.
                _LOGGER.info("The Mist-API predicate excludes each changed test file, so the run scans all test roots")
                sys.stdout.write(
                    "changed_scope: the Mist-API predicate excludes %d changed test file(s). "
                    "The run scans the full scope.\n" % excluded_count
                )
                return None  # args.roots stays unset, so the run scans every root.
            _LOGGER.info("Scanning %d changed test file(s)", len(scope.test_files))
            args.roots = list(scope.test_files)  # The discoverer accepts a file as a root.
            return None  # Continue with the scoped roots.
        return self._finish_empty_scope(args)  # No test file changed.

    def _count_excluded_changed_tests(
        self,
        test_files: Sequence[str],  # Changed test files, relative to the current directory.
        args: argparse.Namespace,  # Carries --include-mist-api, which lifts the exclusion.
        config_snapshot: ConfigSnapshot,  # The Mist-API predicate that the scan itself uses.
    ) -> int:
        """Return the changed test count when the Mist-API predicate excludes every one, else 0."""
        _LOGGER.info("Checking the Mist-API predicate for %d changed test file(s)", len(test_files))
        parsed_files, skipped, parse_errors = self._parse_and_partition(
            test_files=[Path(path) for path in test_files],  # Git reports each path relative to here.
            include_mist_api=args.include_mist_api,  # With the override, no changed test is excluded.
            config_snapshot=config_snapshot,
        )
        # An eligible or unparseable test keeps the changed scope, so the gate reports its findings or its error.
        excluded_count = 0 if parsed_files or parse_errors else len(skipped)
        _LOGGER.debug("Changed test files excluded by the Mist-API predicate: %d", excluded_count)
        return excluded_count

    def _finish_empty_scope(self, args: argparse.Namespace) -> int:
        """Print the zero summary for a run with no changed test file and return its exit code."""
        _LOGGER.info("No test file changed since %s", args.changed_from)  # Explain the empty scan.
        if not args.gate:  # An audit run prints only the summary line.
            self._emit_stdout_summary(findings=(), skipped=(), parse_errors=())
            return 0  # An empty audit is a clean run.
        if not args.baseline:  # The gate needs its comparator, even for an empty scan.
            sys.stderr.write('test_quality_analyzer: --gate requires --baseline (got "")\n')
            return 2  # Invalid usage in gate mode without a baseline.
        evaluation = evaluate_gate((), Path(args.baseline))  # Prove that the committed baseline still loads.
        if evaluation.exit_code == 2:  # A missing or damaged baseline fails closed.
            sys.stderr.write(evaluation.stderr_line)  # State why the gate cannot compare.
            return 2  # Engine error exit code.
        self._emit_gate_scope(files_checked=0, findings_checked=0)  # Show that the gate measured no file.
        self._emit_stdout_summary(findings=(), skipped=(), parse_errors=())  # Keep the summary shape.
        sys.stdout.write(evaluation.stdout_line)  # "gate: 0 new findings vs baseline".
        return evaluation.exit_code  # Zero, because no scanned file can hold a new finding.

    def _prune_baseline(
        self,
        baseline: Baseline,  # Baseline loaded from the baseline path.
        scanned_posix: set[str],  # Files that this scan read, as POSIX paths.
        findings: Sequence[Finding],  # Findings that this run produced.
        baseline_path: Path,  # File that the prune rewrites in place.
    ) -> None:
        """Rewrite the baseline without the entries that this scan no longer produces (issues #1769 and #94)."""
        # One differ serves both calls, because the class holds no state.
        differ = BaselineDiffer()
        # Keep each entry whose file the scan read and whose finding the scan still produces.
        retained = differ.prune(baseline, scanned_posix, findings)
        dropped = len(baseline.findings) - len(retained)
        # info-before names the file, so an operator can trace the write.
        _LOGGER.info("Pruning %s stale baseline entries from %s", dropped, baseline_path)
        # Write the canonical JSON array back to the same path.
        differ.write(baseline_path, retained)
        # The stdout line reports the count of removed entries, because the summary line omits it.
        sys.stdout.write("prune: dropped %d stale baseline entries\n" % dropped)
        # debug-after states the retained count for a quick log check.
        _LOGGER.debug("Baseline holds %s finding(s) after the prune", len(retained))

    def _build_report(
        self,
        findings: Sequence[Finding],  # Sequence[Finding] filtered + severity-overridden.
        skipped: Sequence[SkippedFile],  # Sequence[SkippedFile] Mist-API exclusions.
        parse_errors: Sequence[ParseError],  # Sequence[ParseError] non-fatal parse failures.
        stale_baseline_entries: tuple[str, ...],  # Absent-file paths from baseline.
        config_snapshot: ConfigSnapshot,  # ConfigSnapshot for envelope.
        args: argparse.Namespace,  # For timestamp + scanned roots.
        analyzed_files: Sequence[str],  # Test files read by detectors.
        detector_metrics: Mapping[str, int],  # Per-detector proof counts.
    ) -> Report:
        """Assemble the Report envelope; factored out for gate + write-baseline paths."""
        return ReportBuilder().build(
            findings=findings,
            skipped=skipped,
            parse_errors=parse_errors,
            stale_baseline_entries=stale_baseline_entries,
            config_snapshot=config_snapshot,
            engine_version=_ENGINE_VERSION,
            generated_at=self._resolve_timestamp(args.fixed_timestamp),
            scanned_roots=[root.as_posix() for root in self._resolve_roots(args.roots)],
            analyzed_files=analyzed_files,
            detector_metrics=detector_metrics,
        )

    def _resolve_roots(self, root_args: Sequence[str] | None) -> list[Path]:
        """Return explicit roots, or all repository test roots when absent."""
        if root_args is not None:  # The caller selected the measurement roots.
            return [Path(root) for root in root_args]  # Preserve existing explicit-root behavior.
        logger = _LOGGER  # Local alias keeps the log statements compact.
        logger.info("Discovering repository test roots")  # Log before repository root discovery.
        roots = self._repository_test_roots(Path.cwd())  # Find all supported test roots.
        logger.debug("Discovered %d repository test root(s)", len(roots))  # Log the root count.
        return roots or [Path("tests")]  # Fall back to the historic root if none exists.

    def _repository_test_roots(self, repo_root: Path) -> list[Path]:
        """Return tracked test root directories under the repository."""
        excluded = {".git", ".venv", "node_modules", "__pycache__"}  # Directories never measured.
        roots: list[Path] = []  # Accumulate discovered test directories.
        for path in repo_root.rglob("tests"):  # Find directories named tests anywhere under the repo.
            if path.is_dir() and not any(part in excluded for part in path.parts):  # Skip tool caches.
                roots.append(path)  # Keep this test root.
        return sorted(roots, key=lambda path: path.as_posix())  # Stabilize the root order.

    def _omitted_test_roots(self, roots: Sequence[Path]) -> list[SkippedFile]:
        """Return skip records for repository test roots outside the requested roots."""
        logger = _LOGGER  # Local alias keeps the log statements compact.
        logger.info("Checking for omitted repository test roots")  # Log before omission check.
        requested = {root.resolve() for root in roots if root.exists()}  # Compare absolute roots.
        skipped: list[SkippedFile] = []  # Accumulate omission records.
        for root in self._repository_test_roots(Path.cwd()):  # Check every repository test root.
            if root.resolve() not in requested and self._is_repo_test_root(root):  # Root was not requested.
                skipped.append(SkippedFile(root.as_posix(), "omitted_test_root", "test_root_discovery"))  # Record it.
        logger.debug("Found %d omitted repository test root(s)", len(skipped))  # Log the omission count.
        return skipped  # Return records for the report.

    def _missing_root_skips(self, roots: Sequence[Path]) -> list[SkippedFile]:
        """Return skip records for roots that do not exist."""
        _LOGGER.info("Checking for missing analyzer roots")  # Log before root validation.
        skipped = [  # Build one skip record per missing root.
            SkippedFile(root.as_posix(), "missing_root", "root_exists") for root in roots if not root.exists()
        ]
        _LOGGER.debug("Found %d missing analyzer root(s)", len(skipped))  # Log the validation result.
        return skipped  # Return missing-root records for the report.

    @staticmethod
    def _is_repo_test_root(root: Path) -> bool:
        """Return True for repository test roots, not analyzer fixture directories."""
        parts = set(root.parts)  # Use names, not separators, to stay portable.
        return "fixtures" not in parts and "tools" not in parts  # Fixture roots are deliberate test data.

    # -----------------------------------------------------------------------
    # Parse + partition step
    # -----------------------------------------------------------------------

    def _parse_and_partition(
        self,
        test_files: Sequence[Path],  # Paths returned by TestFileDiscoverer.
        include_mist_api: bool,  # When True, disable the Mist-API exclusion predicate.
        config_snapshot: ConfigSnapshot,  # ConfigSnapshot -- effective analyzer config.
    ) -> tuple[list[tuple[Path, ast.Module, str]], list[SkippedFile], list[ParseError]]:
        """Parse each file; return (analyzable triples, skipped records, parse errors)."""
        # Analyzable triples fed to detectors: (path, tree, source).
        parsed_files: list[tuple[Path, ast.Module, str]] = []  # Detector input list.
        # Skipped-file records included in the Report envelope.
        skipped: list[SkippedFile] = []  # Mist-API exclusions (unless overridden).
        # Non-fatal parse errors -- surfaced in the Report but do NOT halt the run.
        parse_errors: list[ParseError] = []  # SyntaxError records.
        # Build a MistApiExcluder once so we reuse a single instance per run.
        excluder = MistApiExcluder()  # Stateless; reusable across all files.
        # Iterate deterministically -- discover() already returned sorted results.
        for path in test_files:
            # Read the source text; OSError propagates to run() -> exit 2.
            source = path.read_text(encoding="utf-8")  # Full source (also used by detectors).
            # Parse to AST; capture SyntaxError as a non-fatal ParseError record.
            try:
                tree = ast.parse(source, filename=str(path))  # AST for detector consumption.
            except SyntaxError as exc:
                # ASCII-normalize the message text to keep JSON output ASCII-only.
                message = str(exc.msg) if exc.msg is not None else "syntax error"
                parse_errors.append(
                    ParseError(
                        file_path=path.as_posix(),  # POSIX-normalized path.
                        line_number=exc.lineno,  # May be None; ParseError tolerates it.
                        message=message,
                    ),
                )
                _LOGGER.warning("Skipping unparseable file %s: %s", path, exc)
                continue  # Move on -- the file cannot be analyzed further.
            # Mist-API exclusion check (unless the caller opted in via --include-mist-api).
            if not include_mist_api:
                skip = excluder.classify(
                    test_path=path,
                    tree=tree,
                    predicate=config_snapshot.mist_api_predicate,
                )
                if skip is not None:
                    skipped.append(skip)  # File is deliberately not analyzed.
                    continue  # Do not queue for per-file detectors.
            # File is analyzable: queue it for the detector loop.
            parsed_files.append((path, tree, source))
        return parsed_files, skipped, parse_errors

    # -----------------------------------------------------------------------
    # Detector orchestration
    # -----------------------------------------------------------------------

    def _run_per_file_detectors(
        self,
        parsed_files: Sequence[tuple[Path, ast.Module, str]],
    ) -> tuple[list[Finding], dict[str, int]]:
        """Run every registered per-file detector and return scope metrics."""
        # Per-file findings accumulator returned to the pipeline.
        findings: list[Finding] = []  # Grows one detector-file pair at a time.
        # Build the reduced registry: skip UntestedDetector -- it runs cross-file below.
        per_file_detectors = [d for d in DetectorRegistry if not isinstance(d, UntestedDetector)]
        self._reset_detector_inspection(per_file_detectors)  # Clear stale state on registry singletons.
        _LOGGER.info(
            "Running %s per-file detector(s) across %s file(s)",
            len(per_file_detectors),
            len(parsed_files),
        )
        # Iterate: for each parsed file, call detect() on every non-Untested detector.
        for path, tree, source in parsed_files:
            for detector in per_file_detectors:
                # Detectors may raise; surface as engine error rather than silent skip.
                findings.extend(detector.detect(path, tree, source))
        _LOGGER.debug("Per-file detector finding count: %s", len(findings))
        metrics = self._detector_metrics(per_file_detectors)  # Collect scope counts after the run.
        return findings, metrics  # Return findings and the proof that detectors measured files.

    def _reset_detector_inspection(self, detectors: Sequence[object]) -> None:
        """Reset detectors that expose per-run inspection state."""
        for detector in detectors:  # Registry instances can survive multiple in-process CLI tests.
            reset = getattr(detector, "reset_inspection", None)  # Look for the optional reset seam.
            if callable(reset):  # Only detectors with state implement the seam.
                reset()  # Clear stale inspection counts before this run.

    def _detector_metrics(self, detectors: Sequence[object]) -> dict[str, int]:
        """Return detector-specific proof metrics."""
        metrics: dict[str, int] = {}  # Accumulate metrics by stable key.
        for detector in detectors:  # Read optional metrics from each detector.
            counter = getattr(detector, "inspected_module_count", None)  # Missing-edge detector exposes this seam.
            if callable(counter):  # Detectors without the seam do not contribute.
                metrics[f"{detector.__class__.__name__}.inspected_modules"] = counter()  # Store the scope count.
        _LOGGER.debug("Detector metrics: %s", metrics)  # Log the final metric set.
        return metrics  # Return metrics for report and stdout output.

    def _run_untested_detector(
        self,
        parsed_files: Sequence[tuple[Path, ast.Module, str]],
        roots: Sequence[Path],
    ) -> tuple[list[Finding], dict[str, int]]:
        """Run UntestedDetector once and return findings with scope metrics."""
        # Resolve source paths before construction so test helper functions are not treated as source code.
        source_paths = self._untested_source_paths(roots)
        # Construct a fresh detector with the source paths selected for this CLI run.
        # The registry's default instance has an empty source_paths and thus emits nothing.
        detector = UntestedDetector(source_paths=source_paths)  # Late-binding of source roots.
        _LOGGER.info(
            "Running UntestedDetector across %s source root(s) against %s test file(s)",
            len(source_paths),
            len(parsed_files),
        )
        # analyze() records refs from every parsed test then emits deferred findings.
        findings = detector.analyze(test_files=list(parsed_files))  # Cross-file diff.
        _LOGGER.debug("Untested finding count: %s", len(findings))
        metrics = self._detector_metrics((detector,))  # Collect scope proof from the fresh cross-file detector.
        return findings, metrics  # Return findings and metrics so the guard sees UntestedDetector.

    def _untested_source_paths(self, roots: Sequence[Path]) -> list[Path]:
        """Return source paths for UntestedDetector without scanning pytest helper modules."""
        _LOGGER.info("Resolving source paths for untested public function analysis")  # Log before triage logic.
        fixture_roots = [root for root in roots if self._is_analyzer_fixture_root(root)]  # Preserve analyzer tests.
        if fixture_roots:  # Synthetic fixture roots intentionally model source-under-test files.
            _LOGGER.debug("Using %d analyzer fixture root(s) for untested analysis", len(fixture_roots))
            return fixture_roots  # Keep detector meta-tests and fixture contracts unchanged.
        _LOGGER.debug("Skipping untested analysis for %d pytest root(s)", len(roots))  # Explain the false-positive cut.
        return []  # Real pytest roots hold fixtures and hooks, not source-under-test declarations.

    @staticmethod
    def _is_analyzer_fixture_root(root: Path) -> bool:
        """Return True when a root is a synthetic analyzer fixture corpus."""
        parts = {part.lower() for part in root.parts}  # Normalize names without depending on path separators.
        corpus = {"test_quality_analyzer", "fixtures"}.issubset(parts)  # Name the corpus folders.
        return corpus and bool({"tools", "misthelper_devtools"} & parts)  # Accept the package and the old tree.

    # -----------------------------------------------------------------------
    # Post-detection filters
    # -----------------------------------------------------------------------

    def _apply_config_filters(
        self,
        findings: Sequence[Finding],
        disabled_rules: Sequence[str],  # From --disable-rule (repeatable).
        config_snapshot: ConfigSnapshot,  # Effective config snapshot for severity overrides.
    ) -> list[Finding]:
        """Drop disabled-rule findings and apply severity overrides from the config."""
        # Resolve each --disable-rule name, so an old name disables the detector rules that replaced it.
        resolver = RuleIdResolver()
        disabled_set = frozenset(rule_id for name in disabled_rules for rule_id in resolver.resolve(name))
        # Add the rules that the [rules] table of the config disables, so a config disable takes effect.
        disabled_set |= frozenset(rule_id for rule_id, enabled in config_snapshot.rules_enabled.items() if not enabled)
        # Load the severity override mapping from the immutable snapshot.
        severity_overrides = config_snapshot.severity_overrides  # rule_id -> Severity.
        # Rebuild the findings list applying both filters at once.
        filtered: list[Finding] = []  # Post-filter accumulator.
        for finding in findings:
            # Runtime disable check -- drop the whole record if the rule is disabled.
            if finding.rule_id in disabled_set:
                continue  # Filtered out per --disable-rule.
            # Apply severity override if present; otherwise keep the detector-supplied severity.
            new_severity = severity_overrides.get(finding.rule_id, finding.severity)
            if new_severity != finding.severity:
                # Rebuild the frozen dataclass with the overridden severity.
                finding = Finding(
                    category=finding.category,  # Unchanged.
                    rule_id=finding.rule_id,  # Unchanged.
                    severity=new_severity,  # Overridden per config.
                    file_path=finding.file_path,  # Unchanged.
                    line_number=finding.line_number,  # Unchanged.
                    explanation=finding.explanation,  # Unchanged.
                    remediation=finding.remediation,  # Unchanged.
                    heuristic=finding.heuristic,  # Unchanged.
                    related_source=finding.related_source,  # Unchanged.
                )
            filtered.append(finding)  # Retain the (possibly-overridden) finding.
        return filtered

    # -----------------------------------------------------------------------
    # Timestamp helper
    # -----------------------------------------------------------------------

    def _resolve_timestamp(self, fixed_timestamp: str | None) -> str:
        """Return the ISO-8601 UTC timestamp used in the report envelope."""
        # --fixed-timestamp wins outright when supplied (determinism test hook).
        if fixed_timestamp:
            return fixed_timestamp  # Trust the caller's ISO-8601 string.
        # Otherwise emit `now(UTC)` truncated to seconds precision, ISO-8601 with 'Z'.
        now = datetime.now(tz=UTC).replace(microsecond=0)  # Seconds precision.
        return now.isoformat().replace("+00:00", "Z")  # Canonical Z suffix per plan.md.

    # -----------------------------------------------------------------------
    # Output writers
    # -----------------------------------------------------------------------

    def _write_outputs(self, report: Report, report_path: Path, summary_path: Path) -> None:
        """Serialize Report to JSON + Markdown and write both artifacts to disk."""
        # Ensure the parent directories exist so first-run writes succeed.
        report_path.parent.mkdir(parents=True, exist_ok=True)  # Idempotent mkdir.
        summary_path.parent.mkdir(parents=True, exist_ok=True)  # Idempotent mkdir.
        _LOGGER.info("Writing JSON report to %s", report_path)
        # Canonical JSON text (trailing newline) from ReportBuilder.to_json().
        json_text = ReportBuilder().to_json(report)  # Deterministic serialization.
        report_path.write_text(json_text, encoding="utf-8")  # Overwrite in place.
        _LOGGER.info("Writing Markdown summary to %s", summary_path)
        # ASCII-only Markdown rendered by MarkdownRenderer.render().
        md_text = MarkdownRenderer().render(report)  # Human-readable summary.
        summary_path.write_text(md_text, encoding="utf-8")  # Overwrite in place.
        _LOGGER.debug("Output artifacts written: %s + %s", report_path, summary_path)

    # -----------------------------------------------------------------------
    # stdout summary
    # -----------------------------------------------------------------------

    def _emit_stdout_summary(
        self,
        findings: Sequence[Finding],
        skipped: Sequence[SkippedFile],
        parse_errors: Sequence[ParseError],
    ) -> None:
        """Write the one-line stdout summary mandated by contracts/cli.md."""
        # Bucket findings by severity for the (c/h/m/l) breakdown.
        buckets = {"critical": 0, "high": 0, "medium": 0, "low": 0}  # Zero-initialized counts.
        for finding in findings:
            buckets[finding.severity.value] += 1  # Increment the relevant bucket.
        # Compose the summary line per the exact format in the CLI contract.
        line = "test_quality_analyzer: %d findings (%d/%d/%d/%d), %d skipped, %d parse errors" % (
            len(findings),  # Total findings count.
            buckets["critical"],  # C bucket.
            buckets["high"],  # H bucket.
            buckets["medium"],  # M bucket.
            buckets["low"],  # L bucket.
            len(skipped),  # Skipped-file count.
            len(parse_errors),  # Parse-error count.
        )
        sys.stdout.write(line + "\n")  # Trailing newline for POSIX cleanliness.

    def _emit_detector_metrics(self, detector_metrics: Mapping[str, int]) -> None:
        """Write per-detector proof metrics to stdout."""
        for key, value in sorted(detector_metrics.items()):  # Stable order keeps command evidence repeatable.
            sys.stdout.write("detector_metric: %s=%d\n" % (key, value))  # Print one metric per line.

    def _emit_gate_scope(self, files_checked: int, findings_checked: int) -> None:
        """Write the ratchet gate scope counts to stdout."""
        sys.stdout.write(  # Print one stable line so CI logs prove the gate measured real input.
            "gate_scope: %d files checked, %d findings checked\n" % (files_checked, findings_checked),
        )

    def _emit_new_gate_findings(self, findings: Sequence[Finding]) -> None:
        """Write new gate findings to stdout for baseline repair."""
        for finding in findings[:20]:  # Cap the output so a bad baseline cannot flood CI logs.
            sys.stdout.write(  # Print identity fields that the baseline comparison uses.
                "gate_new: %s %s:%d %s\n"
                % (finding.rule_id, finding.file_path, finding.line_number, finding.explanation),
            )
        if len(findings) > 20:  # Report truncation so the operator knows more findings exist.
            sys.stdout.write("gate_new: %d additional findings not shown\n" % (len(findings) - 20))

    def _zero_detector_scope_metric(
        self,
        roots: Sequence[Path],
        metrics: Mapping[str, int],
        explicit_roots: bool,
    ) -> str | None:
        """Return the first detector metric that measured zero real modules."""
        if not any(self._is_real_repo_root(root) for root in roots):  # Fixture roots do not need real scope.
            return None  # Keep synthetic detector tests free to build empty scenarios.
        inspected_counts = [  # Read only scope metrics, not other future detector measurements.
            value for key, value in sorted(metrics.items()) if key.endswith(".inspected_modules")
        ]
        if explicit_roots:  # A scoped run can validly exercise only some detectors.
            total_inspected = sum(inspected_counts)  # Total scope proves the scoped run measured at least one module.
            return "detectors" if inspected_counts and total_inspected == 0 else None  # Fail only on zero total scope.
        return next(  # Report the first metric so stderr names the failing detector.
            (key for key, value in sorted(metrics.items()) if key.endswith(".inspected_modules") and value == 0),
            None,
        )

    def _is_real_repo_root(self, root: Path) -> bool:
        """Return True when the root is a real repository test root."""
        if not root.exists() or not self._is_repo_test_root(root):  # Missing or fixture roots do not enforce scope.
            return False  # Other checks report missing roots separately.
        try:
            root.resolve().relative_to(Path.cwd().resolve())  # Confirm the root lives inside this checkout.
            return True  # Repository roots must prove rule scope.
        except ValueError:
            return False  # Temporary external roots stay test fixtures.


def main(argv: Sequence[str] | None = None) -> int:
    """Module-level entry point delegating to TestQualityCLI.run()."""
    # Single TestQualityCLI instance per invocation -- no shared state to worry about.
    return TestQualityCLI().run(argv)  # Delegate all logic to the class.


# Module-run form: `python -m misthelper_devtools.test_quality_analyzer`.
if __name__ == "__main__":  # Only executes when the module is run directly.
    sys.exit(main())  # Bubble the return code up as the process exit code.
