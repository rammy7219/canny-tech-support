"""Everything that talks to a connected iPhone or iPad.

All functions are coroutines that open their own connection, so unplugging a phone
only ever breaks the job in hand.
"""

import asyncio
import os
import posixpath
import re
import sqlite3
import sys
import tempfile
import unicodedata
from collections.abc import Callable
from contextlib import asynccontextmanager, closing, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pymobiledevice3 import exceptions as pmd
from pymobiledevice3 import usbmux
from pymobiledevice3.irecv_devices import IRECV_DEVICES
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.afc import AfcService
from pymobiledevice3.services.diagnostics import DiagnosticsService
from pymobiledevice3.services.house_arrest import HouseArrestService
from pymobiledevice3.services.installation_proxy import InstallationProxyService
from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

from .backups import BackupError, backup_info, check_password, unfinished_marker

PHOTO_TYPES = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".dng", ".tif", ".tiff"}
VIDEO_TYPES = {".mov", ".mp4", ".m4v"}
MUSIC_TYPES = {".mp3", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".alac", ".flac", ".m4b"}
PLAYER_TYPES = MUSIC_TYPES | {".ogg", ".opus", ".wma"}  # what apps such as VLC can also play
PROTECTED_TYPES = {".m4p", ".movpkg"}  # Apple Music downloads: only playable by the phone they are on
MUSIC_FOLDER = "/iTunes_Control/Music"
PURCHASES_FOLDER = "/Purchases"
MUSIC_LIBRARY = "/iTunes_Control/iTunes/MediaLibrary.sqlitedb"
PREVIEW_LIMIT = 40 * 1024 * 1024
LOCKED = "Unlock it to connect"
TRUST_TIMEOUT = 60
Progress = Callable[[float, str], None]


@dataclass(frozen=True)
class Device:
    udid: str
    name: str
    model: str


@dataclass
class Overview:
    name: str
    model: str
    ios_version: str
    serial: str
    phone_number: str
    total_bytes: int | None
    free_bytes: int | None
    battery_level: int | None
    battery_health: int | None  # percent of the capacity it was made with
    battery_cycles: int | None
    encrypts_backups: bool


@dataclass(frozen=True)
class RemoteFile:
    path: str
    size: int
    date: datetime
    is_folder: bool = False

    @property
    def name(self) -> str:
        return posixpath.basename(self.path)


@dataclass(frozen=True)
class Track:
    file: RemoteFile
    title: str
    artist: str = ""
    album: str = ""
    number: int = 0
    disc: int = 0
    seconds: int = 0


@dataclass
class Music:
    tracks: list[Track]
    protected: int  # copy-protected files, left out of `tracks`
    named: bool  # whether titles came from the phone's library


@dataclass(frozen=True)
class App:
    bundle_id: str
    name: str
    version: str
    size: int
    shares_files: bool


@dataclass
class CopyResult:
    copied: int = 0
    already_there: int = 0
    failed: list[str] = field(default_factory=list)


def model_name(product_type: str) -> str:
    return next((d.display_name for d in IRECV_DEVICES if d.product_type == product_type), product_type)


def friendly_error(error: BaseException) -> str:
    if isinstance(error, pmd.ConnectionFailedToUsbmuxdError):
        if sys.platform == "win32":
            return "Windows can't see iPhones yet. Install Apple Devices from the Microsoft Store, then try again."
        return "The Apple device service isn't answering. Restart the computer and try again."
    if isinstance(error, pmd.PasswordRequiredError):
        return "Unlock the phone with its passcode, then try again."
    if isinstance(error, pmd.UserDeniedPairingError):
        return "Don't Trust was chosen on the phone. Unplug it, plug it back in and tap Trust."
    if isinstance(error, (pmd.PairingDialogResponsePendingError, pmd.NotPairedError, pmd.FatalPairingError)):
        return "Unlock the phone, tap Trust on its screen, then try again."
    if isinstance(error, pmd.NotEnoughDiskSpaceError):
        return f"There isn't enough free space to finish. {error}"
    if isinstance(error, (pmd.ConnectionTerminatedError, pmd.ConnectionFailedError, pmd.NoDeviceConnectedError,
                          pmd.DeviceNotFoundError, pmd.BadDevError, ConnectionError, asyncio.IncompleteReadError)):
        return "The phone was disconnected. Check the cable, keep it unlocked and try again."
    if isinstance(error, PermissionError) and not isinstance(error, pmd.AfcException):
        return f"The computer refused access to {error.filename or 'that folder'}. Choose another folder."
    return str(error) or type(error).__name__


