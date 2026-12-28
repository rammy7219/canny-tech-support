"""The five sections of the window."""

import asyncio
import io
import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
                               QLineEdit, QListWidget, QMenu, QPlainTextEdit, QPushButton, QProgressBar, QSplitter, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import device
from ..backups import BackupData, WrongPassword, list_backups, read_backup
from ..export import write_csv, write_pdf
from .widgets import Table, button, date_text, duration_text, label, size_text


VLC = "org.videolan.vlc-ios"


def stamp(row):
    return row.date.timestamp() if row.date else 0


class Page(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(16, 16, 16, 16)
        self.box.setSpacing(10)

    @property
    def device(self):
        return self.window_.device

    @property
    def idle(self):
        return self.window_.job is None

    @property
    def ready(self):
        return self.idle and self.device is not None

    def row(self, *widgets):
        line = QHBoxLayout()
        for widget in widgets:
            line.addStretch(1) if widget is None else line.addWidget(widget)
        self.box.addLayout(line)

    def refresh(self):
        """Enables and disables buttons."""

    def device_changed(self):
        self.refresh()

    def shown(self):
        """The tab was opened."""


class OverviewPage(Page):
    FIELDS = (("model", "Model"), ("ios_version", "Software version"), ("phone_number", "Phone number"),
              ("serial", "Serial number"), ("storage", "Storage"), ("battery", "Battery"),
              ("encryption", "Backup encryption"))

    def __init__(self, window):
        super().__init__(window)
        self.heading = label("", "heading")
        self.status = label("", "hint")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.values = {key: label() for key, _ in self.FIELDS}
        self.details = QWidget()
        form = QFormLayout(self.details)
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(12)
        for key, title in self.FIELDS:
            self.values[key].setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label(title, "hint"), self.values[key])
            if key == "storage":
                form.addRow("", self.bar)
        self.again = button("Try again", self.device_changed)
        self.box.addWidget(self.heading)
        self.box.addWidget(self.status)
        self.box.addWidget(self.details)
        self.row(self.again, None)
        self.box.addStretch(1)
        self.device_changed()

    def device_changed(self):
        self.details.hide()
        self.again.hide()
        asked = getattr(self.window_, "device", None)
        if asked is None:
            self.heading.setText("No device connected")
            self.status.setText("Plug in an iPhone or iPad with its cable, unlock it and tap Trust.\n"
                                "You can still open earlier backups under Backups.")
            return
        self.heading.setText(asked.name)
        self.status.setText("Reading details… If the phone asks, tap Trust and enter its passcode.")
        self.window_.jobs.start(device.overview(asked.udid), lambda o: self.fill(o) if self.device == asked else None,
                                lambda _, text: self.failed(text) if self.device == asked else None)

    def failed(self, text):
        self.status.setText(text)
        self.again.show()

    def fill(self, o: device.Overview):
        self.heading.setText(o.name or o.model)
        self.status.setText("")
        used = o.total_bytes - o.free_bytes if o.total_bytes and o.free_bytes is not None else None
        self.bar.setVisible(used is not None)
        if used is not None:
            self.bar.setRange(0, 100)
            self.bar.setValue(round(100 * used / o.total_bytes))
        battery = [f"{o.battery_level}% charged" if o.battery_level is not None else "",
                   f"about {o.battery_health}% of original capacity" if o.battery_health is not None else "",
                   f"{o.battery_cycles} charge cycles" if o.battery_cycles is not None else ""]
        texts = {
            "model": o.model, "ios_version": o.ios_version, "phone_number": o.phone_number, "serial": o.serial,
            "storage": f"{size_text(o.free_bytes)} free of {size_text(o.total_bytes)}" if used is not None else "",
            "battery": ", ".join(b for b in battery if b),
            "encryption": "On" if o.encrypts_backups else "Off",
        }
        for key, text in texts.items():
            self.values[key].setText(text or "Not reported")
        self.details.show()


