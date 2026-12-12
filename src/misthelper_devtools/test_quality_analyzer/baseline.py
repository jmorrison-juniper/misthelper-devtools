"""BaselineDiffer (T046): load, diff, and write baseline finding sets.

Baseline serialization is a canonical JSON *array* of finding objects
(no envelope), per FR-012 + data-model.md §Relationships. Diffing is a
set-difference on the canonical five-tuple key
``(category, rule_id, file_path, line_number, explanation)`` -- severity
and remediation are deliberately excluded so retuning them does not
invalidate the baseline.

Stale-baseline advisory (FR-019) is computed by cross-referencing baseline
`file_path` values against the working-tree files that were actually
scanned; entries that name absent files are returned separately.
``prune`` drops those entries, so a stale entry cannot stay in the file
forever (issue #1769).
"""

from __future__ import annotations  # Postponed annotations for cleaner typing.

import json  # Stdlib JSON emitter / parser -- no third-party JSON library.
import logging  # Principle VII structured logging.
from collections.abc import Iterable  # Iterable annotation for canonical inputs.
from dataclasses import dataclass  # Frozen result object for gate decisions.
from pathlib import Path  # Filesystem primitives for load/write.
from typing import Any  # Baseline JSON values are heterogeneous until validated.

from misthelper_devtools.test_quality_analyzer.detection import (  # Shared type layer.
    Baseline,
    BaselineDiff,
    Category,
    Finding,
    Severity,
)

_LOGGER = logging.getLogger(__name__)  # Module-scoped logger.


@dataclass(frozen=True, slots=True)
class GateEvaluation:
    """Decision record for the ratchet gate exit code and output text."""

    exit_code: int  # Shell exit code for the gate decision.
    stdout_line: str = ""  # Line to print on stdout when the gate reaches a comparison.
    stderr_line: str = ""  # Line to print on stderr when the gate cannot compare.
    baseline: Baseline | None = None  # Parsed baseline, when the file loaded correctly.
    diff: BaselineDiff | None = None  # Finding diff, when the comparison completed.


def _canonical_key(finding: Finding) -> tuple[str, str, str, int, str]:
    """Return the five-tuple identity used for baseline set-difference."""
    # Category and severity round-trip via .value so the key is JSON-friendly.
    return (
        finding.category.value,  # Category name string.
        finding.rule_id,  # Rule id string.
        finding.file_path,  # POSIX file path.
        finding.line_number,  # 1-based line.
        finding.explanation,  # Explanation text (stable across severity retunes).
    )


