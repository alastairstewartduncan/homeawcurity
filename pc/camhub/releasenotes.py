"""Release notes: what each version added, shown in Settings > What's new.

One small JSON file per change lives in camhub/releasenotes/ (named <PR number>-<words>.json),
so pull requests never clash over one shared file. A change that hasn't been released yet has
"version": "next". The build swaps "next" for its own version number before packaging, and once
a main build is published the workflow writes that number back into the repository, so later
builds keep showing the version the change first came out in. See releasenotes/README.md.

    python -m camhub.releasenotes stamp 1.0.210 [files...]   "next" -> 1.0.210
    python -m camhub.releasenotes next                        lists files still "next"
    python -m camhub.releasenotes markdown 1.0.210            notes for the GitHub release page
"""
import glob
import json
import logging
import os
import re
import sys

from . import __version__

log = logging.getLogger(__name__)

NOTES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "releasenotes")
KINDS = ("new", "better", "fix")
NEXT = "next"
COMING = "Coming next"


def _vkey(v):
    """Sort key for a version: 1.0.205 > 1.0.99, and "next" above everything."""
    if v in (NEXT, COMING):
        return (float("inf"),)
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.]", str(v)))


def note_files(folder=NOTES_DIR):
    return sorted(glob.glob(os.path.join(folder, "*.json")))


def read_note(path):
    with open(path, encoding="utf-8") as f:
        n = json.load(f)
    if not isinstance(n, dict) or not n.get("title") or not n.get("version"):
        raise ValueError(f"{os.path.basename(path)}: needs at least a title and a version")
    if n.get("kind", "new") not in KINDS:
        raise ValueError(f"{os.path.basename(path)}: kind must be one of {', '.join(KINDS)}")
    return n


def load(folder=NOTES_DIR, current=None):
    """Every note, newest version first. Unreleased ("next") notes count as this version."""
    current = current or __version__
    notes = []
    for path in note_files(folder):
        try:
            n = read_note(path)
        except (OSError, ValueError) as e:
            log.warning("Skipping release note %s: %s", path, e)
            continue
        out = {
            "version": n["version"],
            "date": str(n.get("date", "")),
            "kind": n.get("kind", "new"),
            "title": str(n["title"]),
            "text": str(n.get("text", "")),
            "where": str(n.get("where", "")),
            "pr": n.get("pr"),
        }
        if out["version"] == NEXT:
            # Running from source or a build that wasn't stamped: it's in what's running now.
            out["version"] = current if current != "dev" else COMING
        notes.append(out)
    notes.sort(key=lambda n: (_vkey(n["version"]), n["date"], n["pr"] or 0), reverse=True)
    return notes


def grouped(notes):
    """Notes in releases: [{version, date, notes}], newest first."""
    out = []
    for n in notes:
        if not out or out[-1]["version"] != n["version"]:
            out.append({"version": n["version"], "date": n["date"], "notes": []})
        rel = out[-1]
        rel["notes"].append(n)
        if n["date"] > rel["date"]:
            rel["date"] = n["date"]
    return out


def unreleased(folder=NOTES_DIR):
    return [p for p in note_files(folder) if read_note(p)["version"] == NEXT]


def stamp(version, paths=None, folder=NOTES_DIR):
    """Writes the version into notes that still say "next". Returns the files changed."""
    if not re.fullmatch(r"\d+(\.\d+)+", version):
        raise ValueError(f"not a version number: {version}")
    changed = []
    for path in paths if paths is not None else note_files(folder):
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        n = json.loads(text)
        if n.get("version") != NEXT:
            continue
        # Change only the value, so the file keeps its own layout.
        new = re.sub(r'("version"\s*:\s*)"next"', lambda m: f'{m.group(1)}"{version}"', text, count=1)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
        changed.append(path)
    return changed


def markdown(version, folder=NOTES_DIR):
    """The notes for one version, for the GitHub release page."""
    label = {"new": "New", "better": "Better", "fix": "Fixed"}
    lines = []
    for n in load(folder, current=version):
        if n["version"] != version:
            continue
        where = f" ({n['where']})" if n["where"] else ""
        lines.append(f"- **{label[n['kind']]}: {n['title']}**{where}. {n['text']}".rstrip())
    return "\n".join(lines)


def add_routes(app, hub=None):
    @app.get("/api/releasenotes")
    def get_release_notes():
        return {"current": __version__, "releases": grouped(load())}


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "stamp" and rest:
        for p in stamp(rest[0], [os.path.abspath(p) for p in rest[1:]] or None):
            print("stamped", os.path.relpath(p))
        return 0
    if cmd == "next":
        for p in unreleased():
            print(p)
        return 0
    if cmd == "markdown" and rest:
        print(markdown(rest[0]))
        return 0
    if cmd == "check":
        for p in note_files():
            read_note(p)
        print(f"{len(note_files())} release notes OK")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
