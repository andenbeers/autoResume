"""
Export a tailored resume to .docx (and .pdf), matching the style of
Resume_Aug2026.docx: Times New Roman, US Letter, narrow margins, centered
name, ruled section headings, right-tabbed dates, hanging-indent bullets.

Writes the OOXML by hand — no python-docx dependency, so the GUI stays fast
to launch. PDF conversion goes through Word (pywin32) or LibreOffice.
"""

import os
import re
import shutil
import subprocess
import zipfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

# --- page geometry, in DXA (1440 per inch), taken from the reference resume
PAGE_W, PAGE_H = 12240, 15840
MARGIN_X, MARGIN_Y = 900, 400
RIGHT_TAB = PAGE_W - 2 * MARGIN_X  # dates/locations land flush on the right margin

# --- base type sizes in points; scaled down if the resume overflows one page
NAME_PT = 20.0
CONTACT_PT = 10.0
HEADING_PT = 12.0
BODY_PT = 10.5

# Fixed sections, in page order. Any of them may be absent: a resume with no
# projects section is normal outside software.
SECTION_ORDER = [
    ("education", "EDUCATION"),
    ("experience", "EXPERIENCE"),
    ("projects", "PROJECTS"),
    ("skills", "SKILLS"),
    ("leadership", "LEADERSHIP & EXTRACURRICULARS"),
]

# Where a custom section's `placement` value drops it into that order.
PLACEMENT_AFTER = {
    "after_education": "education",
    "after_experience": "experience",
    "after_projects": "projects",
    "end": None,
}

SHRINK_STEPS = [1.0, 0.97, 0.94, 0.91, 0.88, 0.85, 0.82, 0.79, 0.76]

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')


class ExportError(Exception):
    pass


# ------------------------------------------------------------------ xml helpers


def _sz(pt, scale):
    """Point size -> half-points, as Word wants it."""
    return int(round(pt * scale * 2))


def _run(text, pt, scale, bold=False, italic=False, caps=False):
    if caps:
        text = text.upper()
    props = ['<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"'
             ' w:cs="Times New Roman" w:eastAsia="Times New Roman"/>']
    if bold:
        props.append('<w:b w:val="1"/><w:bCs w:val="1"/>')
    if italic:
        props.append('<w:i w:val="1"/><w:iCs w:val="1"/>')
    half = _sz(pt, scale)
    props.append(f'<w:sz w:val="{half}"/><w:szCs w:val="{half}"/>')
    body = "".join(
        "<w:tab/>" if part == "\t" else
        f'<w:t xml:space="preserve">{escape(part)}</w:t>'
        for part in re.split(r"(\t)", text) if part != ""
    )
    return f'<w:r><w:rPr>{"".join(props)}</w:rPr>{body}</w:r>'


def _para(runs, before=0, after=0, scale=1.0, center=False,
          rule=False, tab=False, bullet=False):
    p = ["<w:pPr>"]
    if bullet:
        p.append('<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>')
        p.append('<w:ind w:left="360" w:hanging="360"/>')
    if tab:
        p.append(f'<w:tabs><w:tab w:val="right" w:pos="{RIGHT_TAB}"/></w:tabs>')
    if rule:
        p.append('<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1"'
                 ' w:color="000000"/></w:pBdr>')
    if center:
        p.append('<w:jc w:val="center"/>')
    p.append(f'<w:spacing w:before="{int(before * scale)}"'
             f' w:after="{int(after * scale)}" w:line="240" w:lineRule="auto"/>')
    p.append("</w:pPr>")
    return f'<w:p>{"".join(p)}{"".join(runs)}</w:p>'


# ------------------------------------------------------------- document content


def _heading(title, scale):
    return _para([_run(title, HEADING_PT, scale, bold=True, caps=True)],
                 before=100, after=40, scale=scale, rule=True)


def _title_line(left, right, scale, italic=False):
    """Bold (or italic) left-hand text with right-tabbed text on the same line."""
    text = f"{left}\t{right}" if right else left
    return _para([_run(text, BODY_PT, scale, bold=not italic, italic=italic)],
                 before=0 if italic else 60, after=20 if italic else 0,
                 scale=scale, tab=True)


def _bullets(items, scale):
    return [_para([_run(b, BODY_PT, scale)], after=40, scale=scale, bullet=True)
            for b in items or []]