class BaselineDiffer:
    """Load, diff, and write baseline snapshots of Finding tuples."""

    def load(self, path: Path, require_existing: bool = False) -> Baseline:
        """Return a Baseline parsed from `path`; empty baseline if file missing."""
        # Missing baseline -> empty baseline (caller decides whether that's an error).
        if not path.exists():
            if require_existing:
                raise FileNotFoundError("Baseline file %s does not exist" % path)
            _LOGGER.info("Baseline file %s does not exist; treating as empty", path)
            return Baseline(findings=())
        # Read once as UTF-8 text; JSON parser handles any byte-order marks below.
        text = path.read_text(encoding="utf-8")
        # Parse the JSON payload; malformed JSON surfaces as ValueError.
        payload = json.loads(text)
        # Baseline files must be a JSON array of finding objects.
        if not isinstance(payload, list):
            raise ValueError(
                "Baseline at %s must be a JSON array of findings; got %s" % (path, type(payload).__name__),
            )
        # Deserialize each object into a Finding dataclass instance.
        findings = tuple(self._finding_from_dict(obj) for obj in payload)
        _LOGGER.debug("Loaded %s findings from baseline %s", len(findings), path)
        return Baseline(findings=findings)

    def diff(
        self,
        current: Iterable[Finding],  # Current run's findings, any order.
        baseline: Baseline,  # Committed baseline snapshot.
    ) -> BaselineDiff:
        """Return a BaselineDiff of `current` vs `baseline` on the canonical key."""
        # info-before per Principle VII.
        _LOGGER.info("Diffing current findings against baseline")
        # Materialize current as tuple so it can be iterated twice.
        current_tuple = tuple(current)  # Freeze the iterable.
        # Build canonical-key sets for O(1) membership tests.
        current_keys = {_canonical_key(f): f for f in current_tuple}
        baseline_keys = {_canonical_key(f): f for f in baseline.findings}
        # Set differences produce the new / removed / unchanged partitions.
        new_key_set = current_keys.keys() - baseline_keys.keys()
        removed_key_set = baseline_keys.keys() - current_keys.keys()
        unchanged_keys = current_keys.keys() & baseline_keys.keys()
        # Map keys back to Finding objects so callers can print details.
        new_findings = tuple(
            sorted(
                (current_keys[k] for k in new_key_set),
                key=_canonical_key,
            )
        )
        removed_findings = tuple(
            sorted(
                (baseline_keys[k] for k in removed_key_set),
                key=_canonical_key,
            )
        )
        # debug-after with counts for quick log skimming.
        _LOGGER.debug(
            "Diff result: new=%s removed=%s unchanged=%s",
            len(new_findings),
            len(removed_findings),
            len(unchanged_keys),
        )
        return BaselineDiff(
            new_findings=new_findings,
            removed_findings=removed_findings,
            unchanged_count=len(unchanged_keys),
        )

    def write(self, path: Path, findings: Iterable[Finding]) -> None:
        """Serialize `findings` to `path` as a canonical JSON array (no envelope)."""
        _LOGGER.info("Writing baseline to %s", path)
        # Materialize once so we can log the count and iterate a single pass.
        findings_tuple = tuple(findings)
        # Convert each Finding into the schema-conformant dict shape.
        payload = [self._finding_to_dict(f) for f in findings_tuple]
        # Canonical dumps configuration matches ReportBuilder.to_json for parity.
        text = json.dumps(
            payload,
            ensure_ascii=True,  # ASCII-safe output (Principle IV).
            indent=2,  # Two-space indent per reporting contract.
            sort_keys=True,  # Deterministic key order inside each finding.
            separators=(",", ": "),  # Match reference formatting exactly.
        )
        # Ensure the parent directory exists so write_text does not raise.
        path.parent.mkdir(parents=True, exist_ok=True)
        # Trailing newline so POSIX tools see the file as line-terminated.
        # newline="\n" holds the LF ending on Windows, so the tracked file stays
        # byte-identical on both platforms and the diff shows the findings only.
        path.write_text(text + "\n", encoding="utf-8", newline="\n")
        _LOGGER.debug("Wrote %s findings to baseline %s", len(findings_tuple), path)

    def stale_entries(
        self,
        baseline: Baseline,  # Baseline whose entries to audit.
        scanned_files: Iterable[str],  # POSIX paths of files actually scanned this run.
        current: Iterable[Finding],  # Findings that this run produced.
    ) -> tuple[str, ...]:
        """Return the stale baseline entries: absent files, and findings that the scan no longer produces."""
        # Snapshot the scanned set for O(1) membership tests.
        scanned_set = set(scanned_files)
        # Collect distinct baseline paths not present in the scanned set.
        stale_paths = {f.file_path for f in baseline.findings if f.file_path not in scanned_set}
        # Describe each resolved finding by its file, line, and rule, so an operator can find it.
        resolved = {
            f"{f.file_path}:{f.line_number} {f.rule_id}" for f in self.resolved_findings(baseline, scanned_set, current)
        }
        # Sort for deterministic output ordering.
        return tuple(sorted(stale_paths | resolved))

    def resolved_findings(
        self,
        baseline: Baseline,  # Baseline whose findings to audit.
        scanned_files: Iterable[str],  # POSIX paths of files actually scanned this run.
        current: Iterable[Finding],  # Findings that this run produced.
    ) -> tuple[Finding, ...]:
        """Return the baseline findings in a scanned file that this run no longer produces (issue #94)."""
        # Snapshot the scanned set and the current identities for O(1) membership tests.
        scanned_set = set(scanned_files)
        current_keys = {_canonical_key(f) for f in current}
        # Keep a finding only when its file was scanned and no current finding matches its identity.
        resolved = tuple(
            sorted(
                (f for f in baseline.findings if f.file_path in scanned_set and _canonical_key(f) not in current_keys),
                key=_canonical_key,
            )
        )
        return resolved

    def prune(
        self,
        baseline: Baseline,  # Baseline to filter.
        scanned_files: Iterable[str],  # POSIX paths of files actually scanned this run.
        current: Iterable[Finding],  # Findings that this run produced.
    ) -> tuple[Finding, ...]:
        """Return the baseline findings that the scan still produces in a scanned file (issues #1769 and #94)."""
        # Snapshot the scanned set and the current identities for O(1) membership tests.
        scanned_set = set(scanned_files)
        current_keys = {_canonical_key(f) for f in current}
        # info-before names the work, per Principle VII.
        _LOGGER.info("Pruning the baseline against %s scanned file(s)", len(scanned_set))
        # Keep each finding whose file was scanned and whose identity this run still produces.
        retained = tuple(
            f for f in baseline.findings if f.file_path in scanned_set and _canonical_key(f) in current_keys
        )
        # debug-after states how many findings survived the prune.
        _LOGGER.debug(
            "Prune kept %s of %s baseline finding(s)",
            len(retained),
            len(baseline.findings),
        )
        return retained

    # --- Internal helpers ---------------------------------------------------

    def _finding_to_dict(self, finding: Finding) -> dict[str, object]:
        """Convert a Finding to the schema-conformant dict shape."""
        # Mirror ReportBuilder._finding_dict so a baseline element is drop-in.
        return {
            "category": finding.category.value,
            "rule_id": finding.rule_id,
            "severity": finding.severity.value,
            "file_path": finding.file_path,
            "line_number": finding.line_number,
            "explanation": finding.explanation,
            "remediation": finding.remediation,
            "heuristic": finding.heuristic,
            "related_source": finding.related_source,
        }

    def _finding_from_dict(self, obj: dict[str, Any]) -> Finding:
        """Rebuild a Finding from a schema-conformant dict."""
        # Fail loudly if the object is not the expected shape.
        if not isinstance(obj, dict):
            raise ValueError(
                "Baseline finding entry must be a JSON object; got %s" % type(obj).__name__,
            )
        # Enum values round-trip via their .value strings.
        return Finding(
            category=Category(obj["category"]),
            rule_id=obj["rule_id"],
            severity=Severity(obj["severity"]),
            file_path=obj["file_path"],
            line_number=int(obj["line_number"]),
            explanation=obj["explanation"],
            remediation=obj["remediation"],
            heuristic=bool(obj.get("heuristic", False)),
            related_source=obj.get("related_source"),
        )


