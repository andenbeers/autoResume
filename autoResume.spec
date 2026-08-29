# PyInstaller build spec.  Build with:  pyinstaller autoResume.spec
#
# Produces dist/autoResume.exe. Prompts and schemas are bundled read-only;
# the profile, resumes, keys, and settings live in the per-user data directory
# (see paths.py), so the executable can sit anywhere, including Program Files.

import customtkinter
from pathlib import Path

CTK_DIR = Path(customtkinter.__file__).parent

# Text assets the app reads at runtime. Everything else is user data.
ASSETS = [
    "resume_schema.json",
    "cover_letter_schema.json",
    "profile_schema.json",
    "system_prompt.md",
    "cover_letter_prompt.md",
    "import_prompt.md",
    "generic_prompt.md",
]

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=[],
    datas=[(name, ".") for name in ASSETS] + [(str(CTK_DIR), "customtkinter")],
    hiddenimports=[
        "PIL._tkinter_finder",
        "google.genai",
        "anthropic",
        "win32com.client",
        "pythoncom",
    ],
    hookspath=[],
    runtime_hooks=[],
    # Excluded to keep the build small: pulled in transitively, never used here.
    excludes=["matplotlib", "numpy", "pandas", "scipy", "pytest", "IPython"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="autoResume",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,   # GUI app: no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