def _project_title(entry):
    name, subtitle = entry.get("name", ""), entry.get("subtitle", "")
    if not subtitle:
        return name
    # a URL goes in parentheses; a tech list is separated by a pipe
    looks_like_url = bool(re.match(r"^(https?://|www\.|[\w-]+\.[a-z]{2,}(/|$))",
                                   subtitle.strip(), re.I))
    return f"{name} ({subtitle})" if looks_like_url else f"{name} | {subtitle}"


def _section_paragraphs(key, resume, scale):
    out = []
    if key == "skills":
        for group in resume.get("skills") or []:
            items = ", ".join(group.get("items", []))
            out.append(_para(
                [_run(f"{group.get('category', '')}: ", BODY_PT, scale, bold=True),
                 _run(items, BODY_PT, scale)],
                before=0, after=40, scale=scale))
        return out

    for entry in resume.get(key) or []:
        if key == "education":
            out.append(_title_line(entry.get("school", ""), entry.get("location", ""), scale))
            second = entry.get("degree", "")
            if entry.get("gpa"):
                second = f"{second} | GPA: {entry['gpa']}" if second else f"GPA: {entry['gpa']}"
            if second:
                out.append(_title_line(second, "", scale, italic=True))
        elif key == "experience":
            dates = " – ".join(x for x in [entry.get("start_date"), entry.get("end_date")] if x)
            out.append(_title_line(entry.get("title", ""), dates, scale))
            out.append(_title_line(entry.get("organization", ""),
                                   entry.get("location", ""), scale, italic=True))
        elif key == "projects":
            out.append(_title_line(_project_title(entry), "", scale))
        elif key == "leadership":
            out.append(_title_line(entry.get("title", ""), entry.get("dates", ""), scale))
            if entry.get("organization"):
                out.append(_title_line(entry["organization"], entry.get("location", ""),
                                       scale, italic=True))
        out.extend(_bullets(entry.get("bullets"), scale))
    return out


def _page_sections(resume):
    """The order sections print in.

    An explicit `section_order` wins: it comes from the arrangement the user
    dragged into place. Without one, fall back to the fixed order with custom
    sections dropped in at their model-chosen placement.
    """
    custom = [c for c in (resume.get("additional_sections") or []) if c.get("entries")]
    titles = dict(SECTION_ORDER)

    explicit = resume.get("section_order")
    if explicit:
        ordered = []
        for name in explicit:
            if name in titles:
                ordered.append((name, titles[name]))
                continue
            match = next((c for c in custom
                          if c.get("title", "").strip().lower() == name.strip().lower()),
                         None)
            if match:
                ordered.append((match, match.get("title", "").upper()))
        # anything the order forgot still gets printed rather than silently lost
        named = {n.strip().lower() for n in explicit}
        for key, title in SECTION_ORDER:
            if key not in named:
                ordered.append((key, title))
        for section in custom:
            if section.get("title", "").strip().lower() not in named:
                ordered.append((section, section.get("title", "").upper()))
        return ordered

    ordered = []
    for key, title in SECTION_ORDER:
        ordered.append((key, title))
        for section in custom:
            if PLACEMENT_AFTER.get(section.get("placement"), None) == key:
                ordered.append((section, section.get("title", "").upper()))
    for section in custom:
        placement = section.get("placement")
        if placement not in PLACEMENT_AFTER or PLACEMENT_AFTER[placement] is None:
            ordered.append((section, section.get("title", "").upper()))
    return ordered


def _custom_paragraphs(section, scale):
    """A field-specific section: same visual grammar as the fixed ones."""
    out = []
    for entry in section.get("entries") or []:
        out.append(_title_line(entry.get("title", ""), entry.get("right_text", ""), scale))
        if entry.get("subtitle"):
            out.append(_title_line(entry["subtitle"], "", scale, italic=True))
        out.extend(_bullets(entry.get("bullets"), scale))
    return out


