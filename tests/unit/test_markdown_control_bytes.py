"""Unit tests for the Markdown control-byte guard."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from threading import Barrier

import pytest

from misthelper_devtools.markdown_control_bytes import ControlByteFinding, MarkdownControlByteScanner

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]  # Anchor scans at the checkout, not the pytest cwd.


class ControlByteGuardWorkspace:
    """Create project-local files for the control-byte guard tests."""

    root = REPOSITORY_ROOT / "data" / "test-control-byte-guard"  # Keep test files inside the repository workspace.

    def reset(self, name: str) -> Path:
        path = self.root / name  # Use one named directory per test for isolation.
        if path.exists():  # Remove stale files so each test starts clean.
            shutil.rmtree(path)  # Delete only the controlled test directory.
        path.mkdir(parents=True, exist_ok=True)  # Create the directory before the test writes files.
        return path  # Return the directory to the caller.


class TestMarkdownControlBytes:
    """Verify that the guard measures files and reports bad control bytes."""

    @pytest.fixture
    def tracked_pair(self, tmp_path: Path) -> tuple[Path, Path]:
        """Stage two clean files so the tests can change only the working tree."""
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
        first, second = tmp_path / "a guide.md", tmp_path / "b\u00e9.md"  # Git can quote the second name.
        for path in (first, second):
            path.write_bytes(b"clean\n")
        subprocess.run(["git", "add", "--", first.name, second.name], cwd=tmp_path, check=True, timeout=30)
        return first, second

    def test_tracked_edits_keep_path_order_and_byte_offsets(self, tracked_pair: tuple[Path, Path]) -> None:
        """Read unstaged bytes without text conversion or untracked input."""
        first, second = tracked_pair
        second.write_bytes(b"\x7f\x00")
        first.write_bytes(b"\xc3\xa9\t\r\n\x0b\x1f")
        (first.parent / "untracked.md").write_bytes(b"\x01")
        report = MarkdownControlByteScanner().scan_repository(first.parent)
        assert report.checked_count == 2, report.summary()
        assert report.findings == (
            ControlByteFinding(first, ((5, 0x0B), (6, 0x1F))),
            ControlByteFinding(second, ((0, 0x7F), (1, 0x00))),
        ), report.summary()

    def test_missing_tracked_file_stops_scan(self, tracked_pair: tuple[Path, Path]) -> None:
        """A missing input must not reduce the count and produce a clean report."""
        first, _ = tracked_pair
        first.unlink()
        with pytest.raises(FileNotFoundError) as error:
            MarkdownControlByteScanner().scan_repository(first.parent)
        assert error.value.filename == str(first)

    def test_tracked_reads_overlap(self, tracked_pair: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
        """Require two concurrent reads without a machine-specific speed target."""
        rendezvous = Barrier(2, timeout=5)
        read_bytes = Path.read_bytes

        def read_together(path: Path) -> bytes:
            """Hold the first read until the second starts."""
            rendezvous.wait()
            return read_bytes(path)

        monkeypatch.setattr(Path, "read_bytes", read_together)
        report = MarkdownControlByteScanner().scan_repository(tracked_pair[0].parent)
        assert report.checked_count == 2, report.summary()
        assert not report.findings, report.summary()

    def test_tracked_markdown_has_no_disallowed_control_bytes(self) -> None:
        report = MarkdownControlByteScanner().scan_repository(REPOSITORY_ROOT)  # Measure tracked Markdown files.
        print(report.summary())  # State the file count so a zero-file scan is visible in guard output.
        assert report.checked_count > 0, report.summary()  # Fail if the repository Markdown list is empty.
        assert not report.findings, report.summary()  # Fail with exact byte offsets for each affected file.

    def test_guard_reports_vertical_tab_in_project_local_file(self) -> None:
        workspace = ControlByteGuardWorkspace().reset("vertical-tab")  # Create an isolated test directory.
        try:  # Clean project-local proof files even when an assertion fails.
            bad_file = workspace / "bad.md"  # Use a Markdown file so the scanner must inspect it.
            bad_file.write_bytes(b"set routing-options\x0b bad\n")  # Write a vertical tab as failure proof.
            report = MarkdownControlByteScanner().scan_roots((workspace,))  # Scan the controlled bad file.
            print(report.summary())  # State the measured count and the bad byte location.
            assert report.checked_count == 1, report.summary()  # Prove the guard measured the bad file.
            assert len(report.findings) == 1, report.summary()  # Prove the guard reports the file.
            assert report.findings[0].path == bad_file, report.summary()  # Prove the finding names the file.
            assert report.findings[0].offsets == ((19, 0x0B),), report.summary()  # Prove the exact byte offset.
        finally:
            shutil.rmtree(workspace, ignore_errors=True)  # Remove the proof file so the worktree stays clean.
