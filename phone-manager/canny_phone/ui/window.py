"""The main window: devices on the left, sections on the right, current job along the bottom."""

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressBar,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, device
from .jobs import Jobs
from .pages import AppsPage, BackupsPage, DataPage, MusicPage, OverviewPage, PhotosPage
from .widgets import button, label

POLL_MS = 3000


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1160, 740)
        self.settings = settings or QSettings("Canny Tech Support", APP_NAME)
        self.jobs = Jobs(self)
        self.device: device.Device | None = None
        self.known: dict[str, device.Device] = {}
        self.job = None

        self.device_list = QListWidget(objectName="devices")
        self.device_list.currentItemChanged.connect(lambda item, _: self._choose(item))
        self.device_hint = label("Looking for devices…")
        sidebar = QWidget(objectName="sidebar")
        sidebar.setFixedWidth(230)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 20, 16, 16)
        side.addWidget(label(APP_NAME, "brand"))
        side.addSpacing(12)
        side.addWidget(self.device_list, 1)
        side.addWidget(self.device_hint)

        self.overview = OverviewPage(self)
        self.backups = BackupsPage(self)
        self.data = DataPage(self)
        self.photos = PhotosPage(self)
        self.music = MusicPage(self)
        self.apps = AppsPage(self)
        self.pages = [self.overview, self.backups, self.data, self.photos, self.music, self.apps]
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for page, title in zip(self.pages, ("Overview", "Backups", "Messages && data", "Photos && videos",
                                            "Music", "Apps && files")):
            self.tabs.addTab(page, title)
        self.tabs.currentChanged.connect(lambda _: self.tabs.currentWidget().shown())

        self.job_text = label()
        self.job_bar = QProgressBar()
        self.job_bar.setTextVisible(False)
        self.job_cancel = button("Cancel", self._cancel)
        self.footer = QWidget()
        foot = QHBoxLayout(self.footer)
        foot.addWidget(self.job_text, 2)
        foot.addWidget(self.job_bar, 1)
        foot.addWidget(self.job_cancel)
        self.footer.hide()

        right = QVBoxLayout()
        right.setContentsMargins(8, 8, 8, 8)
        right.addWidget(self.tabs, 1)
        right.addWidget(self.footer)
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(sidebar)
        row.addLayout(right, 1)
        self.setCentralWidget(body)

        for page in self.pages:
            page.refresh()
        self.timer = QTimer(self, singleShot=True, interval=POLL_MS)
        self.timer.timeout.connect(self.poll)

    # --- Devices ---

    def poll(self):
        self.jobs.start(device.list_devices(dict(self.known)), self._devices, self._no_devices)

    def _devices(self, devices):
        self.known = {d.udid: d for d in devices if d.model != device.LOCKED}
        rows = [self.device_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.device_list.count())]
        if rows != devices:
            current = self.device.udid if self.device else None
            self.device_list.blockSignals(True)
            self.device_list.clear()
            for found in devices:
                item = QListWidgetItem(f"{found.name}\n{found.model}")
                item.setData(Qt.ItemDataRole.UserRole, found)
                self.device_list.addItem(item)
            wanted = next((i for i, d in enumerate(devices) if d.udid == current), 0)
            self.device_list.setCurrentRow(wanted if devices else -1)
            self.device_list.blockSignals(False)
            self._choose(self.device_list.currentItem())
        self.device_hint.setText("" if devices else
                                 "Plug in an iPhone or iPad with its cable, unlock it and tap Trust.")
        self.timer.start()

    def _no_devices(self, _error, text):
        self._devices([])
        self.device_hint.setText(text)

    def _choose(self, item):
        chosen = item.data(Qt.ItemDataRole.UserRole) if item else None
        if chosen != self.device:
            self.device = chosen
            for page in self.pages:
                page.device_changed()
            self.tabs.currentWidget().shown()

    # --- Jobs ---

    def progress(self, percent: float, text: str):
        """Safe to call from the device thread."""
        def show():
            if self.job:
                self.job_bar.setRange(0, 100 if percent else 0)
                self.job_bar.setValue(int(percent))
                self.job_text.setText(text)
        self.jobs.on_window(show)

    def run(self, text: str, coroutine, done, failed=None, title: str = "That didn't work"):
        """Runs the one foreground job, with a progress bar and Cancel."""
        if self.job:
            coroutine.close()
            return

        def finish(then):
            self.job = None
            self.footer.hide()
            self._refresh()
            then()

        def fail(error, message):
            if not (failed and failed(error)):
                self.problem(title, message)

        self.job_text.setText(text)
        self.job_bar.setRange(0, 0)
        self.job_cancel.setEnabled(True)
        self.footer.show()
        self.job = self.jobs.start(coroutine, lambda result: finish(lambda: done(result)),
                                   lambda error, message: finish(lambda: fail(error, message)),
                                   lambda: finish(lambda: self.statusBar().showMessage("Cancelled", 4000)))
        self._refresh()

    def _refresh(self):
        for page in self.pages:
            page.refresh()

    def _cancel(self):
        self.job_cancel.setEnabled(False)
        self.job.cancel()

    # --- Messages ---

    def _box(self, icon, title, text, buttons=QMessageBox.StandardButton.Ok):
        box = QMessageBox(icon, title, title, buttons, self)
        box.setInformativeText(text)
        box.setTextFormat(Qt.TextFormat.PlainText)
        return box

    def problem(self, title, text):
        self._box(QMessageBox.Icon.Warning, title, text).exec()

    def tell(self, title, text):
        self._box(QMessageBox.Icon.Information, title, text).exec()

    def confirm(self, title, text, action) -> bool:
        box = self._box(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Cancel)
        yes = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is yes

    def copied(self, result: device.CopyResult, after: str = ""):
        text = f"{result.copied} copied."
        if result.already_there:
            text += f" {result.already_there} were already there."
        if result.failed:
            shown = "\n".join(result.failed[:12])
            more = f"\n…and {len(result.failed) - 12} more" if len(result.failed) > 12 else ""
            self.problem("Some files weren't copied", f"{text}\n\n{shown}{more}")
        else:
            self.tell("Copy finished", f"{text} {after}".strip())

    def closeEvent(self, event: QCloseEvent):
        if self.job and not self.confirm("Stop and close?", "A job is still running and will be left unfinished.",
                                         "Stop and close"):
            event.ignore()
            return
        self.timer.stop()
        self.jobs.stop()
        event.accept()

