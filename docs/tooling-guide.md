# MistHelper development tooling

This repository holds the in-house testing tooling and the development tooling
for the [MistHelper](https://github.com/jmorrison-juniper/MistHelper) project
and for the related Mist repositories. It also holds the shared GitHub Actions
workflows that those repositories call.

A customer never runs the code in this repository. The tooling reads the
source of a Mist repository, it measures the quality of that source, and it
writes reports for an engineer. No shipped wheel and no shipped container
carries it.

## What is here

The installable package is `misthelper_devtools`. Each tool is a module or a
sub-package of it, so a tool never shares a top-level name with the code of a
consumer repository.

| Path | Purpose |
| - | - |
| `src/misthelper_devtools/ste_linter/` | The Simplified Technical English linter. It scores prose and reports each rule violation. |
| `src/misthelper_devtools/test_quality_analyzer/` | The test quality analyzer. It finds a tautological test, a weak assertion, and a missing failure mode. |
| `src/misthelper_devtools/compliance_analyzer/` | The compliance analyzer. It measures the inline comment rule and the action logging rule. |
| `src/misthelper_devtools/refactor_analyzer/` | The refactor analyzer. It builds the module graph and it reports a decomposition candidate. |
| `src/misthelper_devtools/symbol_diff/` | The symbol comparison tool. It reports a module-level name that a sweep lost. |
| `src/misthelper_devtools/complexity_gate.py` | The complexity gate. It reads a `radon cc -j` report and fails on a block above the limit. |
| `src/misthelper_devtools/wan_port_report.py` | The WAN port report. It reads a saved Mist port list and prints the gateway WAN port state. |
| `src/misthelper_devtools/*.py` | Single-file tools. They audit citations, guard proofs, prompts, dependencies, and virtual environments. |
| `.github/workflows/reusable-*.yml` | The shared workflows that the Mist repositories call. See [Shared workflows](#shared-workflows). |
| `.pre-commit-hooks.yaml` | The pre-commit hooks that the Mist repositories use. See [Pre-commit hooks](#pre-commit-hooks). |
| `.github/actions/mermaid-lint/` | The shared Mermaid syntax lint action. It parses Mermaid blocks in Markdown files. |
| `templates/agent-instructions/` | The canonical agent instruction files. Each Mist repository copies them. See [Agent instructions](#agent-instructions). |
| `AGENTS.md` and `.github/copilot-instructions.md` | The agent instructions of this repository: the generic copy and the repository-specific file. |
| `src/misthelper_devtools/juniper_skills/` | The skill factory. It reads a Juniper document set and it writes a skill package. |
| `scripts/juniper_skills/` | The command-line entry points for the skill factory. |
| `tests/` | The test suite for every tool above. |
| `documentation/mist-repository-tooling-inventory.md` | The tooling of each Mist repository, and the part that moved here. |

## Install

Python 3.13 or newer is required.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

The STE linter reads grammar with the standard library. For a higher accuracy,
install the optional group and the English model.

```powershell
python -m pip install -e ".[dev,grammar]"
python -m spacy download en_core_web_sm
```

The spaCy backend with the `en_core_web_sm` model is the reference backend.
The `.ste-linter.toml` template sets `prefer_spacy = true`, and
`reusable-ste-lint.yml` installs the `grammar` extra and model 3.8.0. The job
stops when the model does not load. The standard-library backend can give a
score 1 or 2 points different, so install the model before you compare a local
score with CI.

## Run a tool

```powershell
python -m misthelper_devtools.ste_linter path\to\file.md
python -m misthelper_devtools.test_quality_analyzer --roots tests
python -m misthelper_devtools.compliance_analyzer src\
python -m misthelper_devtools.symbol_diff --base main path\to\file.py
python -m misthelper_devtools.symbol_diff --base main --relocate _helper=ParserRules path\to\file.py
```

The `symbol-diff` exit codes are: 0 for no unaccounted change, 1 for an unaccounted lost or added name or a
failed declaration, and 2 for an input or usage failure. An input failure covers an unknown revision, an
unreadable or unparseable file, and a run that names no path. Every run prints `requested N path(s), compared M`.
A file that the base lacks counts as new only when a listing of the base revision shows that it is absent.
A failed listing exits 2.

`--relocate NAME=CLASS` accepts one module-level function that moved to a method of `CLASS` in the same
file. The tool accepts the move only when the base revision defines `NAME` as a module-level `def` or
`async def`, the head revision defines `CLASS` at module level, the head defines `NAME` as one of its methods,
and the head no longer defines `NAME` at module level. An assignment or an import of the same name is not a
function, so it is never a verified move. The report names each accepted move and
shows `CLASS` as an accounted addition. It checks that the method exists, not that its body is unchanged, so
method presence does not prove equivalent behavior.

`--add NAME` accepts one new module-level name that the head revision adds, such as an intended import. The
head must add `NAME`, or the declaration fails as stale. The report shows the name as an accounted addition
with its reason. A declaration never hides a removal, and an undeclared addition still exits 1.

Each declaration covers its own name only. `--relocate` and `--add` need exactly one path.

Twenty-one tools also install as a command.

| Command | Module |
| - | - |
| `agent-instructions-check` | `misthelper_devtools.agent_instructions_check` |
| `bandit-exclude-check` | `misthelper_devtools.bandit_exclude_check` |
| `check-citations` | `misthelper_devtools.check_citations` |
| `codeql-verdict-register` | `misthelper_devtools.codeql_verdict_register` |
| `complexity-gate` | `misthelper_devtools.complexity_gate` |
| `compliance-analyzer` | `misthelper_devtools.compliance_analyzer` |
| `devtools-pin-check` | `misthelper_devtools.devtools_pin_check` |
| `diagram-refs` | `misthelper_devtools.diagram_refs` |
| `exclusion-drift` | `misthelper_devtools.exclusion_drift` |
| `guard-proof-audit` | `misthelper_devtools.guard_proof_audit` |
| `markdown-link-check` | `misthelper_devtools.markdown_link_check` |
| `pytest-chunks` | `misthelper_devtools.pytest_chunks` |
| `refactor-analyzer` | `misthelper_devtools.refactor_analyzer` |
| `speckit-task-audit` | `misthelper_devtools.speckit_task_audit` |
| `ste-linter` | `misthelper_devtools.ste_linter` |
| `stranded-branch-report` | `misthelper_devtools.stranded_branch_report` |
| `symbol-diff` | `misthelper_devtools.symbol_diff` |
| `test-quality-analyzer` | `misthelper_devtools.test_quality_analyzer` |
| `venv-health` | `misthelper_devtools.venv_health` |
| `wan-port-report` | `misthelper_devtools.wan_port_report` |
| `worktree-cleanup` | `misthelper_devtools.worktree_cleanup` |

The `speckit-task-audit` command scans direct feature folders and marked records under
`numbered`, `live`, `skills`, and `indexes`.
It reports feature, task-file, and task-marker counts.
Use the full `specs/...` report path to allow one nested record.
It exits with code 2 when it cannot read a required input or finds nested feature identities.

```powershell
ste-linter path\to\file.md
test-quality-analyzer --roots tests
radon cc . -j | complexity-gate --max 15
check-citations src tests
```

### CI check command notes

`codeql-verdict-register` reads the repository name from `--repository`, then
from `GITHUB_REPOSITORY`, then from `gh repo view`. It writes no MistHelper
default. MistHelper can keep today's register check with:

```powershell
codeql-verdict-register check
```

`diagram-refs` has generic defaults. It scans `documentation/diagrams/`,
`README.md`, and `src/`. MistHelper names its top-level file, and it keeps its
product words in an allowlist file. The command skips each blank line and each
line that starts with `#` in that file.

```powershell
diagram-refs --source-files MistHelper.py src/ --allowlist-file .github/diagram-refs-allowlist.txt
```

The extractor keeps complete identifiers. A flowchart label such as
`SiteAnalyticsConfigurator.configure` checks `SiteAnalyticsConfigurator`, not
the shorter prefix `SiteAnalyticsConfig`. It also checks class declarations,
class methods, inheritance, and sequence participants. A missing complete
reference still fails the gate. Each report gives the reference count and the
diagram file count.

A named source path, extra Markdown file, or allowlist file must exist.
A custom `--docs-dir` must be a directory.
The default `documentation/diagrams/` directory is optional when extra files
hold the diagrams. Missing or unreadable required inputs return status 2.

`exclusion-drift` reads `quality_gate_exclusions.json` from the repository root
by default. Use `--root` for a different checkout. Use `--manifest` for a
different manifest. MistHelper can keep the drift job with:

```powershell
exclusion-drift --format github --output exclusion-drift.json
```

`bandit-exclude-check` checks that `[tool.bandit].exclude_dirs` has each
spelling for path separators. Each `--include-sample` path must stay in the
Bandit scan scope. The command has no default sample, and it imports Bandit
only for a sample check. MistHelper keeps its Bandit guard with:

```powershell
bandit-exclude-check --include-sample ./src/utils/zen_city_metadata.py --include-sample .\src\utils\zen_city_metadata.py
```

`devtools-pin-check` reads `requirements-dev.txt` by default. It finds each
line that installs this repository from Git, and it compares the commit of that
line with the `--commit` value. For each line that names another commit, it
writes a GitHub Actions warning with the new text of the line. The command
always exits with status 0. On a workstation, compare the local pin with a
release commit:

```powershell
devtools-pin-check --commit 0b969be7f60599f9a19ebc3069161f9353a1d830
```

### Clean git worktrees

`worktree-cleanup` removes only safe targets. It uses dry-run mode by default.
Add `--apply` only after you review the plan.

```powershell
worktree-cleanup merged --base main
worktree-cleanup --apply merged --base main --delete-branch
worktree-cleanup stale-admin
worktree-cleanup --apply stale-admin
```

The `merged` mode keeps the main worktree, a dirty worktree, and a worktree
whose branch is not merged into the base branch. Use repeatable `--path` values
to limit the list of candidates. The `stale-admin` mode removes stale admin
directories in `.git\worktrees`, then runs `git worktree prune`.

A squash merge counts as a merge. For a branch that git does not show as
merged, the tool writes a probe commit. The probe holds the tree of the branch
on top of the merge base. Then `git cherry` looks for a base commit with the
same patch. The tool keeps a branch that is only partly on the base.

### Run pytest in chunks

`pytest-chunks` runs caller-named pytest paths in bounded chunks. The first
chunk runs the named paths without the `--split` folders. Each `--split` folder
then runs as one chunk for each child folder, plus batches of eight for its
top-level test files.

The command runs every chunk by default. Add `-x` to stop after the first
failed chunk. The command gives `--timeout` to pytest only when the environment
has the `pytest-timeout` plugin. If a chunk runs for more than the
`--chunk-timeout` value in seconds, the command stops it with status 124.

```powershell
pytest-chunks -x tests\unit --split tests\unit\upgrade_portal
pytest-chunks -x tests\contract tests\guardrails tests\integration --split tests\contract\upgrade_portal --split tests\integration\upgrade_portal
```

### Check Markdown links

`markdown-link-check` reads tracked Markdown files with git. It reports
repository-local links that point to a missing file, folder, or Markdown anchor.
A link that starts with `/` starts at the repository root, as on GitHub. A link
that leaves the repository counts as a missing file.
The command checks every tracked Markdown file by default. Use repeatable
`--exclude` globs to skip a tree, such as a wiki mirror with links that only
the wiki can resolve.

```powershell
markdown-link-check
markdown-link-check --exclude 'documentation/wiki/**'
markdown-link-check documentation
```

## Upgrade from release 0.6.5 to release 0.6.6

Release 0.6.6 adds the `hold-label` input to `reusable-quality-gate-issues.yml`. The default name is `hold`. An open gate issue with the hold label stays open on every run. An issue without the label keeps the current close rule.

No command, hook ID, or caller permission changes. A caller that does not use the hold label keeps its current behavior after the pin changes.

To use the hold, create the label in the repository. Then update the workflow pin with its `v0.6.6` comment. Add the label to each issue that must stay open. Remove the label to let the sync close the issue again.

## Upgrade from release 0.6.4 to release 0.6.5

Release 0.6.5 makes the stranded-branch report find its open tracking issue by
exact title. Release 0.6.4 used a title search. The search did not find titles
that contain parentheses. Each weekly run then opened a new tracking issue.

No commands, hook IDs, or caller permissions change. Update each workflow and
action pin with its `v0.6.5` comment, the pre-commit `rev:`, and each
`requirements-dev.txt` pin. Close each duplicate tracking issue that a run
opened with release 0.6.4.

## Upgrade from release 0.6.3 to release 0.6.4

Release 0.6.4 makes the prompt audit follow calls through constructed objects
and class methods. It keeps prompt order, counts repeated calls, and stops
recursive calls.

No commands, hook IDs, or caller permissions change. Update each workflow and
action pin with its `v0.6.4` comment, the pre-commit `rev:`, and any
`requirements-dev.txt` pin.

## Upgrade from release 0.6.2 to release 0.6.3

Release 0.6.3 makes `speckit-task-audit` find feature records in grouped
managed routes. The audit reports feature, task-file, and task-marker counts.
It rejects nested feature identities and unreadable required inputs with exit
code 2. It supports full report paths for nested allow-list entries and keeps
direct-name allow-list entries for existing records.

No commands, hook IDs, or caller permissions change. Update each workflow and
action pin with its `v0.6.3` comment, the pre-commit `rev:`, and any
`requirements-dev.txt` pin.

## Upgrade from release 0.6.1 to release 0.6.2

Release 0.6.2 makes the STE linter more accurate and makes the CI grade
match a workstation grade. It also removes one shared workflow and amends the
agent instruction templates.

- The STE linter has a `--no-dictionary` flag. It runs the structural rules
  only. A dictionary path in the environment variable or in the
  configuration that does not exist now turns the dictionary off, and the
  report shows `dictionary: skipped`.
- The STE linter splits a sentence that starts with inline code, and it reads
  each list item as a separate block. Some scores can change.
- `reusable-ste-lint.yml` installs spaCy and the `en_core_web_sm` model, so CI
  uses the same reference backend as a workstation with the `grammar` extra.
- Release 0.6.2 removes the shared Copilot assignment workflow. Remove the
  caller workflows, for example `copilot-auto-assign.yml` and
  `copilot-label-checkbox.yml`, and the token secret of those callers.
- The agent instruction templates absorb the candidates of the first
  rollout. Copy the new `AGENTS.md` over each copy, and run
  `agent-instructions-check`.

No commands, hook IDs, or caller permissions change. Update each workflow and
action pin with its `v0.6.2` comment, the pre-commit `rev:`, and any
`requirements-dev.txt` pin.

## Upgrade from release 0.6.0 to release 0.6.1

Release 0.6.1 lets the STE linter find a dictionary at user level. Mermaid
references now include the full identifier. The release adds checks for
required inputs and expands dictionary tests. It refreshes Mermaid and Python
quality-gate dependencies. It also fixes auto-merge dispatch on Bash 3.

The root README now has six sections. This guide holds the details.

No commands, hook IDs, or caller permissions change. Check each invocation
against the required-input checks. Then update each workflow and action pin
with its `v0.6.1` comment, the pre-commit `rev:`, and any `requirements-dev.txt`
pin.

## Upgrade from release 0.5.2 to release 0.6.0

Release 0.6.0 adds the `devtools-pin-check` command. The radon job of
`reusable-python-quality-gates.yml` and the job of `reusable-ste-lint.yml` run
it. The command compares each requirement line that installs this repository
from Git with the commit of the workflow. For a line that names another commit,
it writes a warning with the new text of the line. The warning never fails a
job.

No input, permission, action, or hook changes. Change the SHA of each pin and
the release comment together. Also change the commit of each requirement line
that installs this repository, and the `rev:` of the pre-commit hooks.

## Upgrade from release 0.5.1 to release 0.5.2

Release 0.5.2 repairs one defect in `reusable-auto-merge.yml`. The dispatch job
of release 0.5.1 read the newest run of each main workflow. The run list of
GitHub can answer from old data, so the job started duplicate runs. Release
0.5.2 looks for a run on the tip commit itself, and it checks again before it
starts a workflow.

A workflow that missed the tip now starts about 80 seconds after the merge. No
input, permission, command, action, or hook changes. Change the SHA of each pin
and the release comment together.

## Upgrade from release 0.5.0 to release 0.5.1

Release 0.5.1 repairs one defect in `markdown-link-check` and in the
`MarkdownLinkChecker` class. Release 0.5.0 reported each link that starts with
`/` as a missing file, also when the file is present. GitHub starts such a link
at the repository root, and release 0.5.1 does the same. No other command,
workflow, action, or hook changes. Change the SHA of each pin and the release
comment together.

## Upgrade from release 0.4.0 to release 0.5.0

Release 0.5.0 changes no command of release 0.4.0. It adds commands, workflows,
one action, and pre-commit hooks that replace local copies in the Mist
repositories. Change the SHA of each pin and the release comment together.
Then delete each local copy in this table.

| Local copy in a Mist repository | Release 0.5.0 |
| - | - |
| `scripts/codeql_verdict_register.py` | `codeql-verdict-register generate` and `codeql-verdict-register check` |
| `scripts/lint_diagram_refs.py` | `diagram-refs` |
| `scripts/check_exclusion_drift.py` | `exclusion-drift` |
| The inline Bandit exclude check of a CI workflow | `bandit-exclude-check` |
| `scripts/mermaid/lint_mermaid.mjs` and its npm files | The `mermaid-lint` action |
| `scripts/run_local_test_shard.py` | `pytest-chunks` |
| `scripts/cleanup_merged_worktrees.py` and `scripts/cleanup_stale_worktree_admin_dirs.py` | `worktree-cleanup merged` and `worktree-cleanup stale-admin` |
| The link checker of a Markdown guardrail test | `markdown-link-check`, or the `MarkdownLinkChecker` class |
| A template or copy of the Python gate jobs | `reusable-python-quality-gates.yml` |
| The `analyze` job of a CodeQL workflow | `reusable-codeql.yml` |
| A local STE lint hook | The `ste-linter` and `markdown-link-check` pre-commit hooks |

`test-quality-analyzer --gate` can scan only the test files that a pull request
changes. Give `--changed-from` a git revision, such as the base branch. A
change to the baseline, to the settings file, or to a `--full-gate-path` file
scans the whole suite. The same scan runs when the Mist-API predicate excludes
each changed test file, because a scan of no module proves nothing.

The MistHelper file names and settings are not defaults. Give them as options,
for example `--source-files MistHelper.py src/` or
`--exclude 'documentation/wiki/**'`.

## Upgrade from release 0.3.0 to release 0.4.0

Release 0.3.0 installed two top-level packages with generic names, `tools` and
`src`. A consumer repository with its own `src` package could import the wrong
code. Every module is now inside `misthelper_devtools`. Change each import and
each `python -m` command of a consumer.

| Release 0.3.0 | Release 0.4.0 |
| - | - |
| `from tools.ste_linter.cli import LinterCLI` | `from misthelper_devtools.ste_linter.cli import LinterCLI` |
| `python -m tools.check_citations src tests` | `check-citations src tests` |
| `python -m tools.speckit_task_audit` | `speckit-task-audit` |
| `python -m tools.venv_health` | `venv-health` |
| `from src.juniper_skills.install import SkillInstaller` | `from misthelper_devtools.juniper_skills.install import SkillInstaller` |

The names of the console scripts `ste-linter`, `test-quality-analyzer`,
`complexity-gate`, and `wan-port-report` did not change.

The package no longer holds a test quality baseline. By default,
`test-quality-analyzer` reads `.github/test-quality-baseline.json` in the
current directory. Before a consumer runs `test-quality-analyzer --gate`, it must
commit its own baseline file. The
[analyzer README](../src/misthelper_devtools/test_quality_analyzer/README.md#baseline)
gives the procedure.

## Use a tool from another repository

A Mist repository installs this package from GitHub. Pin a full commit SHA, so
that a change here cannot change the gate result of the consumer by surprise.

```text
# requirements-dev.txt
misthelper-devtools @ git+https://github.com/jmorrison-juniper/misthelper-devtools@<commit-sha>
```

The package needs Python 3.13 or newer.

## Pre-commit hooks

This repository supplies hooks for the [pre-commit](https://pre-commit.com)
framework. The `ste-linter` hook runs the STE linter on each Markdown file and
each Python file that a commit changes. The `markdown-link-check` hook checks
links in changed Markdown files. The links must point to files and anchors in
the repository. To use these hooks, add this repository to
`.pre-commit-config.yaml` at a release tag:

```yaml
repos:
  - repo: https://github.com/jmorrison-juniper/misthelper-devtools
    rev: v0.6.5
    hooks:
      - id: ste-linter
        args: [--config, .ste-linter.toml, --min-score, "80"]
        exclude: ^tests/fixtures/
      - id: markdown-link-check
```

pre-commit installs this package at the tag in a separate environment. Use the
release that `requirements-dev.txt` pins. Then the hook and the CI gate give
the same result.

## Shared workflows

Each shared workflow starts with `on: workflow_call`. A Mist repository keeps
its own triggers, and it calls the shared job with `uses:`. The header of each
file holds a full caller example and the permissions that the caller must give.

| Workflow | Purpose |
| - | - |
| `reusable-container-image.yml` | Builds a multi-arch image with Buildx and can push it to GHCR. The caller gives the tag rules. |
| `reusable-codeql.yml` | Runs one CodeQL analysis for each language of the caller and uploads the alerts to code scanning. |
| `reusable-quality-gate-issues.yml` | Opens one issue for each failed gate and closes it after the gate passes. An open issue with the hold label stays open. |
| `reusable-auto-merge.yml` | Enables auto-merge for a labeled pull request. After the merge, it starts the main workflows that the merge did not start. With `report-orphaned-push`, it writes a notice on a merged pull request when a later push adds a commit to its branch. |
| `reusable-close-linked-issues.yml` | Closes each issue that a merged pull request links. A sweep finds the auto-merged pull requests. |
| `reusable-stranded-branch-report.yml` | Runs `stranded-branch-report` and keeps one issue with each branch that holds work with no pull request. It closes the issue after a pull request holds every branch. |
| `reusable-ste-lint.yml` | Runs `ste-linter` on the documentation files of the caller. It fails when a file scores below the threshold, and it writes the report to the job summary. |
| `reusable-python-quality-gates.yml` | Runs each Python gate that the caller turns on: ruff, ruff format, black, mypy, pytest, bandit, pip-audit, pylint, radon with `complexity-gate`, vulture, pydocstyle, interrogate, and pydoclint. Its `results` output goes to `reusable-quality-gate-issues.yml`. |

The Mermaid lint is a composite action, not a workflow. A caller keeps its own
job name and check name:

```yaml
steps:
  - uses: actions/checkout@v7
  - uses: jmorrison-juniper/misthelper-devtools/.github/actions/mermaid-lint@<commit-sha> # v0.6.5
    with:
      docs-dir: documentation
      extra-files: README.md
      node-version: "24"
```

Inputs:

| Input | Default | Purpose |
| - | - | - |
| `docs-dir` | `documentation` | Scans Markdown files below this directory. |
| `extra-files` | `README.md` | Scans these extra Markdown files. Use spaces or new lines between paths. |
| `node-version` | `24` | Selects the Node.js version for the parser. |

The action runs `npm ci` on each run, with no npm cache. The cache in
`actions/setup-node` reads only the files in the caller workspace, and the
action runs from a folder outside that workspace.

A caller pins the full commit SHA of a release and writes the release tag in a
comment:

```yaml
jobs:
  build-and-push:
    permissions:
      contents: read
      packages: write
    uses: jmorrison-juniper/misthelper-devtools/.github/workflows/reusable-container-image.yml@<commit-sha> # v0.6.5
```

To upgrade a consumer, read the release notes, then change the SHA and the
comment together. The `self-test.yml` workflow runs each shared workflow in
this repository before a release.

Dependabot can make the upgrade. A consumer with a `github-actions` entry in
`.github/dependabot.yml` gets a pull request that changes the SHA and the
comment together. Dependabot waits 3 days after a release before it opens that
pull request. Dependabot does not change the pin in `requirements-dev.txt`, so
change that pin by hand.

Dependabot also updates the actions that the shared workflows use. The
Dependabot of a consumer cannot see these actions, so the configuration in
this repository updates them. A consumer gets such an update after the next
release.

Warning: a missing permission on the caller job can cause GitHub to stop the
run before it starts. Give the caller job each permission that the shared job
asks for.

Warning: an auto-merge of a pull request that edits `.github/workflows/` can
fail with no reason on the pull request. Merge that pull request by hand. The
cause is that `GITHUB_TOKEN` cannot write a workflow file. The auto-merge
workflow writes a notice on that pull request.

Note: after `gh pr merge --auto` succeeds, the enable job checks the live pull
request state. It starts the main workflows only after it confirms `MERGED`
with a valid `mergedAt` on the configured default branch. An accepted request
that remains open does not start them.

The dispatcher starts scheduled and manual runs when the enable job does not
run. It also starts workflows after a merged closed pull-request event. A
canceled workflow does not start dispatch work. A failed or invalid tip lookup
stops dispatch before per-workflow checks.

A dispatch call does not use the `paths` filter of the workflow that it starts.
Thus a merge that changes only the documentation can start a container build
that its `paths` filter skipped.

Note: the run list of GitHub can answer from old data for about a minute at a
time. An old answer started duplicate runs, so the dispatch job looks for a run
on the tip commit itself. The job checks 5 times, 20 seconds apart, before it
starts a workflow. Thus a workflow that missed the tip starts about 80 seconds
after the merge. In each repository, only one dispatch job can run at a time.

Note: `report-orphaned-push` needs a `push` trigger in the caller, for example
`branches-ignore: [main]`. The job writes no notice when an open pull request
has the branch, or when the merged pull request or the default branch already
holds the pushed commit.

Note: `reusable-close-linked-issues.yml` reads GitHub's own list of linked
issues. The list holds the closing keywords of a pull request into the default
branch, for example `Fixes #12`, and each link from the Development panel. The
job skips a merge into any other branch and an issue in another repository.

Note: code scanning keeps the alerts of each analysis configuration. The key
of a configuration holds the path of the caller workflow, the job ID
`analyze`, and the category `/language:<language>`. A repository that moves its
own `analyze` job to `reusable-codeql.yml`, and keeps the file name of its
CodeQL workflow, keeps the same configuration. So the open alerts stay open,
and a pull request does not report a missing configuration. The check name
changes, for example from `Analyze (python)` to `codeql / Analyze (python)`.
The `CodeQL` check of code scanning keeps its name.

Note: `reusable-stranded-branch-report.yml`, `reusable-ste-lint.yml`, and the
radon gate of `reusable-python-quality-gates.yml` check out this repository at
the commit that the caller pins, and they install the command from that commit.
Thus the workflow and the command always come from the same release. An open
pull request protects its head branch in the stranded branch report. A closed
or merged pull request protects a branch only when the branch holds no commit
above the last head of that pull request. The report lists a branch that it
cannot compare, for example a branch with no shared history, with `unknown`
values.

Note: the STE lint job and the radon gate also run `devtools-pin-check`.
Dependabot moves the workflow pins of a caller, but it does not move a
requirement that installs this repository from a Git commit. The command
compares each such line with the commit of the workflow. For each line that
names another commit, it writes a warning with the new text of the line. The
warning never fails a job, so the reviewer of the Dependabot pull request
changes the line.

Note: `reusable-python-quality-gates.yml` installs no tool of its own, except
`complexity-gate`. The install command of the caller installs each tool, so
pin each tool in that command, for example in `requirements-dev.txt`. Then the
Dependabot of the caller can update the tools. A gate fails with a clear error
when the install command does not install its tool. Each check name holds the
caller job and the gate, for example `gates / Ruff (lint)`. The `Gate results`
check fails when a gate fails, so branch protection can require that one
check.

## Agent instructions

Each repository of the owner holds two instruction files for a coding agent.
`AGENTS.md` at the repository root holds the generic rules. Each repository
holds the same `AGENTS.md`, byte for byte. Copilot, Codex, and Cursor read it
directly. `.github/copilot-instructions.md` holds the rules for one repository
only. A repository that has a `CLAUDE.md` keeps a short pointer file there,
which imports the two files for Claude Code.

The canonical copies are in `templates/agent-instructions/`.

| File | Copy it to | Purpose |
| - | - | - |
| `AGENTS.md` | `AGENTS.md` | The generic rules. Copy the file, and do not edit the copy. |
| `copilot-instructions.md` | `.github/copilot-instructions.md` | The skeleton for the repository file. |
| `CLAUDE.md` | `CLAUDE.md` | The pointer file for Claude Code. Use it only in a repository that has a `CLAUDE.md`. |
| `ste-linter.toml` | `.ste-linter.toml` | The shared `[tool.ste_linter]` settings. |
| `ste-lint.yml` | `.github/workflows/ste-lint.yml` | The caller workflow for `reusable-ste-lint.yml`. |

### Precedence

The repository file can add a rule, and it can make a generic rule more
strict. It can replace a generic rule only where `AGENTS.md` says so. It
cannot cancel a writing rule, a safety rule, or a security rule of `AGENTS.md`.
Simplified Technical English outranks each other style rule in the two files.

### Adopt the files in a repository

1. Copy `templates/agent-instructions/AGENTS.md` to `AGENTS.md` at the root.
   If the repository tracks a lower-case `agents.md`, first run
   `git mv agents.md AGENTS.md`. On a file system that ignores case, `cp`
   writes into the tracked lower-case file, and Git records no rename.
2. Make `.github/copilot-instructions.md` from the skeleton. Replace each
   placeholder, and remove a section that does not apply. Move each rule for
   this repository only from the old instruction files.
3. If the repository has a `CLAUDE.md`, replace its text with the pointer
   file.

4. Copy `ste-linter.toml` to `.ste-linter.toml`. The file names no dictionary
   path, so the linter finds a user-level copy on a workstation.

5. Copy `ste-lint.yml` to `.github/workflows/ste-lint.yml`. Change the SHA and
   the release comment of the `uses:` line together when you adopt a later
   release.
6. Remove each `.github/instructions/*.instructions.md` after its rules
   landed in one of the two files.
7. Grade the files in the two modes. The first command uses the dictionary of
   the workstation. The second command runs the structural rules only, as CI
   does. Each file must score 80 or above in both modes.

```sh
ste-linter --config .ste-linter.toml --min-score 80 README.md AGENTS.md .github/copilot-instructions.md
ste-linter --config .ste-linter.toml --min-score 80 --no-dictionary README.md AGENTS.md .github/copilot-instructions.md
agent-instructions-check --commit <commit-sha>
```

`agent-instructions-check` compares the `AGENTS.md` of the repository with
the canonical copy at the given commit of this repository. It exits with
status 1 when the two files differ, and it prints the difference. Without
`--commit`, it reads the canonical copy from `main`. Use `--canonical <path>`
to compare with a local checkout instead of GitHub, for example in a test.

### This repository

This repository follows the same model. The root `AGENTS.md` is a copy of the template, and
`tests/test_repository_agent_instructions.py` fails when the two files differ. The file
`.github/copilot-instructions.md` holds the rules for this repository only, and `.ste-linter.toml`
is a copy of the template. The STE job of `ci.yml` grades the two instruction files with the
documentation.

### Change a generic rule

1. Open an issue in this repository, and change
   `templates/agent-instructions/AGENTS.md` in a pull request here. The test
   suite grades the file at the threshold in both modes, so a change that
   lowers the score fails before it reaches a consumer.
2. After the merge, copy the new file to each repository in its own pull
   request. `agent-instructions-check` reports each repository that still
   holds the previous copy.

Warning: do not edit the `AGENTS.md` copy in a consumer repository, because
the next copy from this repository can then remove the edit without a report.
Put a rule for one repository in `.github/copilot-instructions.md`, and put a
rule for each repository in the canonical copy here.

## Run the tests

```powershell
python -m pytest
```

The analyzer fixtures under `src/misthelper_devtools/test_quality_analyzer/fixtures/` hold the
defects that the detectors find. Pytest never collects them, and the linter
never repairs them.

## Quality gates

```powershell
python -m ruff check .
python -m black --check .
python -m mypy -p misthelper_devtools --config-file pyproject.toml
python -m pytest
ste-linter --config .ste-linter.toml --min-score 80 README.md AGENTS.md .github/copilot-instructions.md docs/*.md documentation/*.md src/misthelper_devtools/ste_linter/README.md src/misthelper_devtools/test_quality_analyzer/README.md
actionlint
```

The type gate reads the full `misthelper_devtools` package. At release 0.3.0,
the gate read the `juniper_skills` sub-package only, because the other modules
held 51 known annotation defects. Pull request #17 repaired them and widened
the scope.

The STE command reads the same files and the same `.ste-linter.toml` settings as the CI
workflow. The repository holds no `[tool.ste_linter]` table in `pyproject.toml`, so
`.ste-linter.toml` is the one source of the linter settings.

In the CI workflow, [actionlint](https://github.com/rhysd/actionlint) and
shellcheck read each workflow file, because a defect in a shared workflow
reaches every consumer.

## Relationship to the Mist repositories

MistHelper and the related Mist repositories depend on this repository for
their quality gates and their shared workflows. This repository depends on no
Mist repository. No module here imports `MistHelper` or `mistapi`, except as
sample text in the analyzer fixtures.

Four older modules imported modules of the MistHelper product, so they could
run only in a MistHelper checkout. They were `performance_memory.py`,
`bench_performance_overhead.py`, `bench_e2e_hook_overhead.py`, and
`e2e_store_reset.py`. This repository no longer holds them. MistHelper keeps
its own copies under `scripts/` (jmorrison-juniper/MistHelper#3466).

Warning: do not add a product import here, because the module can then fail
outside the product repository. The dependency runs in one direction only. A
reverse import would put development tooling back into the shipped product.

The [inventory](../documentation/mist-repository-tooling-inventory.md) gives the
consumers of each shared workflow and tool.

## Writing style

Every document, comment, and message in this repository follows Simplified
Technical English. The `src/misthelper_devtools/ste_linter/` package measures that rule, and it
measures the same rule for the MistHelper repository.

## License

MIT. See [LICENSE](../LICENSE).
