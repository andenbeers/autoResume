"""
Core resume-generation logic, shared by the CLI (generate_resume.py) and the GUI (app.py).
"""

import json
import re
from datetime import datetime
from pathlib import Path

import docx_export
import paths
import providers


# How far the model may go past the master profile. The GUI's meter maps 1:1
# onto these; the prompt carries the full behavioural spec for each.
EXAGGERATION_LEVELS = {
    1: ("Strict", "Only what your notes actually say. Rewording and reordering, nothing more."),
    2: ("Polished", "Real work reframed in the posting's vocabulary, with the matching parts up front."),
    3: ("Confident", "The strongest defensible reading of your notes, naming skills the work clearly required."),
    4: ("Stretch", "Adds adjacent detail that is credible from real work. Python in your notes can become "
                   "NumPy and pandas proficiency. No invented jobs or projects."),
    5: ("Maximum", "Invents whatever the posting asks for, real material first. Expect to defend claims "
                   "you have never touched."),
}
DEFAULT_LEVEL = 2

# True at every level: these are checked in background screens, so the prompt
# forbids fabricating them even at 5.
PROTECTED_FACTS = ("education", "employers", "titles", "dates",
                   "certifications", "citizenship and clearance")


# Prompts and schemas ship with the app; everything else is user data.
SCHEMA_PATH = paths.asset("resume_schema.json")
SYSTEM_PROMPT_PATH = paths.asset("system_prompt.md")
COVER_SCHEMA_PATH = paths.asset("cover_letter_schema.json")
COVER_PROMPT_PATH = paths.asset("cover_letter_prompt.md")
PROFILE_SCHEMA_PATH = paths.asset("profile_schema.json")
IMPORT_PROMPT_PATH = paths.asset("import_prompt.md")
GENERIC_PROMPT_PATH = paths.asset("generic_prompt.md")

DATA_DIR = paths.DATA_DIR
PROFILE_PATH = DATA_DIR / "master_profile.json"
SETTINGS_PATH = DATA_DIR / "settings.json"
OUTPUT_DIR = paths.OUTPUT_DIR


class ResumeError(Exception):
    """Anything the user can fix: missing key, bad profile, refused API call."""


def provider() -> str:
    name = load_settings().get("provider", providers.DEFAULT_PROVIDER)
    return name if name in providers.PROVIDERS else providers.DEFAULT_PROVIDER


def model_choices(for_provider: str = None) -> list:
    """Models offered in the picker: the live list if we've fetched one, else
    the bundled fallback. Availability differs per key, so the live list wins."""
    name = for_provider or provider()
    cached = load_settings().get("model_lists", {}).get(name)
    return cached or providers.PROVIDERS[name]["models"]


def model(for_provider: str = None) -> str:
    """The user's pick, else the provider's preferred default, else the best
    available. The preferred default is named explicitly so a live model list
    can't quietly change which model this app runs on."""
    name = for_provider or provider()
    choices = model_choices(name)
    saved = load_settings().get("models", {}).get(name)
    if saved in choices:
        return saved
    preferred = providers.PROVIDERS[name].get("default_model")
    if preferred in choices:
        return preferred
    return choices[0]


def model_label() -> str:
    return f"{providers.PROVIDERS[provider()]['label']} · {model()}"


def load_settings() -> dict:
    """Small app preferences — currently just where the user last exported to."""
    if not SETTINGS_PATH.exists():
        return {}
    try:
        return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_setting(key: str, value) -> None:
    settings = load_settings()
    settings[key] = value
    try:
        paths.ensure()
        SETTINGS_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    except OSError:
        pass  # a lost preference isn't worth interrupting the user over


def last_export_dir() -> str:
    saved = load_settings().get("export_dir")
    if saved and Path(saved).is_dir():
        return saved
    downloads = Path.home() / "Downloads"
    return str(downloads if downloads.is_dir() else Path.home())


