# Specification: Resolve repository modules under the src layout

**Source**: issue #93 (misthelper-devtools).

## User scenarios and testing

### User story 1 - A src-layout package gets its source evidence (Priority: P1)

A repository keeps its package under `src/`, for example `framework/src/vmm_topology`. Its tests import that
package. The test-quality analyzer must find the source file of each imported module, so that the edge-case
and failure-mode checks can read its signatures. Without the source file, the analyzer reports no contract,
and the check passes without a warning.

**Independent test**: Build a repository with `src/pkg/mod.py`. Ask the resolver for `pkg.mod`. The resolver
must return that file.

**Acceptance scenarios**:

1. **Given** a module at `pkg/mod.py` beside the repository root, **When** the analyzer resolves `pkg.mod`,
   **Then** it returns the flat file.
2. **Given** a module at `src/pkg/mod.py` and no flat file, **When** the analyzer resolves `pkg.mod`, **Then**
   it returns the src file.
3. **Given** both files exist, **When** the analyzer resolves `pkg.mod`, **Then** it returns the flat file.
4. **Given** a folder whose name matches the module, **When** the analyzer resolves the module, **Then** it
   returns no path, because a folder is not a source file.
5. **Given** a module outside the repository, or a relative import with no module name, **When** the analyzer
   resolves it, **Then** it returns no path and raises no error.

## Requirements

- **FR-001**: The resolver MUST check the repository root first and the `src` folder second.
- **FR-002**: The resolver MUST return a path only when that path is an existing file.
- **FR-003**: The resolver MUST return no path for a missing module name, and MUST NOT raise an error for one.
- **FR-004**: Both detectors that resolve module paths MUST use the same resolver, so their behavior cannot drift.
- **SC-001**: Each new test fails before the change and passes after it.
- **SC-002**: The full analyzer test suite, the linter, the type checker, and the formatter pass.

## Non-goals

- The resolver does not parse a `pyproject.toml` package map. The two-folder rule covers the repositories that
  this owner uses.
- The resolver does not change the behavior of the analyzer for a module that exists in neither folder.
