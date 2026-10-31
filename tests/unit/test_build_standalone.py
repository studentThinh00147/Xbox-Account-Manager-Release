from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import scripts.build_windows as build_windows_module
from scripts.build_standalone import (
    build_standalone,
    copy_directory_contents,
    ensure_browser_bundled,
    ensure_launcher_bat,
    main,
)


@pytest.mark.unit
class TestBuildStandaloneHelpers:
    """Verify standalone packaging helper routines."""

    def test_copy_directory_contents(self, tmp_path: Path) -> None:
        source = tmp_path / "src"
        source.mkdir()
        sub = source / "nested"
        sub.mkdir()
        (source / "file1.txt").write_text("content1")
        (sub / "file2.txt").write_text("content2")

        dest = tmp_path / "dst"
        copy_directory_contents(source, dest)

        assert (dest / "file1.txt").read_text() == "content1"
        assert (dest / "nested" / "file2.txt").read_text() == "content2"

    def test_ensure_launcher_bat_from_template(self, tmp_path: Path) -> None:
        root = tmp_path / "proj"
        root.mkdir()
        pkg = root / "packaging"
        pkg.mkdir()
        (pkg / "XboxAccountManager.bat").write_bytes(b"@echo off\r\nstart\r\n")

        dist = root / "dist" / "XboxAccountManager"
        dist.mkdir(parents=True)

        ensure_launcher_bat(root, dist)

        target = dist / "XboxAccountManager.bat"
        assert target.is_file()
        assert target.read_bytes() == b"@echo off\r\nstart\r\n"

    def test_ensure_launcher_bat_fallback(self, tmp_path: Path) -> None:
        root = tmp_path / "empty_proj"
        root.mkdir()
        dist = root / "dist" / "XboxAccountManager"
        dist.mkdir(parents=True)

        ensure_launcher_bat(root, dist)

        target = dist / "XboxAccountManager.bat"
        assert target.is_file()
        assert "XboxAccountManager.exe" in target.read_text()

    def test_ensure_browser_bundled_noop_if_present(self, tmp_path: Path) -> None:
        root = tmp_path / "proj"
        dist = root / "dist" / "XboxAccountManager"
        local_b = dist / "_internal" / "patchright" / "driver" / "package" / ".local-browsers"
        local_b.mkdir(parents=True)
        (local_b / "chromium-1200").mkdir()

        ensure_browser_bundled(root, dist)

        assert (local_b / "chromium-1200").is_dir()

    def test_ensure_browser_bundled_copies_from_root_browsers(self, tmp_path: Path) -> None:
        root = tmp_path / "proj"
        source_b = root / "browsers"
        source_b.mkdir(parents=True)
        (source_b / "chromium-1248").mkdir()

        dist = root / "dist" / "XboxAccountManager"
        dist.mkdir(parents=True)

        ensure_browser_bundled(root, dist)

        target = dist / "browsers" / "chromium-1248"
        assert target.is_dir()


@pytest.mark.unit
class TestBuildStandaloneExecution:
    """Verify build orchestration validation and error handling."""

    def test_build_standalone_missing_spec_returns_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake_file = tmp_path / "scripts" / "build_standalone.py"
        fake_file.parent.mkdir()
        monkeypatch.setattr("scripts.build_standalone.__file__", str(fake_file))

        code = build_standalone()

        assert code == 1

    def test_build_standalone_pyinstaller_failure(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        proj = tmp_path / "proj"
        scripts_dir = proj / "scripts"
        scripts_dir.mkdir(parents=True)
        spec_dir = proj / "packaging"
        spec_dir.mkdir(parents=True)
        (spec_dir / "xbox_account_manager.spec").touch()

        fake_file = scripts_dir / "build_standalone.py"
        monkeypatch.setattr("scripts.build_standalone.__file__", str(fake_file))

        fake_run = MagicMock(return_value=subprocess.CompletedProcess(args=[], returncode=42))
        monkeypatch.setattr(subprocess, "run", fake_run)

        code = build_standalone()

        assert code == 42

    def test_build_standalone_missing_executable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        proj = tmp_path / "proj"
        scripts_dir = proj / "scripts"
        scripts_dir.mkdir(parents=True)
        spec_dir = proj / "packaging"
        spec_dir.mkdir(parents=True)
        (spec_dir / "xbox_account_manager.spec").touch()

        fake_file = scripts_dir / "build_standalone.py"
        monkeypatch.setattr("scripts.build_standalone.__file__", str(fake_file))

        fake_run = MagicMock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
        monkeypatch.setattr(subprocess, "run", fake_run)

        code = build_standalone()

        assert code == 1

    def test_build_standalone_missing_schema(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        proj = tmp_path / "proj"
        scripts_dir = proj / "scripts"
        scripts_dir.mkdir(parents=True)
        spec_dir = proj / "packaging"
        spec_dir.mkdir(parents=True)
        (spec_dir / "xbox_account_manager.spec").touch()

        dist_app = proj / "dist" / "XboxAccountManager"
        dist_app.mkdir(parents=True)
        (dist_app / "XboxAccountManager.exe").touch()

        fake_file = scripts_dir / "build_standalone.py"
        monkeypatch.setattr("scripts.build_standalone.__file__", str(fake_file))

        fake_run = MagicMock(return_value=subprocess.CompletedProcess(args=[], returncode=0))
        monkeypatch.setattr(subprocess, "run", fake_run)

        code = build_standalone()

        assert code == 1

    def test_build_standalone_success(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        proj = tmp_path / "proj"
        scripts_dir = proj / "scripts"
        scripts_dir.mkdir(parents=True)
        spec_dir = proj / "packaging"
        spec_dir.mkdir(parents=True)
        (spec_dir / "xbox_account_manager.spec").touch()

        dist_app = proj / "dist" / "XboxAccountManager"

        fake_file = scripts_dir / "build_standalone.py"
        monkeypatch.setattr("scripts.build_standalone.__file__", str(fake_file))

        def mock_pyinstaller_run(
            *_args: object, **_kwargs: object
        ) -> subprocess.CompletedProcess[bytes]:
            dist_app.mkdir(parents=True, exist_ok=True)
            (dist_app / "XboxAccountManager.exe").touch()
            schema_dir = dist_app / "_internal" / "xbox_manager" / "infrastructure" / "db"
            schema = schema_dir / "schema.sql"
            schema_dir.mkdir(parents=True, exist_ok=True)
            schema.touch()
            return subprocess.CompletedProcess(args=[], returncode=0)

        monkeypatch.setattr(subprocess, "run", mock_pyinstaller_run)

        code = build_standalone()

        assert code == 0
        assert (dist_app / "XboxAccountManager.bat").is_file()

    def test_main_calls_build_standalone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("scripts.build_standalone.build_standalone", lambda: 0)
        assert main() == 0

    def test_build_windows_main(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(build_windows_module, "build_standalone", lambda: 0)
        assert build_windows_module.main() == 0