def _document_xml(resume, scale):
    h = resume.get("header", {})
    paras = [_para([_run(h.get("name", ""), NAME_PT, scale, bold=True, caps=True)],
                   after=40, scale=scale, center=True)]

    contact = " | ".join(x for x in [h.get("location"), h.get("email"),
                                     h.get("phone"), *h.get("links", [])] if x)
    after = 40 if h.get("eligibility_line") else 120
    paras.append(_para([_run(contact, CONTACT_PT, scale)],
                       after=after, scale=scale, center=True))
    if h.get("eligibility_line"):
        paras.append(_para([_run(h["eligibility_line"], CONTACT_PT, scale, bold=True)],
                           after=120, scale=scale, center=True))

    if resume.get("summary"):
        paras.append(_heading("SUMMARY", scale))
        paras.append(_para([_run(resume["summary"], BODY_PT, scale)],
                           before=20, after=40, scale=scale))

    for key, title in _page_sections(resume):
        body = (_custom_paragraphs(key, scale) if isinstance(key, dict)
                else _section_paragraphs(key, resume, scale))
        if body:
            paras.append(_heading(title, scale))
            paras.extend(body)

    sect = (f'<w:sectPr><w:pgSz w:w="{PAGE_W}" w:h="{PAGE_H}" w:orient="portrait"/>'
            f'<w:pgMar w:top="{MARGIN_Y}" w:bottom="{MARGIN_Y}" w:left="{MARGIN_X}"'
            f' w:right="{MARGIN_X}" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document {NS}><w:body>{"".join(paras)}{sect}</w:body></w:document>')


# ----------------------------------------------------------------- package parts

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
</Types>"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>
</Relationships>"""

_NUMBERING = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering {NS}>
<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>
<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="&#9679;"/>
<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="360" w:hanging="360"/></w:pPr>
<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:hint="default"/></w:rPr>
</w:lvl></w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
</w:numbering>"""