class BackupsPage(Page):
    def __init__(self, window):
        super().__init__(window)
        self.folder = Path(window.settings.value("backup_folder") or Path.home() / "Canny Phone Backups")
        self.folder_label = label()
        self.table = Table([
            ("Device", lambda b: b.device_name, None),
            ("Made", lambda b: date_text(b.date), stamp),
            ("Model", lambda b: device.model_name(b.model), None),
            ("iOS", lambda b: b.ios_version, None),
            ("Encrypted", lambda b: "Yes" if b.encrypted else "No", None),
            ("Status", lambda b: "Complete" if b.complete else "Unfinished", None),
        ], 0, (0, 150, 150, 70, 90, 100))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.refresh())
        self.table.doubleClicked.connect(lambda _: self.open())
        self.encrypt = QCheckBox("Encrypt with a password (needed to include call history, Wi-Fi and saved passwords)")
        self.encrypt.setChecked(True)
        self.back_up = button("Back up this device", self.start_backup, "primary")
        self.open_ = button("Open", self.open, "primary")
        self.restore = button("Restore to device…", self.start_restore, "danger")
        self.box.addWidget(label("Backups", "heading"))
        self.row(self.folder_label, button("Change folder…", self.change_folder))
        self.box.itemAt(1).layout().setStretch(0, 1)
        self.box.addWidget(self.table, 1)
        self.row(self.open_, self.restore, None)
        self.box.addWidget(self.encrypt)
        self.row(self.back_up, None)
        self.reload()

    def refresh(self):
        chosen = self.table.selected()
        usable = bool(chosen) and chosen[0].complete
        self.back_up.setEnabled(self.ready)
        self.open_.setEnabled(self.idle and usable)
        self.restore.setEnabled(self.ready and usable)

    def shown(self):
        if self.idle:
            self.reload()

    def reload(self):
        selected = [b.path for b in self.table.selected()]
        text = f"Kept in {self.folder}"
        try:
            found = list_backups(self.folder)
        except OSError:
            found = []
            text += "\nThe computer refused access to this folder. On a Mac, allow it under System Settings > " \
                    "Privacy & Security > Full Disk Access."
        self.folder_label.setText(text)
        self.table.set_rows(found)
        for row, backup in enumerate(self.table.shown()):
            if backup.path in selected:
                self.table.selectRow(row)
        if hasattr(self, "restore"):
            self.refresh()

    def change_folder(self):
        chosen = QFileDialog.getExistingDirectory(self, "Choose where backups are kept", str(self.folder))
        if chosen:
            self.folder = Path(chosen)
            self.window_.settings.setValue("backup_folder", chosen)
            self.reload()

    def ask_password(self, title, text):
        password, ok = QInputDialog.getText(self, title, text, QLineEdit.EchoMode.Password)
        return password if ok else None

    def choose_new_password(self):
        while True:
            first = self.ask_password("Backup password", "Choose a password for this phone's backups.\n"
                                      "It stays set on the phone. Without it, encrypted backups can't be opened.")
            if not first:
                return None
            again = self.ask_password("Backup password", "Type it again to check it.")
            if again is None:
                return None
            if first == again:
                return first
            self.window_.problem("The passwords don't match", "Try typing them again.")

    def start_backup(self):
        phone, folder = self.device, self.folder
        self.window_.run("Checking the phone…", device.overview(phone.udid),
                         lambda o: self.continue_backup(phone, folder, o), title="The backup couldn't start")

    def continue_backup(self, phone, folder, overview):
        password = ""
        if self.encrypt.isChecked() and not overview.encrypts_backups:
            password = self.choose_new_password()
            if not password:
                return
        elif not self.encrypt.isChecked() and overview.encrypts_backups:
            if not self.window_.confirm("This backup will still be encrypted",
                                        "Encryption is already on for this phone, so its existing backup password "
                                        "will be needed to open the backup.", "Back up anyway"):
                return
        if overview.total_bytes and overview.free_bytes is not None:
            used = overview.total_bytes - overview.free_bytes
            space = shutil.disk_usage(next(p for p in (folder, *folder.parents) if p.exists())).free
            if space < used and not self.window_.confirm(
                    "This might not fit", f"The phone holds {size_text(used)} and this drive has {size_text(space)} "
                    "free. Backups are usually smaller, but it may run out.", "Try anyway"):
                return

        def done(_path):
            self.reload()
            self.window_.tell("Backup finished", f"{phone.name} is backed up in {folder}.")
        self.window_.run("Starting the backup…",
                         device.make_backup(phone.udid, folder, password, self.window_.progress), done,
                         title="The backup didn't finish")

    def open(self, password=None, retry=False):
        chosen = self.table.selected()
        if not chosen or not chosen[0].complete or not self.idle:
            return
        backup = chosen[0]
        if backup.encrypted:
            password = self.ask_password("Backup password", ("That password didn't work. Try again.\n" if retry else "")
                                         + f"Password for the backup of {backup.device_name}:")
            if password is None:
                return

        def failed(error):
            if isinstance(error, WrongPassword):
                self.open(retry=True)
                return True

        def done(data):
            self.window_.data.show_backup(backup, data)
            self.window_.tabs.setCurrentWidget(self.window_.data)
        self.window_.run("Opening the backup… Encrypted ones can take a minute.",
                         asyncio.to_thread(read_backup, backup.path, password), done, failed,
                         "The backup couldn't be opened")

    def start_restore(self):
        backup, phone = self.table.selected()[0], self.device
        typed, ok = QInputDialog.getText(
            self, "Restore this backup?",
            f"This puts the {date_text(backup.date)} backup of {backup.device_name} onto {phone.name}.\n"
            f"What's on {phone.name} now, including messages, settings and photos, may be replaced. "
            "It can't be undone, so back that phone up first.\n\nTurn off Find My on the phone before you start.\n\n"
            f"To go ahead, type the phone's name: {phone.name}")
        if not ok:
            return
        # Phones use a curly apostrophe in "Ada’s iPhone" that keyboards don't type
        if typed.strip().replace("’", "'") != phone.name.strip().replace("’", "'"):
            self.window_.problem("Nothing was restored", "The name you typed doesn't match the phone's name.")
            return
        password = ""
        if backup.encrypted:
            password = self.ask_password("Backup password", f"Password for the backup of {backup.device_name}:")
            if password is None:
                return
        self.window_.run("Starting the restore…",
                         device.restore_backup(phone.udid, backup.path, password, self.window_.progress),
                         lambda _: self.window_.tell("Restore finished", "The phone is restarting. Apps download again "
                                                     "from the App Store once it's online."),
                         title="The restore didn't finish")


