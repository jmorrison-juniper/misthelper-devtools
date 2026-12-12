# Specification: Align analyzer rule names, config disables, and report fields

**Source**: issue #68 (misthelper-devtools), problems 1, 3, and 4. Problem 2 needs the MistHelper
guardrail suite, and it stays open with its own note on the issue.

## User scenarios and testing

### User story 1 - A configured disable takes effect (Priority: P1)

A maintainer disables a rule in `config.toml`. Before this change, the loader stored the disable,
but the gate never read it. The config key also used a spelling that no detector emits, so the
analyzer rejected the detector name and silently ignored the old name.

**Independent test**: Load a config that disables `weak_no_assertions`. Apply the config filter to a
`weak_zero_assertions` finding. The finding must drop out.

**Acceptance scenarios**:

1. **Given** a `[rules]` key that names a detector rule, **When** the config sets it to `false`,
   **Then** the gate drops every finding of that rule.
2. **Given** a `[rules]` key with an old spelling, **When** the loader reads it, **Then** it maps the key to
   the detector rule, and it logs a warning that names the new spelling.
3. **Given** a `[rules]` key that no detector emits and that was retired, **When** the loader reads it,
   **Then** it accepts the key, logs a warning, and leaves every rule enabled.
4. **Given** a `[rules]` key that no rule recognizes, **When** the loader reads it, **Then** it raises a
   `ConfigError`, as before.
5. **Given** a `--disable-rule` value with an old spelling, **When** the run starts, **Then** the value
   disables the detector rules that replaced it.

### User story 2 - A run without tests names the roots it searched (Priority: P2)

A gate that measures no detector scope exits 2. Before this change, the message named the detector only.

**Acceptance scenario**: **Given** a repository run that inspects zero modules, **When** the run exits 2,
**Then** stderr names each root that the run searched.

### User story 3 - The report names the release (Priority: P2)

The report envelope carries the engine version. Before this change, the package constant read `0.1.0`
while the distribution read `0.6.6`.

**Acceptance scenario**: **Given** an installed distribution, **When** the analyzer writes a report,
**Then** `engine_version` equals the installed distribution version.

## Requirements

- **FR-001**: The loader MUST accept only the detector rule ids as current names. Each detector emits
  one of them, and the baseline keys use them.
- **FR-002**: The loader MUST map each old name to the detector rule ids that replaced it, and MUST log a
  warning that names the replacement.
- **FR-003**: The loader MUST accept a retired name with a warning, and MUST NOT let it change any rule.
- **FR-004**: The gate MUST drop each finding whose rule the config disables in `[rules]`.
- **FR-005**: The `--disable-rule` option MUST resolve old names through the same map.
- **FR-006**: The stale check and the prune MUST judge the detector output before the config and CLI
  filters. A disabled rule MUST NOT lose its baseline entries.
- **FR-007**: The default severities MUST equal the severity that each detector assigns, so a run with no
  severity override keeps the detector severity.
- **FR-008**: The exit-2 message for zero scope MUST name each searched root.
- **FR-009**: The engine version MUST come from the installed distribution. A source checkout with no
  installed distribution MUST report an unversioned marker.
- **SC-001**: Each new or changed test fails on the code before this change, or it covers a behavior that
  the change adds.
- **SC-002**: The analyzer on the repository's bad fixtures drops 10 findings when the config disables the
  two legacy rules and one legacy `--disable-rule` name. The engine version reads `0.6.6`.
- **SC-003**: The full suite, ruff, black, and mypy pass in a virtual environment.

## Non-goals

- The change does not rename detector rule ids. A rename would change every baseline key.
- The change does not change any detector severity. It only documents the real severities.
- Problem 2 (analyzed paths and detector paths differ) is not in this change. The defect appears in the
  MistHelper guardrail suite, which this checkout does not hold.