@asynccontextmanager
async def connect(udid: str):
    lockdown = await create_using_usbmux(serial=udid, autopair=True, pair_timeout=TRUST_TIMEOUT)
    try:
        yield lockdown
    finally:
        await lockdown.close()


async def list_devices(known: dict[str, Device] | None = None) -> list[Device]:
    """Connected devices. `known` spares asking a phone its name on every poll."""
    known = known or {}
    devices = []
    for udid in dict.fromkeys(d.serial for d in await usbmux.list_devices()):
        if udid not in known:
            try:
                lockdown = await create_using_usbmux(serial=udid, autopair=False)
            except (pmd.PyMobileDevice3Exception, OSError):
                devices.append(Device(udid, "iPhone or iPad", LOCKED))
                continue
            try:
                values = lockdown.all_values
                devices.append(Device(udid, values.get("DeviceName") or "iPhone or iPad",
                                      model_name(values.get("ProductType") or "")))
            finally:
                await lockdown.close()
        else:
            devices.append(known[udid])
    return devices


def battery_health(info: dict) -> int | None:
    nested = info.get("BatteryData") or {}

    def lookup(key):
        return info.get(key) or nested.get(key)

    designed = lookup("DesignCapacity")
    # MaxCapacity is not used: phones report it as a flat 100
    now = lookup("NominalChargeCapacity") or lookup("AppleRawMaxCapacity") or lookup("FullChargeCapacity")
    return min(100, round(100 * now / designed)) if now and designed else None


async def overview(udid: str) -> Overview:
    async with connect(udid) as lockdown:
        values = lockdown.all_values
        try:
            disk = await lockdown.get_value("com.apple.disk_usage") or {}
        except pmd.PyMobileDevice3Exception:
            disk = {}
        try:
            async with DiagnosticsService(lockdown) as diagnostics:
                battery = await diagnostics.get_battery() or {}
        except pmd.PyMobileDevice3Exception:
            battery = {}
        return Overview(
            name=values.get("DeviceName") or "",
            model=model_name(values.get("ProductType") or ""),
            ios_version=values.get("ProductVersion") or "",
            serial=values.get("SerialNumber") or "",
            phone_number=values.get("PhoneNumber") or "",
            total_bytes=disk.get("TotalDiskCapacity"),
            free_bytes=disk.get("TotalDataAvailable"),
            battery_level=battery.get("CurrentCapacity"),
            battery_health=battery_health(battery),
            battery_cycles=battery.get("CycleCount"),
            encrypts_backups=await Mobilebackup2Service(lockdown).get_will_encrypt(),
        )


# --- Backup and restore ---------------------------------------------------------------

async def make_backup(udid: str, folder: Path, new_password: str, progress: Progress) -> Path:
    """Backs up into folder/<udid>. `new_password` turns on encryption if the phone doesn't use it yet."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    async with connect(udid) as lockdown:
        # Mobilebackup2Service gets a fresh instance per command: a device link ends its connection
        if new_password and not await Mobilebackup2Service(lockdown).get_will_encrypt():
            progress(0, "Turning on encryption: enter the passcode on the phone if it asks")
            async with Mobilebackup2Service(lockdown) as service:
                await service.change_password(folder, new=new_password)
        progress(0, "Backing up: enter the passcode on the phone if it asks")
        path = folder / lockdown.udid
        marker = unfinished_marker(path)

        def moving(percent):  # first called once the phone starts sending, so a refusal spares an older backup
            marker.touch()
            progress(percent, "Backing up")

        async with Mobilebackup2Service(lockdown) as service:
            # full=False updates an earlier backup in place, as iTunes does; a first backup is always full
            await service.backup(full=False, backup_directory=folder, progress_callback=moving)
    marker.unlink(missing_ok=True)
    if not backup_info(path).complete:
        raise BackupError("The phone stopped before the backup was complete. Keep it unlocked and try again.")
    return path


async def restore_backup(udid: str, backup: Path, password: str, progress: Progress) -> None:
    backup = Path(backup)
    info = backup_info(backup)
    if not info.complete:
        raise BackupError("This backup is unfinished or damaged, so it can't be restored.")
    # Checked here first: the device library ignores a missing password without an error
    await asyncio.to_thread(check_password, backup, password)
    async with connect(udid) as lockdown:
        progress(0, "Restoring: keep the phone connected")
        async with Mobilebackup2Service(lockdown) as service:
            await service.restore(
                backup_directory=backup.parent, source=backup.name, password=password, system=True,
                settings=False,  # this flag keeps the phone's current settings; we want the backup's
                progress_callback=lambda percent: progress(percent, "Restoring: keep the phone connected"))


# --- Copying files off the phone ------------------------------------------------------

def safe_name(name: str) -> str:
    """A name the phone gave us, made fit for Windows and Mac and unable to leave its folder."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(". ")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = "_" + name
    return name or "_"


