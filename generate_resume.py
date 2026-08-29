"""
Console version of the resume generator. For the GUI, run: python app.py

Usage:
    python generate_resume.py

Uses the provider and key configured in the app (Settings tab), prompts for
the job description on stdin, and writes the resume to the output/ folder.
"""

import paths
from resume_core import ResumeError, generate, load_profile, save_resume


def prompt_job_description() -> str:
    print("Paste the job description below.")
    print("When finished, type END on a line by itself and press Enter.\n")

    lines = []
    while True:
        try:
            line = input()
        except EOFError:  # Ctrl+Z (Windows) / Ctrl+D also works
            break
        if line.strip() == "END":
            break
        lines.append(line)

    text = "\n".join(lines).strip()
    if not text:
        raise SystemExit("No job description entered.")
    return text


def main():
    paths.ensure()
    paths.migrate_legacy()
    master_profile = load_profile()
    job_description = prompt_job_description()

    print("\nGenerating tailored resume...")
    try:
        tailored = generate(master_profile, job_description)
    except ResumeError as exc:
        raise SystemExit(str(exc))

    out_path = save_resume(tailored)
    print(f"Wrote tailored resume JSON -> {out_path}")

    notes = tailored.get("notes", {})
    if notes.get("summary"):
        print(f"\nWhy this resume:\n{notes['summary']}")
    if notes.get("gaps"):
        print(f"\nUnmet requirements flagged: {len(notes['gaps'])}"
              " (see notes.gaps in the output file)")


if __name__ == "__main__":
    main()
