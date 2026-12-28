import time
from datetime import datetime

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QInputDialog

from canny_phone import device
from canny_phone.ui.widgets import STYLE
from canny_phone.ui.window import MainWindow
from tests.make_backup import make_backup

PHONE = device.Device("UDID", "Ada’s iPhone", "iPhone 13")
OVERVIEW = device.Overview("Ada’s iPhone", "iPhone 13", "19.2", "F2LTEST", "+44 7123 456789", 128 * 10**9, 41 * 10**9,
                           82, 87, 412, False)
PHOTOS = [device.RemoteFile(f"/DCIM/100APPLE/IMG_{n:04}.{ext}", n * 1_700_000, datetime(2026, 11, n, 10, 5))
          for n, ext in ((9, "HEIC"), (8, "MOV"), (7, "JPG"))]
MUSIC = device.Music([
    device.Track(device.RemoteFile(f"/iTunes_Control/Music/F00/{n}.m4a", 8_100_000 + n, datetime(2020, 1, 1)),
                 title, "The Examples", "First Light", n, 1, 200 + n)
    for n, title in ((1, "Opening"), (2, "Harbour Road"), (3, "Last Bus"))], 2, True)
APPS = [device.App("org.vlc", "VLC", "3.6", 210_000_000, True), device.App("com.bank", "Bank", "9.1", 95_000_000, False)]


def wait(qapp, condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        qapp.processEvents()
        time.sleep(0.005)


def answer(value):
    async def reply(*_args):
        if isinstance(value, Exception):
            raise value
        return value
    return reply


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(device, "overview", answer(OVERVIEW))
    monkeypatch.setattr(device, "list_photos", answer(PHOTOS))
    monkeypatch.setattr(device, "photo_preview", answer(None))
    monkeypatch.setattr(device, "list_music", answer(MUSIC))
    monkeypatch.setattr(device, "list_apps", answer(APPS))
    monkeypatch.setattr(device, "list_documents", answer(
        [device.RemoteFile("/Documents/Holiday", 0, datetime(2026, 1, 2), True),
         device.RemoteFile("/Documents/film.mp4", 700_000_000, datetime(2026, 1, 3))]))
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(STYLE)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("backup_folder", str(tmp_path / "backups"))
    (tmp_path / "backups").mkdir()
    made = MainWindow(settings)
    made.said = []
    monkeypatch.setattr(made, "problem", lambda *a: made.said.append(a))
    monkeypatch.setattr(made, "tell", lambda *a: made.said.append(a))
    made.show()
    yield made
    made.close()


def test_connecting_and_unplugging(qapp, window):
    assert not window.backups.back_up.isEnabled()
    window._devices([PHONE])
    wait(qapp, lambda: window.overview.details.isVisible())
    assert "87%" in window.overview.values["battery"].text()
    assert window.backups.back_up.isEnabled()
    window.tabs.setCurrentWidget(window.photos)
    wait(qapp, lambda: window.photos.table.model_.rows and window.job is None)
    window.tabs.setCurrentWidget(window.music)
    wait(qapp, lambda: window.music.table.model_.rows and window.job is None)
    assert "2 more are copy-protected" in window.music.hint.text() and window.music.all.isEnabled()
    window.music.search.setText("nothing like this")
    assert not window.music.all.isEnabled()
    window.music.search.clear()
    window.tabs.setCurrentWidget(window.apps)
    wait(qapp, lambda: window.apps.apps.model_.rows and window.job is None)
    assert not window.apps.add.isEnabled()
    row = [a.name for a in window.apps.apps.shown()].index("VLC")
    window.apps.apps.selectRow(row)
    wait(qapp, lambda: len(window.apps.files.model_.rows) == 2)
    assert window.apps.add.isEnabled()
    window._devices([])
    assert not window.photos.table.model_.rows and not window.apps.apps.model_.rows
    assert window.overview.heading.text() == "No device connected"
    assert window.said == []


def test_open_encrypted_backup_retry_search_and_filter(qapp, window, monkeypatch):
    make_backup(window.backups.folder, password="right")
    window.backups.reload()
    window.backups.table.selectRow(0)
    tries = iter([("wrong", True), ("right", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: next(tries))
    window.backups.open()
    wait(qapp, lambda: window.tabs.currentWidget() is window.data)
    assert window.data.messages.proxy.rowCount() == 3
    window.data.search.setText("CAFÉ")
    assert [m.sender for m in window.data.messages.shown()] == ["Me"]
    window.data.search.clear()
    window.data.chats.setCurrentRow(1)
    assert window.data.messages.proxy.rowCount() == 3
    assert window.data.pdf.isEnabled()


def test_restore_needs_the_name(qapp, window, monkeypatch):
    make_backup(window.backups.folder)
    make_backup(window.backups.folder, "HALF", finished=False)
    called = []

    async def restore(*args):
        called.append(args)
    monkeypatch.setattr(device, "restore_backup", restore)
    window._devices([PHONE])
    window.backups.reload()
    for row, backup in enumerate(window.backups.table.shown()):
        window.backups.table.selectRow(row)
        assert window.backups.restore.isEnabled() == backup.complete
        if backup.complete:
            good = row
    window.backups.table.selectRow(good)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("yes", True))
    window.backups.start_restore()
    assert window.job is None and not called
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("Ada's iPhone", True))  # straight apostrophe
    window.backups.start_restore()
    wait(qapp, lambda: window.job is None)
    assert len(called) == 1 and called[0][0] == "UDID"


def test_failure_is_shown_and_buttons_return(qapp, window, monkeypatch):
    window._devices([PHONE])
    monkeypatch.setattr(device, "list_photos", answer(ConnectionResetError()))
    window.photos.load()
    assert not window.backups.back_up.isEnabled()
    wait(qapp, lambda: window.job is None)
    assert "cable" in window.said[0][1] and window.backups.back_up.isEnabled()


def test_add_music_chooses_a_player(qapp, window, monkeypatch, tmp_path):
    window._devices([PHONE])
    sent, offered = [], []

    async def add(udid, bundle, paths, progress):
        sent.append((udid, bundle, paths))
        return device.CopyResult(copied=2)

    def pick(*args):
        offered.append(args[3])
        return "VLC", True
    monkeypatch.setattr(device, "add_music", add)
    monkeypatch.setattr(QInputDialog, "getItem", pick)
    window.music.add_music([tmp_path])
    wait(qapp, lambda: window.said)
    assert offered == [["VLC"]] and sent == [("UDID", "org.vlc", [tmp_path])]
    assert "2 copied. Open VLC" in window.said[0][1]

    monkeypatch.setattr(device, "list_apps", answer(APPS[1:]))  # nothing that takes files
    window.music.add_music([tmp_path])
    wait(qapp, lambda: len(window.said) == 2)
    assert "Install" in window.said[1][0] and len(sent) == 1