def load_tool_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def load_profile() -> dict:
    if not PROFILE_PATH.exists():
        return blank_profile()
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def blank_profile() -> dict:
    return {
        "header": {"name": "", "location": "", "email": "", "phone": "", "links": []},
        "eligibility": {"notes": ""},
        "education": [],
        "experience": [],
        "projects": [],
        "skills": {"notes": ""},
        "leadership": [],
        "additional_sections": [],
        "field": "",
        "summary": {"text": "", "allow_rewrite": True},
        "section_order": list(DEFAULT_SECTION_ORDER),
    }


def save_profile(profile: dict) -> None:
    """Write via a temp file so a crash mid-write can't shred the profile."""
    paths.ensure()
    tmp = PROFILE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    tmp.replace(PROFILE_PATH)


# Page order before the user rearranges anything. The professional summary is
# not in this list: it always prints directly under the contact block, ahead of
# every section. Work history leads, then education, then everything else.
DEFAULT_SECTION_ORDER = ["experience", "education", "projects", "skills", "leadership"]


def profile_summary(profile: dict) -> dict:
    """Tolerates the older shape, where summary was a plain string."""
    summary = profile.get("summary")
    if isinstance(summary, str):
        return {"text": summary, "allow_rewrite": True}
    if isinstance(summary, dict):
        return {"text": summary.get("text", ""),
                "allow_rewrite": bool(summary.get("allow_rewrite", True))}
    return {"text": "", "allow_rewrite": True}


def section_order(profile: dict) -> list:
    """The user's arrangement, repaired against what the profile actually holds.

    Anything missing is appended and anything stale is dropped, so a hand-edited
    or older profile can't lose a section or print an empty heading.
    """
    available = list(DEFAULT_SECTION_ORDER)
    available += [s.get("title", "") for s in profile.get("additional_sections") or []
                  if s.get("title")]

    saved = [x for x in (profile.get("section_order") or []) if x in available]
    saved += [x for x in available if x not in saved]
    return saved


def apply_section_order(resume: dict, profile: dict) -> dict:
    """Force the page order to the profile's arrangement.

    The model is asked to echo it, but this is not left to chance: order is a
    direct instruction from the user, so it is applied in code afterwards.
    """
    present = []
    for name in section_order(profile):
        if name in DEFAULT_SECTION_ORDER:
            if resume.get(name):
                present.append(name)
        elif any(sec.get("title", "").strip().lower() == name.strip().lower()
                 for sec in resume.get("additional_sections") or []):
            present.append(name)
    resume["section_order"] = present
    return resume


def _summary_instruction(profile: dict) -> str:
    summary = profile_summary(profile)
    if not summary["text"]:
        return "PROFESSIONAL SUMMARY: none. Omit the summary field."
    if summary["allow_rewrite"]:
        return ("PROFESSIONAL SUMMARY (you may rewrite it for this posting, but "
                f"every claim must stay supported by the profile):\n{summary['text']}")
    return ("PROFESSIONAL SUMMARY (locked, reproduce word for word in the summary "
            f"field, no edits at all):\n{summary['text']}")


def generate_generic(master_profile: dict) -> dict:
    """One resume containing everything, in the profile's own order."""
    schema = load_tool_schema()["input_schema"]
    system_prompt = GENERIC_PROMPT_PATH.read_text(encoding="utf-8")

    user_content = (
        "MASTER PROFILE:\n"
        f"{json.dumps(master_profile, indent=2)}\n\n"
        f"SECTION ORDER (reproduce exactly): {section_order(master_profile)}\n\n"
        f"{_summary_instruction(master_profile)}"
    )

    try:
        resume = providers.generate(provider(), model(), system_prompt,
                                    user_content, schema)
    except providers.ProviderError as exc:
        raise ResumeError(str(exc)) from exc

    resume = apply_section_order(scrub_dashes(resume), master_profile)
    resume["fit_one_page"] = False  # a complete resume is allowed to run long
    resume.setdefault("target", {})
    resume["target"] = {"company": "Master", "role": "Complete Resume"}
    return resume


