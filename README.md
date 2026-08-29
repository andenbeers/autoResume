# autoResume

Tailors your resume to a job posting, explains every choice it made, and
exports a one-page .docx or PDF.

## Run from source

```
pip install -r requirements.txt
python app.py
```

Then open **Settings**, paste a free API key from
[aistudio.google.com/apikey](https://aistudio.google.com/apikey), and press
**Test connection**.

## Build a standalone .exe

```
python build.py
```

Writes `dist/autoResume.exe`. Copy it anywhere and run it; no Python needed on
the target machine. The build bundles the prompts and schemas, and nothing
else is written next to the executable, so it works from Program Files.

## Where your data lives

Everything you create is stored per-user, outside the app folder, so
reinstalling or replacing the .exe never touches it:

| | |
|---|---|
| Windows | `%APPDATA%\autoResume` |
| macOS | `~/Library/Application Support/autoResume` |
| Linux | `~/.local/share/autoResume` |

```
master_profile.json     your notes, the source everything is written from
settings.json           provider, model, exaggeration level, export folder
google_key.pem          API keys, plain text
output/                 generated resumes and cover letters
cache/                  rendered page previews, safe to delete
```

Set `AUTORESUME_DATA_DIR` to override that location, which is also how you
run a throwaway profile for testing.

Files left beside an older copy of the source are moved into the data
directory automatically on first run. Nothing is overwritten: a legacy file is
only moved into an empty slot.

## The four tabs

**Master Profile** — everything you have done, in plain messy notes. Not a
resume: the notes are raw material the model rewrites per job. **Import from
resume** turns a resume you already have into these notes, and lets you merge
it into what is there or replace it. Nothing is written until you press Save
Profile. Sections are optional and you can add your own (Certifications,
Clinical Experience, Publications) so it fits any field.

**Generate** — paste a posting, set the exaggeration meter, run. The meter
runs 1 (only what your notes say) to 5 (invents what the posting needs).
Identity facts never change at any level: employers, titles, dates, education,
credentials, citizenship, and clearance. Anything stretched is listed back to
you. Optionally writes a matching cover letter.

**Resumes** — every resume generated, with the real document rendered inline,
the model's reasoning, and export to .docx or PDF anywhere you choose.

**Settings** — provider, model, and API key. Gemini flash models are covered
by a free tier; pro models are not.

## Requires

Python 3.10+. Word or LibreOffice for PDF export and page-count fitting;
without either, .docx still works. Ghostscript, Poppler, or ImageMagick for
the inline page previews; without them the app falls back to a structured
view.
