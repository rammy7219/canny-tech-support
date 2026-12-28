import tempfile

import pytest

from canny_phone.backups import BackupError, WrongPassword, list_backups, read_backup
from tests.make_backup import make_backup


@pytest.mark.parametrize("password", [None, "pässword 1"])
def test_reads_everything(tmp_path, password):
    data = read_backup(make_backup(tmp_path, password=password), password)
    assert data.warnings == []
    assert [(m.contact, m.sender, m.text) for m in data.messages] == [
        ("Ada Byron", "Ada Byron", "Hello <b>there</b>"),
        ("Ada Byron", "Me", "Café at 3? 👍"),
        ("Ada Byron", "Ada Byron", "[Attachment: IMG_9.HEIC]"),
    ]
    assert data.messages[0].date.timestamp() == 978307200 + 700_000_000
    assert [(c.name, c.phones, c.emails) for c in data.contacts] == [
        ("Ada Byron", "07123 456789", "ada@example.com"), ("Plumb Co", "01632 960000", "")]
    assert [(c.contact, c.kind, c.duration) for c in data.calls] == [
        ("Unknown", "Outgoing", 5), ("Plumb Co", "Missed", 0), ("Ada Byron", "Incoming", 65)]
    assert sorted((n.title, n.text) for n in data.notes) == [
        ("Secret", "[Locked note: unlock it on the phone to read it]"), ("Shopping", "Shopping\nMilk 🥛")]


def test_wrong_and_missing_password(tmp_path):
    path = make_backup(tmp_path, password="right")
    for attempt in ("wrong", "", None):
        with pytest.raises(WrongPassword):
            read_backup(path, attempt)


@pytest.mark.parametrize("password", [None, "pw"])
def test_backup_untouched_and_no_temp_left(tmp_path, monkeypatch, password):
    path = make_backup(tmp_path / "b", password=password)
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    before = {p: p.read_bytes() for p in path.rglob("*") if p.is_file()}
    read_backup(path, password)
    assert {p: p.read_bytes() for p in path.rglob("*") if p.is_file()} == before
    assert list(temp.iterdir()) == []


def test_missing_and_broken_databases_only_warn(tmp_path):
    data = read_backup(make_backup(tmp_path, skip=("Library/CallHistoryDB/CallHistory.storedata",),
                                   broken=("NoteStore.sqlite",)))
    assert len(data.messages) == 3 and data.calls == [] and data.notes == []
    assert len(data.warnings) == 2
    assert any("encrypted" in w for w in data.warnings)


def test_list_backups(tmp_path):
    make_backup(tmp_path, "GOOD", password="x")
    make_backup(tmp_path, "HALF", finished=False)
    (tmp_path / "holiday photos").mkdir()
    (tmp_path / "BAD").mkdir()
    (tmp_path / "BAD" / "Info.plist").write_bytes(b"junk")
    found = {b.path.name: b for b in list_backups(tmp_path)}
    assert set(found) == {"GOOD", "HALF", "BAD"}
    assert found["GOOD"].complete and found["GOOD"].encrypted and found["GOOD"].device_name == "Ada's iPhone"
    assert not found["HALF"].complete and not found["BAD"].complete
    assert list_backups(tmp_path / "nope") == []


def test_unfinished_backup_is_refused(tmp_path):
    with pytest.raises(BackupError):
        read_backup(make_backup(tmp_path, finished=False))
