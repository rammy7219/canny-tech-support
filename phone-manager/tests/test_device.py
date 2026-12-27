import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import pytest
from pymobiledevice3 import exceptions as pmd

from canny_phone import device
from canny_phone.backups import BackupError, WrongPassword, backup_info
from tests.make_backup import make_backup

WHEN = datetime(2024, 5, 6, 7, 8, 9)


class FakeAfc:
    """A phone file system held in a dict."""

    def __init__(self, files, broken=()):
        self.files, self.broken = dict(files), broken

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def listdir(self, folder):
        inside = {p[len(folder):].strip("/").split("/")[0] for p in self.files if p.startswith(folder.rstrip("/") + "/")}
        if not inside:
            raise pmd.AfcFileNotFoundError("missing", 8, folder)
        return sorted(inside)

    async def stat(self, path):
        if path in self.files:
            return {"st_size": len(self.files[path]), "st_mtime": WHEN, "st_ifmt": "S_IFREG"}
        return {"st_size": 0, "st_mtime": WHEN, "st_ifmt": "S_IFDIR"}

    async def pull(self, src, dst, progress_bar=True):
        failure = self.broken.get(src) if self.broken else None
        Path(dst).write_bytes(self.files[src][:2] if failure else self.files[src])
        if isinstance(failure, BaseException):
            raise failure
        os.utime(dst, (WHEN.timestamp(), WHEN.timestamp()))

    async def push(self, src, dst, progress_bar=True):
        self.files[dst] = Path(src).read_bytes()

    async def get_file_contents(self, path):
        return self.files[path]


class FakeLockdown:
    udid = "UDID"


@pytest.fixture
def phone(monkeypatch):
    @asynccontextmanager
    async def connect(udid):
        yield FakeLockdown()
    monkeypatch.setattr(device, "connect", connect)

    def install(files, broken=()):
        afc = FakeAfc(files, broken)
        monkeypatch.setattr(device, "AfcService", lambda lockdown: afc)

        @asynccontextmanager
        async def documents(udid, bundle):
            yield afc
        monkeypatch.setattr(device, "_documents", documents)
        return afc
    return install


def quiet(percent, text):
    assert 0 <= percent <= 100


def run(coro):
    return asyncio.run(coro)


PHOTOS = {"/DCIM/100APPLE/IMG_1.HEIC": b"first", "/DCIM/101APPLE/IMG_1.HEIC": b"second!",
          "/DCIM/100APPLE/IMG_2.MOV": b"video", "/DCIM/100APPLE/IMG_1.AAE": b"edits"}


def test_photos_never_overwrite_and_skip_on_second_run(phone, tmp_path):
    phone(PHOTOS)
    photos = run(device.list_photos("u", quiet))
    assert len(photos) == 3
    (tmp_path / "IMG_2.MOV").write_bytes(b"mine")
    result = run(device.copy_photos("u", photos, tmp_path, quiet))
    assert (result.copied, result.already_there, result.failed) == (3, 0, [])
    assert (tmp_path / "IMG_2.MOV").read_bytes() == b"mine"
    assert {p.read_bytes() for p in tmp_path.iterdir()} == {b"mine", b"first", b"second!", b"video"}
    again = run(device.copy_photos("u", photos, tmp_path, quiet))
    assert (again.copied, again.already_there) == (0, 3)


@pytest.mark.parametrize("failure", ["short", pmd.AfcException("no", 1)])
def test_one_bad_photo_is_reported_and_leaves_nothing(phone, tmp_path, failure):
    phone(PHOTOS, {"/DCIM/100APPLE/IMG_2.MOV": failure})
    result = run(device.copy_photos("u", run(device.list_photos("u", quiet)), tmp_path, quiet))
    assert result.copied == 2 and len(result.failed) == 1 and "IMG_2.MOV" in result.failed[0]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["IMG_1 (1).HEIC", "IMG_1.HEIC"]


@pytest.mark.parametrize("failure", [pmd.ConnectionTerminatedError(), asyncio.CancelledError()])
def test_unplugging_or_cancelling_stops_cleanly(phone, tmp_path, failure):
    phone(PHOTOS, {p: failure for p in PHOTOS})
    photos = run(device.list_photos("u", quiet))
    with pytest.raises(type(failure)):
        run(device.copy_photos("u", photos, tmp_path, quiet))
    assert list(tmp_path.iterdir()) == []


def test_preview_prefers_thumbnail(phone):
    phone({**PHOTOS, "/PhotoData/Thumbnails/V2/DCIM/100APPLE/IMG_2.MOV/5005.JPG": b"thumb"})
    by_path = {p.path: p for p in run(device.list_photos("u", quiet))}
    assert run(device.photo_preview("u", by_path["/DCIM/100APPLE/IMG_2.MOV"])) == b"thumb"
    assert run(device.photo_preview("u", by_path["/DCIM/100APPLE/IMG_1.HEIC"])) == b"first"