def _same_file(local: Path, remote: RemoteFile) -> bool:
    try:
        stat = local.stat()
    except OSError:
        return False
    return stat.st_size == remote.size and abs(stat.st_mtime - remote.date.timestamp()) < 3


async def _copy_file(afc, remote: RemoteFile, target: Path, result: CopyResult) -> None:
    """Copies without overwriting, and without leaving a partial file under the real name."""
    candidate, number = target, 1
    while candidate.exists():
        if _same_file(candidate, remote):
            result.already_there += 1
            return
        candidate = target.with_name(f"{target.stem} ({number}){target.suffix}")
        number += 1
    part = candidate.with_name(candidate.name + ".part")
    try:
        await afc.pull(remote.path, str(part), progress_bar=False)
        if part.stat().st_size != remote.size:
            raise OSError("the copy came out the wrong size")
        os.replace(part, candidate)
        result.copied += 1
    finally:
        part.unlink(missing_ok=True)


def _is_fatal(error: Exception) -> bool:
    """Whether carrying on with the next file is pointless."""
    if isinstance(error, (pmd.ConnectionTerminatedError, ConnectionError, asyncio.IncompleteReadError)):
        return True
    return isinstance(error, OSError) and not isinstance(error, pmd.AfcException) and error.errno == 28  # disk full


