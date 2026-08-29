"""
Build a standalone autoResume.exe.

    python build.py

Installs PyInstaller if it's missing, cleans previous output, and writes
dist/autoResume.exe. User data is untouched: it lives in the per-user data
directory, not next to the executable.
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent


def run(*args):
    print(">", " ".join(args))
    subprocess.run(args, check=True, cwd=ROOT)


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller not found, installing it.")
        run(sys.executable, "-m", "pip", "install", "pyinstaller")

    for folder in ("build", "dist"):
        target = ROOT / folder
        if target.exists():
            shutil.rmtree(target)

    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "autoResume.spec")

    exe = ROOT / "dist" / "autoResume.exe"
    if exe.exists():
        size = exe.stat().st_size / (1024 * 1024)
        print(f"\nBuilt {exe}  ({size:.0f} MB)")
        print("Copy it anywhere and run it. Settings and resumes are stored per-user.")
    else:
        raise SystemExit("Build finished but the executable is missing.")


if __name__ == "__main__":
    main()