def generate(master_profile: dict, job_description: str,
             level: int = DEFAULT_LEVEL) -> dict:
    schema = load_tool_schema()["input_schema"]
    system_prompt = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")

    level = max(1, min(5, int(level)))
    name, _ = EXAGGERATION_LEVELS[level]
    user_content = (
        "MASTER PROFILE:\n"
        f"{json.dumps(master_profile, indent=2)}\n\n"
        "JOB DESCRIPTION:\n"
        f"{job_description}\n\n"
        f"SECTION ORDER (keep this order for the sections you include): "
        f"{section_order(master_profile)}\n\n"
        f"{_summary_instruction(master_profile)}\n\n"
        f"EXAGGERATION LEVEL: {level} of 5 ({name})"
    )

    try:
        resume = providers.generate(provider(), model(), system_prompt,
                                    user_content, schema)
    except providers.ProviderError as exc:
        raise ResumeError(str(exc)) from exc

    return apply_section_order(scrub_dashes(resume), master_profile)


def generate_cover_letter(master_profile: dict, job_description: str,
                          resume: dict, level: int = DEFAULT_LEVEL) -> dict:
    """Written after the resume, and given it, so the two documents agree."""
    schema = json.loads(COVER_SCHEMA_PATH.read_text(encoding="utf-8"))["input_schema"]
    system_prompt = COVER_PROMPT_PATH.read_text(encoding="utf-8")

    level = max(1, min(5, int(level)))
    name, _ = EXAGGERATION_LEVELS[level]
    user_content = (
        "MASTER PROFILE:\n"
        f"{json.dumps(master_profile, indent=2)}\n\n"
        "JOB DESCRIPTION:\n"
        f"{job_description}\n\n"
        "RESUME (already written, being sent with this letter):\n"
        f"{json.dumps({k: v for k, v in resume.items() if k != 'notes'}, indent=2)}\n\n"
        f"EXAGGERATION LEVEL: {level} of 5 ({name})"
    )

    try:
        letter = providers.generate(provider(), model(), system_prompt,
                                    user_content, schema)
    except providers.ProviderError as exc:
        raise ResumeError(str(exc)) from exc

    # One repair pass. Models slip on the banned-phrase rules often enough that
    # checking is worth a second call, but not worth looping forever.
    issues = letter_tells(letter)
    if issues:
        repair = (
            f"{user_content}\n\n"
            "PREVIOUS DRAFT (rejected):\n"
            f"{json.dumps(letter, indent=2)}\n\n"
            "That draft used phrasing this letter must never contain: "
            f"{'; '.join(issues)}. Rewrite it so none of that appears. Do not "
            "swap in a synonym and keep the same empty sentence; if a sentence "
            "carries no information once the phrase is removed, cut it. Keep "
            "every factual claim identical to the draft.")
        try:
            second = providers.generate(provider(), model(), system_prompt,
                                        repair, schema)
            if len(letter_tells(second)) < len(issues):
                letter = second
        except providers.ProviderError:
            pass  # keep the first draft rather than failing the whole run

    letter = scrub_dashes(letter)
    letter.setdefault("notes", {})["tells_remaining"] = letter_tells(letter)
    return letter


# dash -> (replacement when spaced, replacement when bare)
_DASHES = {"—": (", ", ", "), "–": (" - ", "-")}


def scrub_dashes(value):
    """Last-resort net for dashes the prompt already forbids.

    The model is told not to use them; this catches the occasional slip so a
    dash never reaches a document the user sends out.
    """
    if isinstance(value, str):
        for dash, (spaced, bare) in _DASHES.items():
            if dash in value:
                value = value.replace(f" {dash} ", spaced).replace(dash, bare)
        return value
    if isinstance(value, list):
        return [scrub_dashes(v) for v in value]
    if isinstance(value, dict):
        return {k: scrub_dashes(v) for k, v in value.items()}
    return value


