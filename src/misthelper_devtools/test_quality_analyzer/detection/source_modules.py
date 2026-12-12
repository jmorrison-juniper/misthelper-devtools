"""Resolve the source file of a module that a test imports from its own repository."""

from __future__ import annotations  # Postponed annotations keep the signature readable.

from pathlib import Path  # Build platform-safe paths for each candidate folder.


def repository_module_path(root: Path, module_name: str | None) -> Path | None:
    """Return the existing source file of a dotted module name, or None when the repository has none.

    The flat layout is checked first, because it is the common case. The src layout is checked second,
    because a package under src is not reachable from the root by its dotted name alone.
    """
    if not module_name:  # A relative import has no module name to resolve.
        return None  # Relative imports have no source file in this detector.
    relative = Path(*module_name.split(".")).with_suffix(".py")  # Build the platform-safe relative file path.
    for folder in (root, root / "src"):  # Check the flat layout first, then the src layout.
        candidate = folder / relative  # Join the candidate folder with the module file path.
        if candidate.is_file():  # Accept only an existing source file, never a folder of the same name.
            return candidate  # Return the first source file that exists.
    return None  # No source file exists under the repository, so no signature is available.