class DataPage(Page):
    def __init__(self, window):
        super().__init__(window)
        self.heading = label("Messages & data", "heading")
        self.hint = label("Open a backup under Backups to read its messages, contacts, calls and notes.", "hint")
        self.warning = label("", "warning")
        self.search = QLineEdit(placeholderText="Search")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.filter())
        self.name = ""

        self.messages = Table([
            ("Conversation", lambda m: m.contact, None), ("From", lambda m: m.sender, None),
            ("Date", lambda m: date_text(m.date), stamp), ("Message", lambda m: m.text, None)], 3, (150, 130, 145))
        self.chats = QListWidget()
        self.chats.currentRowChanged.connect(lambda _: self.filter())
        split = QSplitter()
        split.addWidget(self.chats)
        split.addWidget(self.with_reader(self.messages, lambda m: m.text))
        split.setSizes([210, 700])
        self.contacts = Table([("Name", lambda c: c.name, None), ("Phone", lambda c: c.phones, None),
                               ("Email", lambda c: c.emails, None)], 2, (240, 260))
        self.calls = Table([
            ("Contact", lambda c: c.contact, None), ("Number", lambda c: c.number, None),
            ("Date", lambda c: date_text(c.date), stamp), ("Type", lambda c: c.kind, None),
            ("Length", lambda c: duration_text(c.duration), lambda c: c.duration)], 0, (0, 160, 160, 100, 80))
        self.notes = Table([("Title", lambda n: n.title, None), ("Changed", lambda n: date_text(n.date), stamp),
                            ("Note", lambda n: n.text, None)], 2, (220, 150))
        self.tables = [("Messages", self.messages), ("Contacts", self.contacts), ("Calls", self.calls),
                       ("Notes", self.notes)]
        self.tabs = QTabWidget()
        for (title, table), widget in zip(self.tables, (split, self.contacts, self.calls,
                                                        self.with_reader(self.notes, lambda n: n.text))):
            self.tabs.addTab(widget, title)
        self.tabs.currentChanged.connect(lambda _: self.refresh())
        self.pdf = button("Save as PDF…", lambda: self.export("pdf"))
        self.csv = button("Save as spreadsheet (CSV)…", lambda: self.export("csv"))
        self.count = label("", "hint")
        for widget in (self.heading, self.hint, self.warning, self.search):
            self.box.addWidget(widget)
        self.box.addWidget(self.tabs, 1)
        self.row(self.count, None, self.csv, self.pdf)
        self.warning.hide()
        self.search.hide()
        self.tabs.hide()

    def with_reader(self, table, text):
        """A table with the full text of the selected row below it."""
        reader = QPlainTextEdit(readOnly=True, placeholderText="Select a row to read it in full")
        table.selectionModel().selectionChanged.connect(
            lambda *_: reader.setPlainText("\n\n".join(text(row) for row in table.selected()[:50])))
        table.model_.modelReset.connect(reader.clear)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(table)
        split.addWidget(reader)
        split.setSizes([400, 130])
        return split

    def show_backup(self, backup, data: BackupData):
        self.name = backup.device_name
        self.heading.setText(backup.device_name)
        self.hint.setText(f"Backup made {date_text(backup.date)}. Nothing here changes the backup.")
        self.warning.setText("\n".join(data.warnings))
        self.warning.setVisible(bool(data.warnings))
        self.search.clear()
        self.chats.blockSignals(True)
        self.chats.clear()
        self.chats.addItem("All conversations")
        latest = {}
        for message in data.messages:
            latest[message.contact] = max(latest.get(message.contact, 0), stamp(message))
        self.chats.addItems(sorted(latest, key=latest.get, reverse=True))
        self.chats.setCurrentRow(0)
        self.chats.blockSignals(False)
        for table, rows in ((self.messages, data.messages), (self.contacts, data.contacts),
                            (self.calls, data.calls), (self.notes, data.notes)):
            table.set_rows(rows)
        self.search.show()
        self.tabs.show()
        self.filter()

    def filter(self):
        row = self.chats.currentRow()
        chat = self.chats.item(row).text() if row > 0 else None
        for _, table in self.tables:
            only = (lambda m: m.contact == chat) if chat and table is self.messages else None
            table.refilter(self.search.text(), only)
        self.refresh()

    def refresh(self):
        table = self.tables[self.tabs.currentIndex()][1]
        shown = table.proxy.rowCount()
        self.count.setText(f"{shown:,} shown" if self.name else "")
        for control in (self.pdf, self.csv):
            control.setEnabled(self.idle and shown > 0)

    def export(self, kind):
        title, table = self.tables[self.tabs.currentIndex()]
        name = device.safe_name(f"{self.name} {title}.{kind}")
        path, _ = QFileDialog.getSaveFileName(self, "Save", str(Path.home() / name), f"{kind.upper()} (*.{kind})")
        if not path:
            return
        headers = [c[0] for c in table.model_.columns]
        rows = [[c[1](row) for c in table.model_.columns] for row in table.shown()]
        work = asyncio.to_thread(write_csv, Path(path), headers, rows) if kind == "csv" else \
            asyncio.to_thread(write_pdf, Path(path), f"{self.name}: {title}", headers, rows)
        self.window_.run("Saving…", work, lambda _: self.window_.tell("Saved", f"{len(rows):,} rows saved to {path}."),
                         title="It couldn't be saved")


