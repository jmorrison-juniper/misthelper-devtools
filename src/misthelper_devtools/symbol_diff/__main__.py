"""Module entry point for the symbol table comparator.

Lets the tool run with ``python -m misthelper_devtools.symbol_diff``. It parses the command
line, calls one method on ``SymbolTableComparator``, and uses its exit code.
"""

from __future__ import annotations  # Postponed annotations keep the type hints light.

import argparse  # Parses the base revision and the path list.
import logging  # Configures the log level before the first read.

from . import __version__  # The reported version of the report format.
from .comparator import Relocation, SymbolTableComparator  # The class that does the work and its declaration type.

_DESCRIPTION = "Report the module-level names that a change lost and the names that it added."


def _parse_relocation(text: str) -> Relocation:
    """Return the relocation for one NAME=CLASS argument, or fail the parser with the reason."""
    try:
        return Relocation.from_text(text)  # Validate the declaration before any comparison starts.
    except ValueError as error:  # A malformed declaration is a usage error, not a comparison result.
        raise argparse.ArgumentTypeError(str(error)) from error  # Let argparse print the reason.


def _parse_identifier(text: str) -> str:
    """Return a declared addition name, or fail the parser when the text is not a Python identifier."""
    if not text.isidentifier():  # Only a bare name can match a module-level binding.
        raise argparse.ArgumentTypeError(f"expected one identifier, got {text!r}")  # Explain the expected shape.
    return text  # The name is used as a module-level key.


def _build_parser() -> argparse.ArgumentParser:
    """Return the command-line parser for the tool."""
    parser = argparse.ArgumentParser(prog="symbol-diff", description=_DESCRIPTION)  # Name the console script.
    parser.add_argument("--base", required=True, help="The git revision to compare against.")  # Base side.
    parser.add_argument("paths", nargs="+", help="One or more repository paths to compare.")  # Head side.
    parser.add_argument(
        "--relocate",
        action="append",
        type=_parse_relocation,
        metavar="NAME=CLASS",
        help="Accept a module-level function NAME that moved to a method of class CLASS. Needs one path.",
    )  # Each declaration is verified against the head revision, never trusted.
    parser.add_argument(
        "--add",
        action="append",
        type=_parse_identifier,
        metavar="NAME",
        help="Accept a new module-level name NAME, such as an intended import. Needs one path.",
    )  # The head must add NAME, or the declaration fails. Undeclared additions still fail.
    parser.add_argument("--verbose", action="store_true", help="Print the DEBUG log lines.")  # Log level.
    parser.add_argument("--version", action="version", version=__version__)  # Report the format version.
    return parser  # The caller parses the command line with this object.


def main(argv: list[str] | None = None) -> int:
    """Compare the named paths against the base revision and return the exit code.

    Args:
        argv: The command-line arguments. None reads ``sys.argv``.

    Returns:
        The exit code of the comparator.
    """
    arguments = _build_parser().parse_args(argv)  # Read the base revision and the path list.
    logging.basicConfig(  # Configure logging before the first read, so no startup line is dropped.
        level=logging.DEBUG if arguments.verbose else logging.INFO,  # The flag selects the level.
        format="%(asctime)s %(levelname)s %(message)s",  # An ASCII only format, per the logging rule.
    )
    return SymbolTableComparator().run(
        arguments.base,
        arguments.paths,
        tuple(arguments.relocate or ()),
        tuple(arguments.add or ()),
    )  # Use exit code.


if __name__ == "__main__":  # Run only when called as a module.
    raise SystemExit(main())  # Use the exit code of the comparator.
