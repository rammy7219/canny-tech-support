"""Finds iPhone backups on disk and reads messages, contacts, calls and notes from them.

Backups are only ever read. Databases are copied (and decrypted if need be) into a
temporary folder that is deleted before `read_backup` returns.
"""

import gc
import plistlib
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from iphone_backup_decrypt import EncryptedBackup
from iphone_backup_decrypt.exceptions import IncorrectPassphraseError
from iphone_backup_decrypt.utils import backup_file_path

from .decoders import attributed_body_text, note_text

APPLE_EPOCH = 978307200  # 2001-01-01 UTC
LOCKED_NOTE = "[Locked note: unlock it on the phone to read it]"


class BackupError(Exception):
    """The backup cannot be used; the message is fit to show."""


class WrongPassword(BackupError):
    pass


@dataclass
class BackupInfo:
    path: Path
    udid: str
    device_name: str
    model: str
    ios_version: str
    date: datetime | None
    encrypted: bool
    complete: bool


@dataclass
class Message:
    contact: str  # the conversation
    sender: str
    date: datetime | None
    text: str


@dataclass
class Contact:
    name: str
    phones: str
    emails: str


@dataclass
class Call:
    contact: str
    number: str
    date: datetime | None
    kind: str
    duration: int


@dataclass
class Note:
    title: str
    date: datetime | None
    text: str


@dataclass
class BackupData:
    messages: list[Message] = field(default_factory=list)
    contacts: list[Contact] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _plist(path: Path) -> dict:
    try:
        value = plistlib.loads(path.read_bytes())
    except Exception:  # missing, empty or damaged: plistlib raises several unrelated types
        return {}
    return value if isinstance(value, dict) else {}


def unfinished_marker(path: Path) -> Path:
    """Exists beside a backup while it is being written.

    The device library marks a backup "finished" before it starts, so that alone can't be trusted.
    """
    return path.with_name(path.name + ".unfinished")


def backup_info(path: Path) -> BackupInfo:
    info, manifest, status = (_plist(path / f"{n}.plist") for n in ("Info", "Manifest", "Status"))
    when = info.get("Last Backup Date")
    if isinstance(when, datetime):
        when = when.replace(tzinfo=timezone.utc).astimezone()
    else:
        when = None
    return BackupInfo(
        path=path,
        udid=info.get("Unique Identifier") or path.name,
        device_name=info.get("Device Name") or path.name,
        model=info.get("Product Type") or "",
        ios_version=info.get("Product Version") or "",
        date=when,
        encrypted=bool(manifest.get("IsEncrypted")),
        complete=bool(manifest) and (path / "Manifest.db").is_file() and status.get("SnapshotState") == "finished"
        and not unfinished_marker(path).exists(),
    )


