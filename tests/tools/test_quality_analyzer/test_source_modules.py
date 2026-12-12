"""Check that repository module paths resolve under the flat layout and the src layout."""

from misthelper_devtools.test_quality_analyzer.detection.source_modules import repository_module_path


def write_module(path, text="def check():\n    return 1\n"):
    """Create a module file and its parent folders, and return the file."""
    path.parent.mkdir(parents=True, exist_ok=True)  # Create the package folders of the module path.
    path.write_text(text, encoding="utf-8")  # Write a small module with one function.
    return path


def test_flat_layout_module_resolves_at_the_repository_root(tmp_path):
    """A module beside the repository root resolves to its flat source file."""
    module = write_module(tmp_path / "pkg" / "mod.py")
    assert repository_module_path(tmp_path, "pkg.mod") == module


def test_src_layout_module_resolves_under_the_src_folder(tmp_path):
    """A package under src resolves to its source file instead of to no path."""
    module = write_module(tmp_path / "src" / "vmm_topology" / "domain" / "mist_names.py")
    assert repository_module_path(tmp_path, "vmm_topology.domain.mist_names") == module


def test_flat_layout_wins_when_both_layouts_hold_the_module(tmp_path):
    """The flat file is preferred when the same module exists in both layouts."""
    flat = write_module(tmp_path / "pkg" / "mod.py")
    write_module(tmp_path / "src" / "pkg" / "mod.py")
    assert repository_module_path(tmp_path, "pkg.mod") == flat


def test_a_folder_with_the_module_name_is_not_a_source_file(tmp_path):
    """A directory that matches the module name does not count as a source file."""
    (tmp_path / "src" / "pkg" / "mod.py").mkdir(parents=True)
    assert repository_module_path(tmp_path, "pkg.mod") is None


def test_a_module_outside_the_repository_has_no_source_file(tmp_path):
    """A third-party module resolves to no path, so no source signature is guessed."""
    assert repository_module_path(tmp_path, "requests.adapters") is None


def test_a_relative_import_without_a_module_name_has_no_source_file(tmp_path):
    """A relative import has no module name, so the resolver returns no path and raises nothing."""
    assert repository_module_path(tmp_path, None) is None
    assert repository_module_path(tmp_path, "") is None