def test_documents_in_and_out(phone, tmp_path):
    afc = phone({"/Documents/a.txt": b"a", "/Documents/sub/b.txt": b"bb"})
    items = run(device.list_documents("u", "app"))
    assert [(i.name, i.is_folder) for i in items] == [("sub", True), ("a.txt", False)]
    result = run(device.download_documents("u", "app", items, tmp_path, quiet))
    assert result.copied == 2 and (tmp_path / "sub" / "b.txt").read_bytes() == b"bb"
    (tmp_path / "a.txt").write_bytes(b"new")
    run(device.upload_documents("u", "app", [tmp_path / "a.txt"], "/Documents", quiet))
    assert afc.files["/Documents/a.txt"] == b"a" and afc.files["/Documents/a (1).txt"] == b"new"


def test_safe_name():
    assert device.safe_name("../../etc") == ".._.._etc"
    assert device.safe_name("a:b?.txt. ") == "a_b_.txt"
    assert device.safe_name("CON.txt") == "_CON.txt"
    assert device.safe_name("..") == "_"


class FakeBackupService:
    encrypted = False
    calls = []

    def __init__(self, lockdown):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def get_will_encrypt(self):
        return FakeBackupService.encrypted

    async def change_password(self, folder, old="", new=""):
        self.calls.append(("password", new))

    async def backup(self, full, backup_directory, progress_callback):
        self.calls.append(("backup", full))
        progress_callback(50.0)
        make_backup(Path(backup_directory), "UDID", finished=self.finishes)

    async def restore(self, **options):
        self.calls.append(("restore", options))


@pytest.fixture
def backups(phone, monkeypatch):
    phone({})
    monkeypatch.setattr(FakeBackupService, "calls", [])
    monkeypatch.setattr(FakeBackupService, "encrypted", False)
    monkeypatch.setattr(FakeBackupService, "finishes", True, raising=False)
    monkeypatch.setattr(device, "Mobilebackup2Service", FakeBackupService)
    return FakeBackupService


def test_backup_turns_on_encryption_only_when_needed(backups, tmp_path):
    assert run(device.make_backup("u", tmp_path / "1", "pw", quiet)) == tmp_path / "1" / "UDID"
    assert backups.calls == [("password", "pw"), ("backup", False)]
    backups.calls.clear()
    backups.encrypted = True
    run(device.make_backup("u", tmp_path / "2", "pw", quiet))
    assert backups.calls == [("backup", False)]


def test_unfinished_backup_is_an_error(backups, tmp_path):
    backups.finishes = False
    with pytest.raises(BackupError):
        run(device.make_backup("u", tmp_path, "", quiet))


def test_restore_checks_before_touching_phone(backups, tmp_path):
    locked = make_backup(tmp_path, "LOCKED", password="right")
    half = make_backup(tmp_path, "HALF", finished=False)
    for password in ("", "wrong"):
        with pytest.raises(WrongPassword):
            run(device.restore_backup("u", locked, password, quiet))
    with pytest.raises(BackupError):
        run(device.restore_backup("u", half, "", quiet))
    assert backups.calls == []
    run(device.restore_backup("u", locked, "right", quiet))
    (_, options), = backups.calls
    assert options["source"] == "LOCKED" and options["backup_directory"] == tmp_path and options["password"] == "right"


def test_battery_health():
    assert device.battery_health({"DesignCapacity": 3000, "NominalChargeCapacity": 2610, "MaxCapacity": 100}) == 87
    assert device.battery_health({"BatteryData": {"DesignCapacity": 3000, "AppleRawMaxCapacity": 3100}}) == 100
    assert device.battery_health({}) is None


def test_errors_are_readable():
    assert "Unlock" in device.friendly_error(pmd.PasswordRequiredError())
    assert "cable" in device.friendly_error(pmd.ConnectionTerminatedError())
    assert device.friendly_error(ValueError()) == "ValueError"


def test_interrupted_update_marks_older_backup_unfinished(backups, tmp_path, monkeypatch):
    path = make_backup(tmp_path, "UDID")  # its own files still say "finished"

    async def cut_off(self, full, backup_directory, progress_callback):
        if begun:
            progress_callback(10.0)
        raise pmd.ConnectionTerminatedError()

    async def works(self, full, backup_directory, progress_callback):
        progress_callback(100.0)

    monkeypatch.setattr(FakeBackupService, "backup", cut_off)
    for begun in (False, True):  # refused before anything was sent, then cut off part way
        with pytest.raises(pmd.ConnectionTerminatedError):
            run(device.make_backup("u", tmp_path, "", quiet))
        assert backup_info(path).complete is not begun
    monkeypatch.setattr(FakeBackupService, "backup", works)
    run(device.make_backup("u", tmp_path, "", quiet))
    assert backup_info(path).complete
