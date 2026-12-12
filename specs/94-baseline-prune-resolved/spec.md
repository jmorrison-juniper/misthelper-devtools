# Specification: Prune resolved findings from the baseline

**Source**: issue #94 (misthelper-devtools).

## User scenarios and testing

### User story 1 - A resolved finding leaves the baseline (Priority: P1)

A test file changes, and a finding in it disappears. The baseline still holds the old entry, so the
baseline keeps a record for code that no longer has the problem. Before this change,
`--prune-baseline` removed an entry only when its file was missing from the scan. A resolved finding
in a file that still exists stayed in the baseline forever.

**Independent test**: Build a baseline with two findings in one scanned file. Run the prune when the
scan produces only one of them. The prune must keep the finding that the scan still produces, and drop
the resolved one.

**Acceptance scenarios**:

1. **Given** a baseline finding in a scanned file, **When** the scan no longer produces it, **Then**
   the stale report lists it as `file:line rule_id`.
2. **Given** a baseline finding in a scanned file, **When** the scan still produces it, **Then** the
   prune keeps it.
3. **Given** a baseline finding in a file that the scan did not read, **When** the prune runs, **Then**
   the prune drops it, as it did before this change.
4. **Given** a scan that matches the baseline exactly, **When** the prune runs, **Then** the prune
   removes nothing.

## Requirements

- **FR-001**: The stale check MUST report each baseline finding in a scanned file that the scan no
  longer produces. The check MUST use the identity key of the differ.
- **FR-002**: The prune MUST keep only the baseline findings whose file the scan read and whose
  identity the scan still produces.
- **FR-003**: The prune MUST drop a baseline finding in a file that the scan did not read. This keeps
  the behavior of the earlier prune.
- **FR-004**: The command MUST pass the same post-filter findings to the gate and to the prune. The two
  steps then cannot disagree about a finding.
- **FR-005**: The stale report MUST describe both kinds of stale entry. The README MUST describe both.
- **SC-001**: Each new test fails before the change and passes after it.
- **SC-002**: The full suite, the linter, the type checker, the formatter, and the README pre-commit
  check pass in a virtual environment.

## Non-goals

- The prune does not change the identity key. The key includes the line number, as it did before this
  change. A finding that moves to another line still counts as new, and its old entry is pruned.
- The stale report stays advisory. It does not change the exit code of the command.