# Phrases that mark a letter as machine-written. The prompt bans these; this
# list is the enforcement, since a prompt rule alone gets violated sometimes.
LETTER_TELLS = [
    "i am writing to express", "i am writing to apply", "excited to apply",
    "thrilled to", "passionate about", "leverage", "utilize", "delve",
    "robust", "seamless", "cutting-edge", "spearhead", "synergy", "tapestry",
    "testament to", "honed", "adept at", "diverse background",
    "fast-paced environment", "wealth of experience", "proven track record",
    "great fit", "perfect fit", "ideal candidate", "confident that my",
    "not only", "furthermore", "moreover", "in today's", "to whom it may concern",
]

# Paragraph openers that read as template filler.
LETTER_BAD_OPENERS = ("as a ", "as an ", "with over ", "i am writing")


def letter_tells(letter: dict) -> list:
    """Machine-writing tells in the letter body. Notes are excluded on purpose:
    the model logs there what it deliberately avoided saying."""
    issues = []
    paragraphs = letter.get("paragraphs") or []
    body = " ".join(paragraphs).lower()

    for phrase in LETTER_TELLS:
        if phrase in body:
            issues.append(f'the phrase "{phrase}"')
    for dash, label in (("\u2014", "an em dash"), ("\u2013", "an en dash")):
        if dash in " ".join(paragraphs):
            issues.append(label)
    for i, paragraph in enumerate(paragraphs, 1):
        lowered = paragraph.strip().lower()
        for opener in LETTER_BAD_OPENERS:
            if lowered.startswith(opener):
                issues.append(f'paragraph {i} opening with "{opener.strip()}"')
    return issues


def cover_letter_path(json_path: Path) -> Path:
    return json_path.with_name(json_path.stem + "_cover.json")


def save_cover_letter(letter: dict, json_path: Path) -> Path:
    path = cover_letter_path(json_path)
    path.write_text(json.dumps(letter, indent=2), encoding="utf-8")
    return path


def export_cover_docx(letter: dict, resume: dict, json_path: Path,
                      report: dict = None) -> Path:
    out = cover_letter_path(json_path).with_suffix(".docx")
    return docx_export.write_cover_letter(letter, resume, out, report)


def export_cover_pdf(letter: dict, resume: dict, json_path: Path) -> Path:
    out = cover_letter_path(json_path).with_suffix(".pdf")
    return docx_export.write_cover_letter_pdf(letter, resume, out)


def import_profile(resume_text: str) -> dict:
    """Extract master-profile notes from the text of an existing resume."""
    if not resume_text.strip():
        raise ResumeError("Paste a resume first.")

    schema = json.loads(PROFILE_SCHEMA_PATH.read_text(encoding="utf-8"))["input_schema"]
    system_prompt = IMPORT_PROMPT_PATH.read_text(encoding="utf-8")

    try:
        extracted = providers.generate(provider(), model(), system_prompt,
                                       f"RESUME:\n{resume_text}", schema)
    except providers.ProviderError as exc:
        raise ResumeError(str(exc)) from exc

    return scrub_dashes(_normalize_profile(extracted))


def _normalize_profile(extracted: dict) -> dict:
    """Fill in the keys the editor expects, without inventing content."""
    profile = blank_profile()
    header = extracted.get("header") or {}
    profile["header"] = {
        "name": header.get("name", ""),
        "location": header.get("location", ""),
        "email": header.get("email", ""),
        "phone": header.get("phone", ""),
        "links": [x for x in (header.get("links") or []) if x],
    }
    profile["field"] = extracted.get("field", "")
    profile["eligibility"] = {"notes": (extracted.get("eligibility") or {}).get("notes", "")}
    profile["skills"] = {"notes": (extracted.get("skills") or {}).get("notes", "")}

    for key in ("education", "experience", "projects", "leadership"):
        profile[key] = [e for e in (extracted.get(key) or []) if any(e.values())]
    profile["additional_sections"] = [
        {"title": section.get("title", "Section"),
         "entries": section.get("entries") or []}
        for section in (extracted.get("additional_sections") or [])
        if section.get("entries")
    ]
    profile["import_notes"] = extracted.get("import_notes") or []
    return profile


