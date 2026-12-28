import asyncio
import os
import sqlite3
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
        self.folders, self.free = {"/Documents"}, 10**9

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def listdir(self, folder):
        inside = {p[len(folder):].strip("/").split("/")[0] for p in self.files if p.startswith(folder.rstrip("/") + "/")}
        if not inside and folder not in self.folders:
            raise pmd.AfcFileNotFoundError("missing", 8, folder)
        return sorted(inside)

    async def stat(self, path):
        if path in self.files:
            return {"st_size": len(self.files[path]), "st_mtime": WHEN, "st_ifmt": "S_IFREG"}
        return {"st_size": 0, "st_mtime": WHEN, "st_ifmt": "S_IFDIR"}

    async def pull(self, src, dst, progress_bar=True):
        if src not in self.files:
            raise pmd.AfcFileNotFoundError("missing", 8, src)
        failure = self.broken.get(src) if self.broken else None
        Path(dst).write_bytes(self.files[src][:2] if failure else self.files[src])
        if isinstance(failure, BaseException):
            raise failure
        os.utime(dst, (WHEN.timestamp(), WHEN.timestamp()))

    async def push(self, src, dst, progress_bar=True):
        failure = self.broken.get(Path(src).name) if self.broken else None
        self.files[dst] = Path(src).read_bytes()[:1 if failure else None]
        if failure:
            raise failure

    async def rename(self, src, dst):
        assert dst not in self.files
        self.files[dst] = self.files.pop(src)

    async def rm_single(self, path, force=False):
        self.files.pop(path, None)

    async def makedirs(self, folder):
        self.folders.add(folder)

    async def get_device_info(self):
        return {"FSFreeBytes": str(self.free)}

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


def music_library(tmp_path):
    path = tmp_path / "library"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE item(item_pid INTEGER, item_artist_pid INTEGER, album_pid INTEGER, base_location_id INTEGER,
                track_number INTEGER, disc_number INTEGER);
            CREATE TABLE item_extra(item_pid INTEGER, title TEXT, location TEXT, total_time_ms REAL);
            CREATE TABLE item_artist(item_artist_pid INTEGER, item_artist TEXT);
            CREATE TABLE album(album_pid INTEGER, album TEXT);
            CREATE TABLE base_location(base_location_id INTEGER, path TEXT);
            INSERT INTO base_location VALUES(0, ''), (1, 'iTunes_Control/Music/F00');
            INSERT INTO item_artist VALUES(5, 'AC/DC'); INSERT INTO album VALUES(6, 'Live: 1991');
            INSERT INTO item VALUES(1, 5, 6, 1, 3, 1), (2, 5, 6, 0, 4, 1);
            INSERT INTO item_extra VALUES(1, 'Who?', 'ABCD.mp3', 61000), (2, 'Cloud only', '', 1000);
        """)
    db.close()
    data = path.read_bytes()
    path.unlink()
    return data


SONGS = {"/iTunes_Control/Music/F00/ABCD.mp3": b"song", "/iTunes_Control/Music/F01/EFGH.m4a": b"unlisted",
         "/iTunes_Control/Music/F01/LOCK.m4p": b"drm", "/iTunes_Control/Music/F01/FILM.m4v": b"film",
         "/Purchases/123.m4a": b"bought"}


def test_music_is_named_from_the_library(phone, tmp_path):
    phone({**SONGS, device.MUSIC_LIBRARY: music_library(tmp_path)})
    music = run(device.list_music("u", quiet))
    assert (len(music.tracks), music.protected, music.named) == (3, 1, True)
    song = next(t for t in music.tracks if t.title == "Who?")
    assert (song.artist, song.album, song.seconds) == ("AC/DC", "Live: 1991", 61)
    result = run(device.copy_music("u", music.tracks, tmp_path / "out", quiet))
    assert (result.copied, result.failed) == (3, [])
    assert (tmp_path / "out/AC_DC/Live_ 1991/03 Who_.mp3").read_bytes() == b"song"
    assert (tmp_path / "out/Unknown artist/Unknown album/EFGH.m4a").read_bytes() == b"unlisted"
    assert run(device.copy_music("u", music.tracks, tmp_path / "out", quiet)).already_there == 3


@pytest.mark.parametrize("library", [{}, {device.MUSIC_LIBRARY: b"not a database" * 20}])
def test_music_still_lists_without_a_library(phone, library):
    phone({**SONGS, **library})
    music = run(device.list_music("u", quiet))
    assert not music.named and {t.title for t in music.tracks} == {"ABCD", "EFGH", "123"}


def test_no_music(phone):
    phone(PHOTOS)
    assert run(device.list_music("u", quiet)).tracks == []


@pytest.fixture
def album(tmp_path):
    folder = tmp_path / "Mix"
    (folder / "CD 1").mkdir(parents=True)
    for name, data in (("one.mp3", b"one"), ("CD 1/Café.flac", b"two"), ("cover.jpg", b"x"), ("._one.mp3", b"x"),
                       ("locked.m4p", b"x")):
        (folder / name).write_bytes(data)
    return folder


def test_add_music_keeps_folders_and_never_overwrites(phone, album, tmp_path):
    afc = phone({"/Documents/Mix/one.mp3": b"different"})
    result = run(device.add_music("u", "vlc", [album, tmp_path / "Mix/one.mp3"], quiet))
    assert (result.copied, result.failed) == (3, [])
    assert afc.files == {"/Documents/Mix/one.mp3": b"different", "/Documents/Mix/one (1).mp3": b"one",
                         "/Documents/Mix/CD 1/Café.flac": b"two", "/Documents/one.mp3": b"one"}
    again = run(device.add_music("u", "vlc", [album], quiet))
    assert (again.copied, again.already_there) == (0, 2)


def test_add_music_leaves_no_partial_files(phone, album):
    afc = phone({}, {"one.mp3": pmd.AfcException("no", 1)})
    result = run(device.add_music("u", "vlc", [album], quiet))
    assert result.copied == 1 and "one.mp3" in result.failed[0]
    assert list(afc.files) == ["/Documents/Mix/CD 1/Café.flac"]


def test_add_music_checks_space_first(phone, album):
    afc = phone({})
    afc.free = 1
    with pytest.raises(pmd.NotEnoughDiskSpaceError):
        run(device.add_music("u", "vlc", [album], quiet))
    assert afc.files == {}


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