async def _copy_many(afc, files: list[tuple[RemoteFile, Path]], progress: Progress) -> CopyResult:
    result = CopyResult()
    total = sum(f.size for f, _ in files) or 1
    done = 0
    for index, (remote, target) in enumerate(files, 1):
        progress(100 * done / total, f"Copying {index} of {len(files)}: {target.name}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            await _copy_file(afc, remote, target, result)
        except Exception as error:
            if _is_fatal(error):
                raise
            result.failed.append(f"{target.name}: {friendly_error(error)}")
        done += remote.size
    progress(100, "Finished")
    return result


async def _list_folder(afc, folder: str) -> list[RemoteFile]:
    gate = asyncio.Semaphore(16)

    async def describe(name):
        path = posixpath.join(folder, name)
        async with gate:
            try:
                stat = await afc.stat(path)
            except pmd.AfcException:  # vanished or off limits since it was listed
                return None
        return RemoteFile(path, stat["st_size"], stat["st_mtime"], stat["st_ifmt"] == "S_IFDIR")

    found = await asyncio.gather(*(describe(n) for n in await afc.listdir(folder)))
    return [f for f in found if f]


# --- Photos ---------------------------------------------------------------------------

async def list_photos(udid: str, progress: Progress) -> list[RemoteFile]:
    photos = []
    async with connect(udid) as lockdown, AfcService(lockdown) as afc:
        folders = [f for f in await _list_folder(afc, "/DCIM") if f.is_folder]
        for index, folder in enumerate(folders):
            progress(100 * index / len(folders), f"Looking through photos ({len(photos)} found)")
            photos += [f for f in await _list_folder(afc, folder.path)
                       if posixpath.splitext(f.name)[1].lower() in PHOTO_TYPES | VIDEO_TYPES]
    return sorted(photos, key=lambda f: f.date, reverse=True)


async def copy_photos(udid: str, photos: list[RemoteFile], folder: Path, progress: Progress) -> CopyResult:
    async with connect(udid) as lockdown, AfcService(lockdown) as afc:
        return await _copy_many(afc, [(p, Path(folder) / safe_name(p.name)) for p in photos], progress)


async def photo_preview(udid: str, photo: RemoteFile) -> bytes | None:
    """The phone's own thumbnail, else the picture itself; None if neither can be shown."""
    async with connect(udid) as lockdown, AfcService(lockdown) as afc:
        folder = f"/PhotoData/Thumbnails/V2{photo.path}"
        try:
            thumbs = [t for t in await _list_folder(afc, folder) if t.name.lower().endswith(".jpg")]
            if thumbs:
                return await afc.get_file_contents(max(thumbs, key=lambda t: t.size).path)
        except pmd.AfcException:
            pass
        if posixpath.splitext(photo.name)[1].lower() in PHOTO_TYPES and photo.size <= PREVIEW_LIMIT:
            return await afc.get_file_contents(photo.path)
    return None


# --- Music ----------------------------------------------------------------------------

def _read_library(path: Path) -> dict[str, tuple]:
    """Song details keyed by the file's path on the phone."""
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute("""
            SELECT b.path, x.location, x.title, r.item_artist, a.album, i.track_number, i.disc_number, x.total_time_ms
            FROM item i JOIN item_extra x ON x.item_pid = i.item_pid
            JOIN base_location b ON b.base_location_id = i.base_location_id
            LEFT JOIN item_artist r ON r.item_artist_pid = i.item_artist_pid
            LEFT JOIN album a ON a.album_pid = i.album_pid
            WHERE x.location <> ''""").fetchall()
    return {posixpath.join("/", folder or "", name): (title, artist or "", album or "", number or 0, disc or 0,
                                                      round((length or 0) / 1000))
            for folder, name, title, artist, album, number, disc, length in rows}


async def _music_details(afc) -> dict[str, tuple] | None:
    with tempfile.TemporaryDirectory(prefix="canny-phone-") as temp:
        local = Path(temp) / "library"
        try:
            await afc.pull(MUSIC_LIBRARY, str(local), progress_bar=False)
            # The newest changes sit in a separate journal until the phone tidies up
            for name in await afc.listdir(posixpath.dirname(MUSIC_LIBRARY)):
                if name == posixpath.basename(MUSIC_LIBRARY) + "-wal":
                    await afc.pull(MUSIC_LIBRARY + "-wal", str(local) + "-wal", progress_bar=False)
            return await asyncio.to_thread(_read_library, local)
        except (pmd.AfcException, sqlite3.Error):
            return None


async def list_music(udid: str, progress: Progress) -> Music:
    async def inside(folder):
        try:
            return await _list_folder(afc, folder)
        except pmd.AfcFileNotFoundError:  # this phone has never held any
            return []

    async with connect(udid) as lockdown, AfcService(lockdown) as afc:
        progress(0, "Looking through music")
        found = await inside(PURCHASES_FOLDER)
        folders = [f for f in await inside(MUSIC_FOLDER) if f.is_folder]
        for index, folder in enumerate(folders):
            progress(100 * index / len(folders), "Looking through music")
            found += await inside(folder.path)
        details = await _music_details(afc)

    tracks, protected = [], 0
    for file in found:
        stem, kind = posixpath.splitext(file.name)
        if kind.lower() in PROTECTED_TYPES:
            protected += 1
        elif kind.lower() in MUSIC_TYPES and not file.is_folder:
            title, *rest = (details or {}).get(file.path, (stem,))
            tracks.append(Track(file, title or stem, *rest))
    tracks.sort(key=lambda t: (t.artist.casefold(), t.album.casefold(), t.disc, t.number, t.title.casefold()))
    return Music(tracks, protected, details is not None)


def _music_path(track: Track) -> Path:
    """Artist/Album/03 Title.mp3, with each part short enough for Windows."""
    kind = posixpath.splitext(track.file.name)[1]
    number = f"{track.number:02} " if track.number else ""
    if track.disc > 1 and number:
        number = f"{track.disc}-{number}"
    return Path(safe_name((track.artist or "Unknown artist")[:60]), safe_name((track.album or "Unknown album")[:60]),
                safe_name((number + track.title)[:80].rstrip() + kind))


async def copy_music(udid: str, tracks: list[Track], folder: Path, progress: Progress) -> CopyResult:
    async with connect(udid) as lockdown, AfcService(lockdown) as afc:
        return await _copy_many(afc, [(t.file, Path(folder) / _music_path(t)) for t in tracks], progress)


# --- Apps and their documents ---------------------------------------------------------

async def list_apps(udid: str) -> list[App]:
    async with connect(udid) as lockdown, InstallationProxyService(lockdown) as service:
        found = await service.get_apps(application_type="User", calculate_sizes=True)
    apps = [App(bundle_id, info.get("CFBundleDisplayName") or info.get("CFBundleName") or bundle_id,
                str(info.get("CFBundleShortVersionString") or ""),
                (info.get("StaticDiskUsage") or 0) + (info.get("DynamicDiskUsage") or 0),
                bool(info.get("UIFileSharingEnabled")))
            for bundle_id, info in found.items()]
    return sorted(apps, key=lambda a: a.name.casefold())


async def remove_app(udid: str, bundle_id: str) -> None:
    async with connect(udid) as lockdown, InstallationProxyService(lockdown) as service:
        await service.uninstall(bundle_id)


@asynccontextmanager
async def _documents(udid: str, bundle_id: str):
    async with connect(udid) as lockdown:
        async with await HouseArrestService.create(lockdown, bundle_id, documents_only=True) as afc:
            yield afc


async def list_documents(udid: str, bundle_id: str, folder: str = "/Documents") -> list[RemoteFile]:
    async with _documents(udid, bundle_id) as afc:
        found = await _list_folder(afc, folder)
    return sorted(found, key=lambda f: (not f.is_folder, f.name.casefold()))


async def download_documents(udid: str, bundle_id: str, items: list[RemoteFile], folder: Path,
                             progress: Progress) -> CopyResult:
    async def expand(item, target):
        if not item.is_folder:
            return [(item, target / safe_name(item.name))]
        inner = target / safe_name(item.name)
        inner.mkdir(parents=True, exist_ok=True)
        return [pair for child in await _list_folder(afc, item.path) for pair in await expand(child, inner)]

    async with _documents(udid, bundle_id) as afc:
        files = [pair for item in items for pair in await expand(item, Path(folder))]
        return await _copy_many(afc, files, progress)


async def upload_documents(udid: str, bundle_id: str, files: list[Path], folder: str,
                           progress: Progress) -> CopyResult:
    async with _documents(udid, bundle_id) as afc:
        return await _send_many(afc, [(Path(f), folder) for f in files], progress, skip_same=False)


def find_music(paths: list[Path]) -> list[tuple[Path, str]]:
    """Playable files among `paths`, each with its folder on the phone. Folders keep their layout."""
    found = []
    for path in map(Path, paths):
        inside = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        for file in inside:
            if file.suffix.lower() in PLAYER_TYPES and not file.name.startswith("."):
                parts = file.parent.relative_to(path.parent).parts if path.is_dir() else ()
                found.append((file, posixpath.join("/Documents", *parts)))
    return found


async def add_music(udid: str, bundle_id: str, paths: list[Path], progress: Progress) -> CopyResult:
    """Copies songs into a player app's documents."""
    songs = await asyncio.to_thread(find_music, paths)
    async with _documents(udid, bundle_id) as afc:
        return await _send_many(afc, songs, progress, skip_same=True)


async def _send_many(afc, files: list[tuple[Path, str]], progress: Progress, skip_same: bool) -> CopyResult:
    """Copies onto the phone without overwriting. `skip_same` passes over files with the same name and size."""
    result = CopyResult()
    sizes = [file.stat().st_size for file, _ in files]
    total, done = sum(sizes) or 1, 0
    with suppress(pmd.AfcException, KeyError, ValueError):  # some phones don't say; the copy then finds out
        free = int((await afc.get_device_info())["FSFreeBytes"])
        if free < total:
            raise pmd.NotEnoughDiskSpaceError(f"The phone has {free / 1e9:.1f} GB free and these files need "
                                              f"{total / 1e9:.1f} GB.")
    taken: dict[str, dict[str, int]] = {}  # folder -> name -> size
    for index, ((file, folder), size) in enumerate(zip(files, sizes), 1):
        progress(100 * done / total, f"Copying {index} of {len(files)}: {file.name}")
        done += size
        try:
            if folder not in taken:
                if folder != "/Documents":
                    await afc.makedirs(folder)
                taken[folder] = {_same_text(f.name): f.size for f in await _list_folder(afc, folder)}
            names = taken[folder]
            name, number, present = file.name, 1, False
            while _same_text(name) in names:
                present = skip_same and names[_same_text(name)] == size
                if present:
                    break
                name = f"{file.stem} ({number}){file.suffix}"
                number += 1
            if present:
                result.already_there += 1
                continue
            await _send_file(afc, file, posixpath.join(folder, name))
            names[_same_text(name)] = size
            result.copied += 1
        except Exception as error:
            if _is_fatal(error):
                raise
            result.failed.append(f"{file.name}: {friendly_error(error)}")
    progress(100, "Finished")
    return result


def _same_text(name: str) -> str:
    """Macs and phones may store the same accented name differently."""
    return unicodedata.normalize("NFC", name)


async def _send_file(afc, file: Path, remote: str) -> None:
    """Uses a temporary name until complete, so an interrupted copy never looks like a real file."""
    part = remote + ".part"
    try:
        await afc.push(str(file), part, progress_bar=False)
        await afc.rename(part, remote)
    except BaseException:
        with suppress(Exception):
            await asyncio.wait_for(afc.rm_single(part, force=True), 3)
        raise
