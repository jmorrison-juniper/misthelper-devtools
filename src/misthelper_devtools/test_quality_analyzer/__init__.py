"""Test Quality Analyzer package.

Static-analysis engine that audits the MistHelper test suite. AST-only,
stdlib-only, deterministic. See specs/1019-test-quality-analyzer/ for the
full contract.
"""

from importlib.metadata import PackageNotFoundError, version  # Read the installed distribution version.

try:
    # Read the version from the installed distribution, so the report matches the release (issue #68).
    __version__ = version("misthelper-devtools")  # Same value as pyproject.toml.
except PackageNotFoundError:  # A source checkout with no installed distribution.
    __version__ = "0.0.0+unknown"  # Mark the report as unversioned instead of a stale number.
