"""
Render a resume .docx to a page image so the app can show the real document
instead of a reconstruction of it.

Pipeline: .docx -> .pdf (Word or LibreOffice) -> .png (Ghostscript, Poppler,
or ImageMagick). Every stage degrades gracefully — if no rasterizer is
installed, callers fall back to their own rendering.
"""

import shutil
import subprocess
from pathlib import Path

from PIL import Image

import docx_export
import paths

CACHE_DIR = paths.DATA_DIR / "cache"
RENDER_DPI = 150


def _find(*names, globs=()):
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for pattern in globs:
        base = Path(pattern.split("*")[0]).parent
        if base.exists():
            for match in sorted(base.glob(Path(pattern).name), reverse=True):
                if match.exists():
                    return str(match)
    return None


def _ghostscript():
    return _find("gswin64c", "gswin32c", "gs",
                 globs=(r"C:\Program Files\gs\*\bin\gswin64c.exe",))


def _rasterize(pdf_path, png_path):
    """First page of the PDF to PNG. Returns True on success."""
    gs = _ghostscript()
    if gs:
        cmd = [gs, "-q", "-dNOPAUSE", "-dBATCH", "-dFirstPage=1", "-dLastPage=1",
               "-sDEVICE=png16m", f"-r{RENDER_DPI}", f"-sOutputFile={png_path}",
               str(pdf_path)]
        if _run(cmd) and png_path.exists():
            return True

    pdftoppm = _find("pdftoppm")
    if pdftoppm:
        stem = png_path.with_suffix("")
        if _run([pdftoppm, "-png", "-r", str(RENDER_DPI), "-f", "1", "-l", "1",
                 "-singlefile", str(pdf_path), str(stem)]) and png_path.exists():
            return True

    magick = _find("magick", "convert")
    if magick:
        cmd = [magick, "-density", str(RENDER_DPI), f"{pdf_path}[0]", str(png_path)]
        if _run(cmd) and png_path.exists():
            return True

    return False


def _run(cmd):
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return True
    except (subprocess.SubprocessError, OSError):
        return False


def page_image(docx_path: Path, width_px: int) -> Image.Image | None:
    """The first page of `docx_path`, scaled to `width_px`. None if unrenderable."""
    docx_path = Path(docx_path)
    if not docx_path.exists():
        return None

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    png = CACHE_DIR / (docx_path.stem + ".png")

    if not png.exists() or png.stat().st_mtime < docx_path.stat().st_mtime:
        pdf = CACHE_DIR / (docx_path.stem + ".pdf")
        converted = (docx_export._pdf_via_word(docx_path, pdf)
                     or docx_export._pdf_via_libreoffice(docx_path, pdf))
        if not converted or not _rasterize(pdf, png):
            return None

    try:
        image = Image.open(png)
        image.load()
    except OSError:
        return None

    if width_px and image.width != width_px:
        height = round(image.height * width_px / image.width)
        image = image.resize((width_px, height), Image.LANCZOS)
    return image


def clear(docx_path: Path):
    """Drop cached artifacts for one resume — used when it's deleted."""
    stem = Path(docx_path).stem
    for suffix in (".png", ".pdf"):
        (CACHE_DIR / (stem + suffix)).unlink(missing_ok=True)
