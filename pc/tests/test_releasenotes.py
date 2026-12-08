import json
import os

import pytest

from camhub import releasenotes as rn


def write(folder, name, **note):
    note.setdefault("kind", "new")
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        json.dump(note, f, indent=2)
    return os.path.join(folder, name)


def test_every_shipped_note_is_valid():
    files = rn.note_files()
    assert len(files) > 50
    for p in files:
        n = rn.read_note(p)
        assert n["kind"] in rn.KINDS
        assert n["text"], p
        assert n["version"] == "next" or n["version"].startswith("1.0."), p


def test_newest_first_and_grouped(tmp_path):
    write(tmp_path, "009-a.json", version="1.0.9", date="2026-11-01", title="Nine")
    write(tmp_path, "100-b.json", version="1.0.100", date="2026-11-03", title="Hundred", kind="fix")
    write(tmp_path, "101-c.json", version="1.0.100", date="2026-11-02", title="Also hundred")
    groups = rn.grouped(rn.load(str(tmp_path), current="1.0.120"))
    assert [g["version"] for g in groups] == ["1.0.100", "1.0.9"]   # 100 is newer than 9
    assert {n["title"] for n in groups[0]["notes"]} == {"Hundred", "Also hundred"}
    assert groups[0]["date"] == "2026-11-03"


def test_unreleased_notes_count_as_this_version(tmp_path):
    write(tmp_path, "001-a.json", version="1.0.5", date="2026-11-01", title="Old")
    write(tmp_path, "002-b.json", version="next", date="2026-12-08", title="Fresh")
    notes = rn.load(str(tmp_path), current="1.0.210")
    assert notes[0]["title"] == "Fresh" and notes[0]["version"] == "1.0.210"
    assert rn.load(str(tmp_path), current="dev")[0]["version"] == rn.COMING


def test_stamp_changes_only_next(tmp_path):
    old = write(tmp_path, "001-a.json", version="1.0.5", title="Old")
    new = write(tmp_path, "002-b.json", version="next", title="Fresh")
    assert rn.unreleased(str(tmp_path)) == [new]
    assert rn.stamp("1.0.210", folder=str(tmp_path)) == [new]
    assert json.load(open(new))["version"] == "1.0.210"
    assert json.load(open(old))["version"] == "1.0.5"
    assert rn.stamp("1.0.211", folder=str(tmp_path)) == []
    with pytest.raises(ValueError):
        rn.stamp("next; rm", folder=str(tmp_path))


def test_markdown_for_one_version(tmp_path):
    write(tmp_path, "001-a.json", version="1.0.5", title="Old", text="Gone.")
    write(tmp_path, "002-b.json", version="next", title="Fresh", text="Here.", where="Settings", kind="better")
    md = rn.markdown("1.0.6", folder=str(tmp_path))
    assert md == "- **Better: Fresh** (Settings). Here."


def test_broken_note_is_skipped(tmp_path):
    write(tmp_path, "001-a.json", version="1.0.5", title="Fine")
    with open(tmp_path / "002-b.json", "w") as f:
        f.write("{not json")
    write(tmp_path, "003-c.json", version="1.0.6", title="Odd", kind="weird")
    assert [n["title"] for n in rn.load(str(tmp_path), current="1.0.7")] == ["Fine"]