def picture(data: bytes) -> QImage:
    from PIL import Image, ImageOps
    from pillow_heif import register_heif_opener
    register_heif_opener()
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((1000, 1000))
        image = ImageOps.exif_transpose(image).convert("RGBA")
        return QImage(image.tobytes(), image.width, image.height, QImage.Format.Format_RGBA8888).copy()


class PhotosPage(Page):
    def __init__(self, window):
        super().__init__(window)
        self.loaded_for = None
        self.preview_job = None
        self.table = Table([
            ("Name", lambda p: p.name, None), ("Date", lambda p: date_text(p.date), stamp),
            ("Kind", lambda p: "Video" if Path(p.name).suffix.lower() in device.VIDEO_TYPES else "Photo", None),
            ("Size", lambda p: size_text(p.size), lambda p: p.size)], 0, (0, 150, 70, 90))
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.selection())
        self.preview = label("Select a photo to see it")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(280, 280)
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.preview)
        split.setSizes([560, 360])
        self.hint = label("", "hint")
        self.load_ = button("Refresh", self.load)
        self.some = button("Copy selected…", lambda: self.copy(self.table.selected()))
        self.all = button("Copy all…", lambda: self.copy(self.table.shown()), "primary")
        self.box.addWidget(label("Photos & videos", "heading"))
        self.box.addWidget(self.hint)
        self.box.addWidget(split, 1)
        self.row(self.load_, None, self.some, self.all)

    def device_changed(self):
        self.loaded_for = None
        self.table.set_rows([])
        self.clear_preview("Select a photo to see it")
        self.refresh()

    def clear_preview(self, text):
        self.preview.setPixmap(QPixmap())
        self.preview.setText(text)

    def refresh(self):
        self.load_.setEnabled(self.ready)
        self.some.setEnabled(self.ready and bool(self.table.selected()))
        self.all.setEnabled(self.ready and bool(self.table.model_.rows))
        if not self.device:
            self.hint.setText("Connect a phone to see its photos.")
        elif self.loaded_for != self.device:
            self.hint.setText("")

    def shown(self):
        if self.ready and self.loaded_for != self.device:
            self.load()

    def load(self):
        phone = self.device

        def done(photos):
            if self.device != phone:
                return
            self.loaded_for = phone
            self.table.set_rows(photos)
            total = size_text(sum(p.size for p in photos))
            self.hint.setText(f"{len(photos):,} on the phone, {total}. Photos kept only in iCloud aren't listed: "
                              "to include them, choose Download and Keep Originals on the phone first.")
            self.refresh()
        self.window_.run("Looking through photos…", device.list_photos(phone.udid, self.window_.progress), done,
                         title="The photos couldn't be listed")

    def selection(self):
        self.refresh()
        chosen = self.table.selected()
        if self.preview_job:
            self.preview_job.cancel()
            self.preview_job = None
        if len(chosen) != 1 or not self.device:
            self.clear_preview(f"{len(chosen)} selected" if chosen else "Select a photo to see it")
            return
        self.clear_preview("Loading…")

        async def fetch():
            data = await device.photo_preview(self.device.udid, chosen[0])
            return await asyncio.to_thread(picture, data) if data else None

        def done(image):
            if self.table.selected() == chosen:
                if image is None:
                    self.clear_preview("No preview for this one")
                else:
                    self.preview.setPixmap(QPixmap.fromImage(image).scaled(
                        self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation))

        def failed(_error, _text):
            if self.table.selected() == chosen:
                self.clear_preview("No preview for this one")
        self.preview_job = self.window_.jobs.start(fetch(), done, failed)

    def copy(self, photos):
        folder = QFileDialog.getExistingDirectory(self, "Copy photos to", str(Path.home()))
        if folder:
            self.window_.run("Copying…", device.copy_photos(self.device.udid, photos, Path(folder),
                                                            self.window_.progress),
                             self.window_.copied, title="The copy stopped early")