def evaluate_gate(current: Iterable[Finding], baseline_path: Path) -> GateEvaluation:
    """Return the ratchet gate decision for current findings and a required baseline."""
    _LOGGER.info("Evaluating test quality gate against %s", baseline_path)  # Log before file access.
    differ = BaselineDiffer()  # Use one differ instance so the load and diff share semantics.
    try:
        baseline = differ.load(baseline_path, require_existing=True)  # Load the required comparator.
    except (OSError, ValueError, KeyError, TypeError) as exc:
        message = "test_quality_analyzer: baseline error: %s\n" % exc  # State why the gate cannot compare.
        _LOGGER.error("Baseline gate evaluation failed: %s", exc)  # Log the failed input read.
        return GateEvaluation(exit_code=2, stderr_line=message)  # Exit 2 means an engine/input error.
    diff = differ.diff(current, baseline)  # Compare the current findings with the committed baseline.
    new_count = len(diff.new_findings)  # Count findings absent from the baseline.
    line = "gate: %d new findings vs baseline\n" % new_count  # Preserve the existing gate stdout contract.
    exit_code = 1 if new_count > 0 else 0  # Exit 1 means a regression; 0 means no regression.
    _LOGGER.debug("Gate decision exit=%d new=%d", exit_code, new_count)  # Log the comparison result.
    return GateEvaluation(exit_code=exit_code, stdout_line=line, baseline=baseline, diff=diff)  # Return proof data.