def _styles_xml(scale):
    half = _sz(BODY_PT, scale)
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles {NS}>
<w:docDefaults><w:rPrDefault><w:rPr>
<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman" w:eastAsia="Times New Roman"/>
<w:sz w:val="{half}"/><w:szCs w:val="{half}"/><w:lang w:val="en-US"/>
</w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr></w:pPrDefault>
</w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
</w:styles>"""


def _write_package(resume, path, scale):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/styles.xml", _styles_xml(scale))
        z.writestr("word/numbering.xml", _NUMBERING)
        z.writestr("word/document.xml", _document_xml(resume, scale))


# -------------------------------------------------------------- one-page fitting


def _estimated_lines(resume):
    """Rough line count, used when Word isn't available to measure for real."""
    lines = 4  # name, contact, breathing room
    for section in resume.get("additional_sections") or []:
        entries = section.get("entries") or []
        if entries:
            lines += 2 + sum(2 + len(e.get("bullets", [])) for e in entries)
    for key, _ in SECTION_ORDER:
        entries = resume.get(key) or []
        if not entries:
            continue
        lines += 2
        if key == "skills":
            lines += sum(1 + len(", ".join(g.get("items", []))) // 105 for g in entries)
            continue
        for entry in entries:
            lines += 1 if key == "projects" else 2
            lines += sum(1 + len(b) // 105 for b in entry.get("bullets", []))
    return lines


class _WordSession:
    """One Word instance reused across page measurements and PDF export.

    Launching Word costs a second or two, so the one-page fit loop opens it
    once instead of per attempt. Every method is best-effort: if Word isn't
    installed or misbehaves, callers fall back to estimates.
    """

    def __init__(self):
        self.word = None
        self._com = None

    def __enter__(self):
        try:
            import pythoncom
            import win32com.client
        except ImportError:
            return self
        self._com = pythoncom
        try:
            pythoncom.CoInitialize()
            self.word = win32com.client.DispatchEx("Word.Application")
            self.word.Visible = False
            self.word.DisplayAlerts = 0
        except Exception:  # noqa: BLE001 - no Word available
            self.word = None
        return self

    def __exit__(self, *exc):
        if self.word is not None:
            try:
                self.word.Quit()
            except Exception:  # noqa: BLE001
                pass
            self.word = None
        if self._com is not None:
            try:
                self._com.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
        return False

    @property
    def available(self):
        return self.word is not None

    def _open(self, path):
        return self.word.Documents.Open(str(Path(path).resolve()), ReadOnly=True,
                                        AddToRecentFiles=False, Visible=False)

    def page_count(self, path):
        if not self.available:
            return None
        doc = None
        try:
            doc = self._open(path)
            doc.Repaginate()
            return int(doc.ComputeStatistics(2))  # wdStatisticPages
        except Exception:  # noqa: BLE001
            return None
        finally:
            if doc is not None:
                try:
                    doc.Close(False)
                except Exception:  # noqa: BLE001
                    pass

    def to_pdf(self, docx_path, pdf_path):
        if not self.available:
            return False
        doc = None
        try:
            doc = self._open(docx_path)
            doc.ExportAsFixedFormat(str(Path(pdf_path).resolve()), 17)  # wdExportFormatPDF
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            if doc is not None:
                try:
                    doc.Close(False)
                except Exception:  # noqa: BLE001
                    pass


def _fits_by_estimate(resume, scale):
    """Fallback when Word can't measure: ~50 body lines fit a page at full size."""
    return _estimated_lines(resume) * scale <= 50


def write_docx(resume: dict, path: Path, report: dict = None) -> Path:
    """Write a one-page .docx, shrinking type slightly if it spills onto page two.

    `report`, if given, is filled in with the scale used, the measured page
    count (None when Word couldn't measure), and whether it actually fit — so
    callers can tell the user to trim instead of silently shipping two pages.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    report = report if report is not None else {}

    if resume.get("fit_one_page") is False:
        # a complete master resume is meant to run long; shrinking it is wrong
        _write_package(resume, path, 1.0)
        with _WordSession() as word:
            report.update(scale=1.0, fits=True, measured=word.available,
                          pages=word.page_count(path))
        return path

    with _WordSession() as word:
        for scale in SHRINK_STEPS:
            _write_package(resume, path, scale)
            report.update(scale=scale, pages=None, fits=True, measured=word.available)

            if not word.available:
                report["fits"] = _fits_by_estimate(resume, scale)
                if report["fits"] or scale == SHRINK_STEPS[-1]:
                    return path
                continue

            pages = word.page_count(path)
            report["pages"] = pages
            if pages is None:
                report["measured"] = False
                return path
            if pages <= 1:
                return path
            report["fits"] = False
    return path


# ------------------------------------------------------------------ pdf


def _pdf_via_word(docx_path, pdf_path):
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return False

    pythoncom.CoInitialize()
    word = doc = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        doc = word.Documents.Open(str(Path(docx_path).resolve()), ReadOnly=True,
                                  AddToRecentFiles=False, Visible=False)
        doc.ExportAsFixedFormat(str(Path(pdf_path).resolve()), 17)  # wdExportFormatPDF
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        if doc is not None:
            try:
                doc.Close(False)
            except Exception:  # noqa: BLE001
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:  # noqa: BLE001
                pass
        pythoncom.CoUninitialize()


def _pdf_via_libreoffice(docx_path, pdf_path):
    soffice = shutil.which("soffice") or shutil.which("soffice.exe")
    if not soffice:
        for candidate in [r"C:\Program Files\LibreOffice\program\soffice.exe",
                          r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"]:
            if Path(candidate).exists():
                soffice = candidate
                break
    if not soffice:
        return False

    pdf_path = Path(pdf_path)
    try:
        subprocess.run([soffice, "--headless", "--convert-to", "pdf",
                        "--outdir", str(pdf_path.parent), str(docx_path)],
                       check=True, capture_output=True, timeout=120)
    except (subprocess.SubprocessError, OSError):
        return False

    produced = pdf_path.parent / (Path(docx_path).stem + ".pdf")
    if produced != pdf_path and produced.exists():
        produced.replace(pdf_path)
    return pdf_path.exists()


def write_pdf(resume: dict, path: Path) -> Path:
    """Render the same one-page layout to PDF, via the .docx."""
    path = Path(path)
    docx_path = path.with_suffix(".docx")
    existed = docx_path.exists()
    if not existed:
        write_docx(resume, docx_path)

    if not (_pdf_via_word(docx_path, path) or _pdf_via_libreoffice(docx_path, path)):
        if not existed:
            docx_path.unlink(missing_ok=True)
        raise ExportError(
            "Couldn't convert to PDF — needs Microsoft Word or LibreOffice installed. "
            "The .docx exported fine; open it and Save As PDF.")
    return path

# ---------------------------------------------------------------- cover letter

# A letter breathes more than a resume: wider margins, looser leading.
LETTER_MARGIN_X = 1080
LETTER_MARGIN_Y = 1080
LETTER_SHRINK_STEPS = [1.0, 0.97, 0.94, 0.91, 0.88]


def _letter_para(runs, after=0, scale=1.0, center=False, line=260):
    p = ["<w:pPr>"]
    if center:
        p.append('<w:jc w:val="center"/>')
    p.append(f'<w:spacing w:before="0" w:after="{int(after * scale)}"'
             f' w:line="{line}" w:lineRule="auto"/>')
    p.append("</w:pPr>")
    return f'<w:p>{"".join(p)}{"".join(runs)}</w:p>'


def _letter_xml(letter, resume, scale):
    """Same letterhead as the resume, so the two documents read as a set."""
    h = (resume or {}).get("header", {})
    paras = [_letter_para([_run(h.get("name", ""), NAME_PT, scale, bold=True, caps=True)],
                          after=40, scale=scale, center=True)]

    contact = " | ".join(x for x in [h.get("location"), h.get("email"),
                                     h.get("phone"), *h.get("links", [])] if x)
    if contact:
        paras.append(_letter_para([_run(contact, CONTACT_PT, scale)],
                                  after=60, scale=scale, center=True))

    # a rule under the letterhead, matching the resume's section rules
    paras.append(_para([], before=0, after=200, scale=scale, rule=True))

    paras.append(_letter_para([_run(datetime.now().strftime("%B %-d, %Y")
                                    if os.name != "nt"
                                    else datetime.now().strftime("%B %#d, %Y"),
                                    BODY_PT, scale)], after=200, scale=scale))

    recipient = letter.get("recipient") or {}
    lines = [recipient.get(k) for k in ("name", "title", "company", "location")]
    lines = [x for x in lines if x]
    for line in lines:
        paras.append(_letter_para([_run(line, BODY_PT, scale)], after=0, scale=scale))
    if lines:
        paras.append(_letter_para([_run("", BODY_PT, scale)], after=160, scale=scale))

    paras.append(_letter_para([_run(letter.get("greeting", "Dear Hiring Manager,"),
                                    BODY_PT, scale)], after=160, scale=scale))

    for paragraph in letter.get("paragraphs") or []:
        paras.append(_letter_para([_run(paragraph, BODY_PT, scale)],
                                  after=160, scale=scale))

    paras.append(_letter_para([_run(letter.get("closing", "Sincerely,"),
                                    BODY_PT, scale)], after=280, scale=scale))
    paras.append(_letter_para([_run(h.get("name", ""), BODY_PT, scale)],
                              after=0, scale=scale))

    sect = (f'<w:sectPr><w:pgSz w:w="{PAGE_W}" w:h="{PAGE_H}" w:orient="portrait"/>'
            f'<w:pgMar w:top="{LETTER_MARGIN_Y}" w:bottom="{LETTER_MARGIN_Y}"'
            f' w:left="{LETTER_MARGIN_X}" w:right="{LETTER_MARGIN_X}"'
            f' w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document {NS}><w:body>{"".join(paras)}{sect}</w:body></w:document>')


def _write_letter_package(letter, resume, path, scale):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/styles.xml", _styles_xml(scale))
        z.writestr("word/numbering.xml", _NUMBERING)
        z.writestr("word/document.xml", _letter_xml(letter, resume, scale))


def _letter_fits_by_estimate(letter, scale):
    words = sum(len(p.split()) for p in letter.get("paragraphs") or [])
    return (words / 11 + 14) * scale <= 44


def write_cover_letter(letter: dict, resume: dict, path: Path,
                       report: dict = None) -> Path:
    """One-page cover letter on the resume's letterhead."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    report = report if report is not None else {}

    with _WordSession() as word:
        for scale in LETTER_SHRINK_STEPS:
            _write_letter_package(letter, resume, path, scale)
            report.update(scale=scale, pages=None, fits=True, measured=word.available)
            if not word.available:
                report["fits"] = _letter_fits_by_estimate(letter, scale)
                if report["fits"] or scale == LETTER_SHRINK_STEPS[-1]:
                    return path
                continue
            pages = word.page_count(path)
            report["pages"] = pages
            if pages is None:
                report["measured"] = False
                return path
            if pages <= 1:
                return path
            report["fits"] = False
    return path


def write_cover_letter_pdf(letter: dict, resume: dict, path: Path) -> Path:
    path = Path(path)
    docx_path = path.with_suffix(".docx")
    existed = docx_path.exists()
    if not existed:
        write_cover_letter(letter, resume, docx_path)
    if not (_pdf_via_word(docx_path, path) or _pdf_via_libreoffice(docx_path, path)):
        if not existed:
            docx_path.unlink(missing_ok=True)
        raise ExportError(
            "Couldn't convert to PDF - needs Microsoft Word or LibreOffice installed. "
            "The .docx exported fine; open it and Save As PDF.")
    return path