class MusicPage(Page):
    def __init__(self, window):
        super().__init__(window)
        self.loaded_for = None
        self.table = Table([
            ("Title", lambda t: t.title, None), ("Artist", lambda t: t.artist, None), ("Album", lambda t: t.album, None),
            ("Length", lambda t: duration_text(t.seconds) if t.seconds else "", lambda t: t.seconds),
            ("Size", lambda t: size_text(t.file.size), lambda t: t.file.size)], 0, (0, 200, 220, 70, 90))
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.refresh())
        self.hint = label("", "hint")
        self.search = QLineEdit(placeholderText="Search")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        self.load_ = button("Refresh", self.load)
        self.some = button("Copy selected to computer…", lambda: self.copy(self.table.selected()))
        self.all = button("Copy all to computer…", lambda: self.copy(self.table.shown()), "primary")
        self.add = QPushButton("Add music to phone")
        menu = QMenu(self.add)
        menu.addAction("Songs…", self.add_songs)
        menu.addAction("A folder of songs…", self.add_folder)
        self.add.setMenu(menu)
        self.box.addWidget(label("Music", "heading"))
        self.box.addWidget(self.hint)
        self.box.addWidget(self.search)
        self.box.addWidget(self.table, 1)
        self.row(self.load_, self.add, None, self.some, self.all)

    def device_changed(self):
        self.loaded_for = None
        self.table.set_rows([])
        self.hint.setText("" if self.device else "Connect a phone to see its music.")
        self.refresh()

    def filter(self, text):
        self.table.refilter(text)
        self.refresh()

    def refresh(self):
        self.load_.setEnabled(self.ready)
        self.add.setEnabled(self.ready)
        self.some.setEnabled(self.ready and bool(self.table.selected()))
        self.all.setEnabled(self.ready and self.table.proxy.rowCount() > 0)
        self.all.setText("Copy all shown to computer…" if self.search.text().strip() else "Copy all to computer…")
        if not self.device:
            self.hint.setText("Connect a phone to see its music.")

    def shown(self):
        if self.ready and self.loaded_for != self.device:
            self.load()

    def load(self):
        phone = self.device

        def done(music):
            if self.device != phone:
                return
            self.loaded_for = phone
            self.table.set_rows(music.tracks)
            text = f"{len(music.tracks):,} songs that can be copied, {size_text(sum(t.file.size for t in music.tracks))}."
            if music.protected:
                text += f" {music.protected:,} more are copy-protected Apple Music downloads, which can't be."
            text += " Songs that only stream aren't stored on the phone."
            if music.tracks and not music.named:
                text += " The phone's song titles couldn't be read, so file names are shown."
            self.hint.setText(text)
            self.refresh()
        self.window_.run("Looking through music…", device.list_music(phone.udid, self.window_.progress), done,
                         title="The music couldn't be listed")

    def copy(self, tracks):
        folder = QFileDialog.getExistingDirectory(self, "Copy music to", str(Path.home()))
        if folder:
            self.window_.run("Copying…", device.copy_music(self.device.udid, tracks, Path(folder),
                                                           self.window_.progress),
                             self.window_.copied, title="The copy stopped early")

    def add_songs(self):
        kinds = " ".join(f"*{kind}" for kind in sorted(device.PLAYER_TYPES))
        files, _ = QFileDialog.getOpenFileNames(self, "Choose songs", str(Path.home()), f"Music ({kinds})")
        self.add_music([Path(f) for f in files])

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder of songs", str(Path.home()))
        self.add_music([Path(folder)] if folder else [])

    def add_music(self, paths):
        phone = self.device
        if paths and phone:
            self.window_.run("Looking for apps that can take music…", device.list_apps(phone.udid),
                             lambda apps: self.choose_player(phone, paths, apps),
                             title="The phone's apps couldn't be listed")

    def choose_player(self, phone, paths, apps):
        if self.device != phone:
            return
        last = self.window_.settings.value("music_app")
        players = sorted((a for a in apps if a.shares_files),
                         key=lambda a: (a.bundle_id != last, a.bundle_id != VLC, a.name.casefold()))
        if not players:
            self.window_.tell("Install a player app first", "Apple's Music app only takes songs from Apple's own "
                              "software. Install VLC from the App Store on the phone, then try again.")
            return
        names = [f"{a.name} ({a.bundle_id})" if [b.name for b in players].count(a.name) > 1 else a.name
                 for a in players]
        name, ok = QInputDialog.getItem(
            self, "Add music", "Songs will play in the app you choose, not in Apple's Music app.\n"
            "Pick one that plays music, such as VLC:", names, 0, False)
        if not ok:
            return
        app = players[names.index(name)]
        self.window_.settings.setValue("music_app", app.bundle_id)

        def done(result):
            if result == device.CopyResult():
                self.window_.tell("No songs found", "There were no music files there that a player app can use. "
                                  "Copy-protected Apple Music files are left out.")
            else:
                self.window_.copied(result, f"Open {app.name} on the phone to play them.")
        self.window_.run("Copying…", device.add_music(phone.udid, app.bundle_id, paths, self.window_.progress), done,
                         title="The copy stopped early")