def list_backups(folder: Path) -> list[BackupInfo]:
    """Backups directly inside `folder`, newest first. Raises PermissionError if macOS blocks access."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = [backup_info(p) for p in folder.iterdir() if p.is_dir() and (p / "Info.plist").is_file()]
    return sorted(found, key=lambda b: b.date.timestamp() if b.date else 0, reverse=True)


def _date(value) -> datetime | None:
    if not value:
        return None
    if abs(value) > 10**11:  # nanoseconds since iOS 11, seconds before
        value /= 10**9
    try:
        return datetime.fromtimestamp(value + APPLE_EPOCH, timezone.utc).astimezone()
    except (OverflowError, OSError, ValueError):
        return None


def _key(address: str) -> str:
    """Matches 07123 456789 with +447123456789."""
    if "@" in address:
        return address.lower()
    digits = re.sub(r"\D", "", address)
    return digits[-10:] if len(digits) >= 10 else digits or address


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _read_contacts(db) -> tuple[list[Contact], dict[str, str]]:
    values: dict[int, dict[int, list[str]]] = {}
    for person, prop, value in db.execute(
            "SELECT record_id, property, value FROM ABMultiValue WHERE property IN (3, 4) AND value IS NOT NULL"):
        values.setdefault(person, {}).setdefault(prop, []).append(str(value))
    contacts, names = [], {}
    for rowid, first, last, company in db.execute("SELECT ROWID, First, Last, Organization FROM ABPerson"):
        phones, emails = (values.get(rowid, {}).get(p, []) for p in (3, 4))
        name = " ".join(x for x in (first, last) if x) or company or (phones + emails + ["No name"])[0]
        contacts.append(Contact(name, ", ".join(phones), ", ".join(emails)))
        names.update({_key(v): name for v in phones + emails})
    return sorted(contacts, key=lambda c: c.name.casefold()), names


def _read_messages(db, names) -> list[Message]:
    columns = _columns(db, "message")
    body = "m.attributedBody" if "attributedBody" in columns else "NULL"
    # 2000-3999 are "Loved ..." style reactions, not messages
    reactions = "WHERE COALESCE(m.associated_message_type, 0) NOT BETWEEN 2000 AND 3999" \
        if "associated_message_type" in columns else ""
    files: dict[int, list[str]] = {}
    for message, name, path in db.execute(
            "SELECT j.message_id, a.transfer_name, a.filename FROM message_attachment_join j "
            "JOIN attachment a ON a.ROWID = j.attachment_id"):
        files.setdefault(message, []).append(name or (path or "file").rsplit("/", 1)[-1])

    def named(address):
        return names.get(_key(address), address) if address else "Unknown"

    messages = []
    for rowid, text, blob, date, mine, handle, chat, title in db.execute(f"""
            SELECT m.ROWID, m.text, {body}, m.date, m.is_from_me, h.id, c.chat_identifier, c.display_name
            FROM message m
            LEFT JOIN handle h ON h.ROWID = m.handle_id
            LEFT JOIN (SELECT message_id, MIN(chat_id) AS chat_id FROM chat_message_join GROUP BY message_id) j
                ON j.message_id = m.ROWID
            LEFT JOIN chat c ON c.ROWID = j.chat_id
            {reactions} ORDER BY m.date, m.ROWID"""):
        parts = [(text or attributed_body_text(blob)).replace("\ufffc", "").strip()]
        parts += [f"[Attachment: {name}]" for name in files.get(rowid, [])]
        content = "\n".join(p for p in parts if p)
        if content:
            messages.append(Message(title or named(chat or handle), "Me" if mine else named(handle),
                                    _date(date), content))
    return messages


def _read_calls(db, names) -> list[Call]:
    calls = []
    for address, date, duration, outgoing, answered in db.execute(
            "SELECT ZADDRESS, ZDATE, ZDURATION, ZORIGINATED, ZANSWERED FROM ZCALLRECORD ORDER BY ZDATE DESC"):
        number = address.decode("utf-8", "replace") if isinstance(address, bytes) else str(address or "")
        kind = "Outgoing" if outgoing else "Incoming" if answered else "Missed"
        calls.append(Call(names.get(_key(number), number) or "Unknown", number, _date(date), kind,
                          round(duration or 0)))
    return calls


def _read_notes(db) -> list[Note]:
    columns = _columns(db, "ZICCLOUDSYNCINGOBJECT")
    # Core Data numbers these columns differently between iOS versions
    title = next(c for c in ("ZTITLE1", "ZTITLE2", "ZTITLE") if c in columns)
    changed = [c for c in ("ZMODIFICATIONDATE1", "ZMODIFICATIONDATE") if c in columns]
    date = f"COALESCE({', '.join('o.' + c for c in changed)}, NULL)" if changed else "NULL"
    locked = "o.ZISPASSWORDPROTECTED" if "ZISPASSWORDPROTECTED" in columns else "0"
    live = "WHERE COALESCE(o.ZMARKEDFORDELETION, 0) = 0" if "ZMARKEDFORDELETION" in columns else ""
    notes = []
    for name, when, is_locked, blob in db.execute(f"""
            SELECT o.{title}, {date}, {locked}, d.ZDATA FROM ZICCLOUDSYNCINGOBJECT o
            JOIN ZICNOTEDATA d ON d.ZNOTE = o.Z_PK {live}"""):
        if is_locked:
            text = LOCKED_NOTE
        else:
            try:
                text = note_text(blob)
            except Exception:  # one damaged note must not hide the others
                text = "[This note could not be read]"
        notes.append(Note(name or text.split("\n")[0][:60] or "Untitled", _date(when), text))
    return sorted(notes, key=lambda n: n.date.timestamp() if n.date else 0, reverse=True)


class _Source:
    """Copies single files out of a plain or encrypted backup."""

    def __init__(self, path: Path, encrypted: bool, password: str | None):
        self.path = path
        self.unlocked = None
        if encrypted:
            if not password:
                raise WrongPassword("This backup is encrypted. Enter its backup password to open it.")
            self.unlocked = EncryptedBackup(backup_directory=str(path), passphrase=password)
            try:
                self.unlocked.test_decryption()
            except IncorrectPassphraseError:
                raise WrongPassword("That password doesn't open this backup.") from None

    def extract(self, domain: str, relative: str, target: Path) -> None:
        if self.unlocked:
            self.unlocked.extract_file(relative_path=relative, domain_like=domain, output_filename=str(target))
            return
        uri = (self.path / "Manifest.db").resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute("SELECT fileID FROM Files WHERE domain = ? AND relativePath = ? AND flags = 1",
                             (domain, relative)).fetchone()
        if row is None:
            raise FileNotFoundError(relative)
        shutil.copyfile(backup_file_path(str(self.path), row[0]), target)


def check_password(path: Path, password: str | None) -> None:
    """Raises WrongPassword unless `password` opens the backup (or it isn't encrypted)."""
    source = _Source(Path(path), backup_info(Path(path)).encrypted, password)
    del source
    gc.collect()


def read_backup(path: Path, password: str | None = None) -> BackupData:
    path = Path(path)
    info = backup_info(path)
    if not info.complete:
        raise BackupError("This backup is unfinished or damaged. Run the backup again.")
    data = BackupData()
    names: dict[str, str] = {}
    try:
        source = _Source(path, info.encrypted, password)
    except BackupError:
        raise
    except Exception as error:
        raise BackupError(f"This backup could not be opened: {error}") from error

    def load(label, domain, relative, reader, missing):
        target = Path(temp) / label
        try:
            source.extract(domain, relative, target)
            with closing(sqlite3.connect(target)) as db:
                return reader(db)
        except FileNotFoundError:
            data.warnings.append(f"No {label} in this backup{missing}.")
        except Exception as error:
            data.warnings.append(f"The {label} could not be read ({error}).")
        return None

    try:
        with tempfile.TemporaryDirectory(prefix="canny-phone-") as temp:
            loaded = load("contacts", "HomeDomain", "Library/AddressBook/AddressBook.sqlitedb", _read_contacts, "")
            if loaded:
                data.contacts, names = loaded
            data.messages = load("messages", "HomeDomain", "Library/SMS/sms.db",
                                 lambda db: _read_messages(db, names), "") or []
            data.calls = load("call history", "HomeDomain", "Library/CallHistoryDB/CallHistory.storedata",
                              lambda db: _read_calls(db, names),
                              "" if info.encrypted else " (Apple only includes it in encrypted backups)") or []
            data.notes = load("notes", "AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite",
                              _read_notes, "") or []
    finally:
        # EncryptedBackup deletes its decrypted index when collected; do it now, on this thread
        del source, load
        gc.collect()
    return data