# What identifies an entry when merging an import into an existing profile.
_MERGE_KEYS = {"education": "school", "experience": "title",
               "projects": "name", "leadership": "title"}


def merge_profiles(existing: dict, incoming: dict) -> tuple:
    """Add what the import found without touching what's already there.

    Returns (merged, added_counts). An entry is a duplicate when its identifying
    field matches case-insensitively; the existing version wins, since the user
    may have edited its notes by hand.
    """
    merged = json.loads(json.dumps(existing))
    added = {}

    for key, id_field in _MERGE_KEYS.items():
        have = {str(e.get(id_field, "")).strip().lower()
                for e in merged.get(key, []) if e.get(id_field)}
        new = [e for e in incoming.get(key, [])
               if str(e.get(id_field, "")).strip().lower() not in have]
        if new:
            merged.setdefault(key, []).extend(new)
            added[key] = len(new)

    have_sections = {s.get("title", "").strip().lower()
                     for s in merged.get("additional_sections", [])}
    new_sections = [s for s in incoming.get("additional_sections", [])
                    if s.get("title", "").strip().lower() not in have_sections]
    if new_sections:
        merged.setdefault("additional_sections", []).extend(new_sections)
        added["additional_sections"] = len(new_sections)

    # Fill blank scalar fields only; never overwrite something already written.
    for key in ("field",):
        if not merged.get(key) and incoming.get(key):
            merged[key] = incoming[key]
            added[key] = 1
    for key in ("eligibility", "skills"):
        if not (merged.get(key) or {}).get("notes") and (incoming.get(key) or {}).get("notes"):
            merged[key] = incoming[key]
            added[key] = 1
    for field, value in (incoming.get("header") or {}).items():
        if not (merged.get("header") or {}).get(field) and value:
            merged.setdefault("header", {})[field] = value

    return merged, added


def _slug(text: str, fallback: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", (text or "").strip()).strip("-")
    return slug[:48] or fallback


def save_resume(tailored: dict, out_dir: Path = OUTPUT_DIR) -> Path:
    """Name the file from the target company/role, and never overwrite an existing run."""
    target = tailored.get("target") or {}
    company = _slug(target.get("company", ""), "Unknown-Company")
    role = _slug(target.get("role", ""), "Role")
    stamp = datetime.now().strftime("%Y-%m-%d")

    out_dir.mkdir(exist_ok=True)
    base = f"{company}_{role}_{stamp}"
    out_path = out_dir / f"{base}.json"
    n = 2
    while out_path.exists():
        out_path = out_dir / f"{base}_{n}.json"
        n += 1

    out_path.write_text(json.dumps(tailored, indent=2), encoding="utf-8")
    return out_path


def export_docx(tailored: dict, json_path: Path, report: dict = None) -> Path:
    """Write the .docx next to the saved JSON, under the same name."""
    return docx_export.write_docx(tailored, json_path.with_suffix(".docx"), report)


def fit_warning(report: dict) -> str:
    """Empty string when the resume fit on one page; otherwise what to do about it."""
    if not report or report.get("fits", True):
        return ""
    pages = report.get("pages")
    detail = f"{pages} pages" if pages else "over one page"
    return (f"Doesn't fit one page ({detail}) even at the smallest size — "
            "cut a bullet or an entry.")


def export_pdf(tailored: dict, json_path: Path) -> Path:
    return docx_export.write_pdf(tailored, json_path.with_suffix(".pdf"))


def list_resumes(out_dir: Path = OUTPUT_DIR) -> list[Path]:
    if not out_dir.exists():
        return []
    resumes = (p for p in out_dir.glob("*.json") if not p.stem.endswith("_cover"))
    return sorted(resumes, key=lambda p: p.stat().st_mtime, reverse=True)