class AppsPage(Page):
    def __init__(self, window):
        super().__init__(window)
        self.loaded_for = None
        self.app = None
        self.folder = "/Documents"
        self.apps = Table([
            ("App", lambda a: a.name, None), ("Version", lambda a: a.version, None),
            ("Size", lambda a: size_text(a.size), lambda a: a.size),
            ("Files", lambda a: "Shared" if a.shares_files else "", None)], 0, (0, 90, 90, 70))
        self.apps.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.apps.selectionModel().selectionChanged.connect(lambda *_: self.choose())
        self.files = Table([
            ("Name", lambda f: f.name + ("/" if f.is_folder else ""), None),
            ("Changed", lambda f: date_text(f.date), stamp),
            ("Size", lambda f: "" if f.is_folder else size_text(f.size), lambda f: f.size)], 0, (0, 145, 90))
        self.files.selectionModel().selectionChanged.connect(lambda *_: self.refresh())
        self.files.doubleClicked.connect(lambda _: self.enter())
        self.hint = label("", "hint")
        self.where = label("", "hint")
        self.load_ = button("Refresh", self.load)
        self.remove = button("Remove app…", self.remove_app, "danger")
        self.up = button("Up", lambda: self.browse(self.folder.rsplit("/", 1)[0]))
        self.save = button("Copy to computer…", self.download)
        self.add = button("Add files…", self.upload)
        left, right = QWidget(), QWidget()
        for side, widgets, buttons in ((left, (self.apps,), (self.load_, None, self.remove)),
                                       (right, (self.where, self.files), (self.up, None, self.save, self.add))):
            box = QVBoxLayout(side)
            box.setContentsMargins(0, 0, 0, 0)
            for widget in widgets:
                box.addWidget(widget)
            line = QHBoxLayout()
            for item in buttons:
                line.addStretch(1) if item is None else line.addWidget(item)
            box.addLayout(line)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([460, 460])
        self.box.addWidget(label("Apps & files", "heading"))
        self.box.addWidget(self.hint)
        self.box.addWidget(split, 1)

    def device_changed(self):
        self.loaded_for = None
        self.apps.set_rows([])
        self.choose()

    def refresh(self):
        browsing = self.ready and self.app is not None and self.app.shares_files
        self.load_.setEnabled(self.ready)
        self.remove.setEnabled(self.ready and self.app is not None)
        self.up.setEnabled(browsing and self.folder != "/Documents")
        self.save.setEnabled(browsing and bool(self.files.selected()))
        self.add.setEnabled(browsing)
        self.hint.setText("Files can be copied for apps marked Shared. Other apps keep theirs private."
                          if self.device else "Connect a phone to see its apps.")

    def shown(self):
        if self.ready and self.loaded_for != self.device:
            self.load()

    def load(self):
        phone = self.device

        def done(apps):
            if self.device == phone:
                self.loaded_for = phone
                self.apps.set_rows(apps)
                self.choose()
        self.window_.run("Listing apps…", device.list_apps(phone.udid), done, title="The apps couldn't be listed")

    def choose(self):
        chosen = self.apps.selected()
        self.app = chosen[0] if chosen else None
        self.files.set_rows([])
        self.where.setText("" if self.app is None else "Loading…" if self.app.shares_files
                           else f"{self.app.name} doesn't share its files.")
        self.folder = "/Documents"
        self.refresh()
        if self.app and self.app.shares_files:
            self.browse("/Documents")

    def browse(self, folder):
        app, phone = self.app, self.device

        def current():
            return self.app == app and self.device == phone

        def done(files):
            if current():
                self.folder = folder
                self.files.set_rows(files)
                self.where.setText(f"{app.name}: {folder.removeprefix('/Documents') or 'all files'}")
                self.refresh()
        self.window_.jobs.start(device.list_documents(phone.udid, app.bundle_id, folder), done,
                                lambda _, text: self.where.setText(text) if current() else None)

    def enter(self):
        chosen = self.files.selected()
        if self.ready and len(chosen) == 1 and chosen[0].is_folder:
            self.browse(chosen[0].path)

    def download(self):
        folder = QFileDialog.getExistingDirectory(self, "Copy files to", str(Path.home()))
        if folder:
            self.window_.run("Copying…", device.download_documents(
                self.device.udid, self.app.bundle_id, self.files.selected(), Path(folder), self.window_.progress),
                self.window_.copied, title="The copy stopped early")

    def upload(self):
        files, _ = QFileDialog.getOpenFileNames(self, f"Add files to {self.app.name}", str(Path.home()))
        if files:
            app, folder = self.app, self.folder

            def done(result):
                if self.app == app:
                    self.browse(folder)
                self.window_.copied(result)
            self.window_.run("Copying…", device.upload_documents(
                self.device.udid, app.bundle_id, [Path(f) for f in files], folder, self.window_.progress), done,
                title="The copy stopped early")

    def remove_app(self):
        app = self.app
        if self.window_.confirm(f"Remove {app.name}?", f"This deletes {app.name} and its data from "
                                f"{self.device.name}. It can't be undone.", "Remove app"):
            self.window_.run(f"Removing {app.name}…", device.remove_app(self.device.udid, app.bundle_id),
                             lambda _: self.load(), title=f"{app.name} wasn't removed")
