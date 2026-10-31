from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def copy_directory_contents(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        target = destination / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def ensure_browser_bundled(project_root: Path, dist_app_dir: Path) -> None:
    target_local_browsers = (
        dist_app_dir / "_internal" / "patchright" / "driver" / "package" / ".local-browsers"
    )
    target_sibling_browsers = dist_app_dir / "browsers"

    has_bundled_browser = (
        target_local_browsers.is_dir() and any(target_local_browsers.glob("chromium-*"))
    ) or (target_sibling_browsers.is_dir() and any(target_sibling_browsers.glob("chromium-*")))

    if has_bundled_browser:
        return

    import patchright

    source_patchright_dir = Path(patchright.__file__).parent
    source_local_browsers = source_patchright_dir / "driver" / "package" / ".local-browsers"
    if source_local_browsers.is_dir() and any(source_local_browsers.glob("chromium-*")):
        copy_directory_contents(source_local_browsers, target_local_browsers)
        return

    source_root_browsers = project_root / "browsers"
    if source_root_browsers.is_dir() and any(source_root_browsers.glob("chromium-*")):
        copy_directory_contents(source_root_browsers, target_sibling_browsers)
        return

    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            ms_playwright = Path(local_app_data) / "ms-playwright"
            if ms_playwright.is_dir() and any(ms_playwright.glob("chromium-*")):
                copy_directory_contents(ms_playwright, target_local_browsers)


def ensure_launcher_bat(project_root: Path, dist_app_dir: Path) -> None:
    bat_target = dist_app_dir / "XboxAccountManager.bat"
    bat_template = project_root / "packaging" / "XboxAccountManager.bat"
    if bat_template.is_file():
        shutil.copy2(bat_template, bat_target)
    else:
        bat_lines = [
            "@echo off\r\n",
            "setlocal\r\n",
            'cd /d "%~dp0"\r\n',
            'start "" "%~dp0XboxAccountManager.exe" %*\r\n',
        ]
        bat_target.write_text("".join(bat_lines), encoding="ascii")


def build_standalone() -> int:
    project_root = Path(__file__).resolve().parent.parent
    spec_path = project_root / "packaging" / "xbox_account_manager.spec"

    if not spec_path.is_file():
        sys.stderr.write(f"Error: spec file not found at {spec_path}\n")
        return 1

    dist_app_dir = project_root / "dist" / "XboxAccountManager"
    if dist_app_dir.is_dir():
        shutil.rmtree(dist_app_dir, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        str(spec_path),
    ]

    result = subprocess.run(cmd, cwd=project_root, check=False)
    if result.returncode != 0:
        sys.stderr.write(f"PyInstaller build failed with return code {result.returncode}\n")
        return result.returncode

    exe_candidates = [
        dist_app_dir / "XboxAccountManager.exe",
        dist_app_dir / "XboxAccountManager",
    ]
    if not any(candidate.is_file() for candidate in exe_candidates):
        sys.stderr.write(f"Error: Built executable not found in {dist_app_dir}\n")
        return 1

    schema_path = (
        dist_app_dir / "_internal" / "xbox_manager" / "infrastructure" / "db" / "schema.sql"
    )
    if not schema_path.is_file():
        direct_schema = dist_app_dir / "xbox_manager" / "infrastructure" / "db" / "schema.sql"
        if direct_schema.is_file():
            schema_path = direct_schema
        else:
            sys.stderr.write(f"Error: schema.sql was not packaged into {dist_app_dir}\n")
            return 1

    ensure_browser_bundled(project_root, dist_app_dir)
    ensure_launcher_bat(project_root, dist_app_dir)

    return 0


def main() -> int:
    return build_standalone()


if __name__ == "__main__":
    raise SystemExit(main())
