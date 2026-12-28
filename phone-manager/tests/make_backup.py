"""Builds small but genuine iPhone backups, plain or encrypted, for the tests."""

import gzip
import hashlib
import os
import plistlib
import sqlite3
import struct
from datetime import datetime

from Crypto.Cipher import AES
from Crypto.Hash import SHA1, SHA256
from Crypto.Protocol.KDF import PBKDF2

APPLE_NS = 700_000_000 * 10**9  # 2023-03-08 20:26:40 UTC


def varint(n):
    out = b""
    while n > 0x7F:
        out += bytes([n & 0x7F | 0x80])
        n >>= 7
    return out + bytes([n])


def field(number, payload):
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def note_blob(text):
    return gzip.compress(b"\x08\x00" + field(2, field(3, field(2, text.encode()))))


def attributed_body(text):
    raw = text.encode()
    size = bytes([len(raw)]) if len(raw) < 0x80 else b"\x81" + struct.pack("<H", len(raw))
    return (b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00\x84\x84\x08NSObject\x00"
            b"\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+" + size + raw + b"\x86\x84\x02iI\x01\x05")


def _db(path, script, rows):
    conn = sqlite3.connect(path)
    conn.executescript(script)
    for sql, params in rows:
        conn.execute(sql, params)
    conn.commit()
    conn.close()
    data = path.read_bytes()
    path.unlink()
    return data


def sms(tmp):
    return _db(tmp / "s", """
        CREATE TABLE handle(ROWID INTEGER PRIMARY KEY, id TEXT);
        CREATE TABLE chat(ROWID INTEGER PRIMARY KEY, chat_identifier TEXT, display_name TEXT);
        CREATE TABLE message(ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB, handle_id INTEGER,
            date INTEGER, is_from_me INTEGER, service TEXT, associated_message_type INTEGER DEFAULT 0);
        CREATE TABLE chat_message_join(chat_id INTEGER, message_id INTEGER);
        CREATE TABLE attachment(ROWID INTEGER PRIMARY KEY, transfer_name TEXT, filename TEXT);
        CREATE TABLE message_attachment_join(message_id INTEGER, attachment_id INTEGER);
    """, [
        ("INSERT INTO handle VALUES(1,'+447123456789')", ()),
        ("INSERT INTO chat VALUES(1,'+447123456789','')", ()),
        ("INSERT INTO message VALUES(1,'Hello <b>there</b>',NULL,1,?,0,'iMessage',0)", (APPLE_NS,)),
        ("INSERT INTO message VALUES(2,NULL,?,0,?,1,'iMessage',0)", (attributed_body("Café at 3? 👍"), APPLE_NS + 10**9)),
        ("INSERT INTO message VALUES(3,'\ufffc',NULL,1,?,0,'iMessage',0)", (APPLE_NS + 2 * 10**9,)),
        ("INSERT INTO message VALUES(4,'Loved “x”',NULL,1,?,0,'iMessage',2000)", (APPLE_NS + 3 * 10**9,)),
        ("INSERT INTO chat_message_join VALUES(1,1),(1,2),(1,3),(1,4)", ()),
        ("INSERT INTO attachment VALUES(1,'IMG_9.HEIC','~/x/IMG_9.HEIC')", ()),
        ("INSERT INTO message_attachment_join VALUES(3,1)", ()),
    ])


def contacts(tmp):
    return _db(tmp / "c", """
        CREATE TABLE ABPerson(ROWID INTEGER PRIMARY KEY, First TEXT, Last TEXT, Organization TEXT);
        CREATE TABLE ABMultiValue(UID INTEGER PRIMARY KEY, record_id INTEGER, property INTEGER, value TEXT);
    """, [
        ("INSERT INTO ABPerson VALUES(1,'Ada','Byron',NULL),(2,NULL,NULL,'Plumb Co')", ()),
        ("INSERT INTO ABMultiValue VALUES(1,1,3,'07123 456789'),(2,1,4,'ada@example.com'),(3,2,3,'01632 960000')", ()),
    ])


def calls(tmp):
    return _db(tmp / "k", """
        CREATE TABLE ZCALLRECORD(Z_PK INTEGER PRIMARY KEY, ZADDRESS, ZDATE REAL, ZDURATION REAL,
            ZORIGINATED INTEGER, ZANSWERED INTEGER);
    """, [
        ("INSERT INTO ZCALLRECORD VALUES(1,?,700000000,65,0,1)", (b"+447123456789",)),
        ("INSERT INTO ZCALLRECORD VALUES(2,'01632960000',700000100,0,0,0)", ()),
        ("INSERT INTO ZCALLRECORD VALUES(3,NULL,700000200,5,1,0)", ()),
    ])


def notes(tmp):
    return _db(tmp / "n", """
        CREATE TABLE ZICNOTEDATA(Z_PK INTEGER PRIMARY KEY, ZNOTE INTEGER, ZDATA BLOB);
        CREATE TABLE ZICCLOUDSYNCINGOBJECT(Z_PK INTEGER PRIMARY KEY, ZTITLE1 TEXT, ZNOTEDATA INTEGER,
            ZMODIFICATIONDATE1 REAL, ZISPASSWORDPROTECTED INTEGER, ZMARKEDFORDELETION INTEGER);
    """, [
        ("INSERT INTO ZICNOTEDATA VALUES(1,1,?),(2,2,?),(3,3,?)", (note_blob("Shopping\nMilk 🥛"), b"locked", note_blob("gone"))),
        ("INSERT INTO ZICCLOUDSYNCINGOBJECT VALUES(1,'Shopping',1,700000000,0,0),(2,'Secret',2,700000000,1,0),"
         "(3,'gone',3,700000000,0,1)", ()),
    ])


FILES = {
    ("HomeDomain", "Library/SMS/sms.db"): sms,
    ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb"): contacts,
    ("HomeDomain", "Library/CallHistoryDB/CallHistory.storedata"): calls,
    ("AppDomainGroup-group.com.apple.notes", "NoteStore.sqlite"): notes,
}


def _pad_encrypt(data, key):
    n = 16 - len(data) % 16
    return AES.new(key, AES.MODE_CBC, iv=bytes(16)).encrypt(data + bytes([n]) * n)


def _wrap(kek, key):
    return AES.new(kek, AES.MODE_KW).seal(key)


def make_backup(root, udid="00008110-TEST", password=None, skip=(), broken=(), finished=True, name="Ada's iPhone"):
    path = root / udid
    path.mkdir(parents=True)
    class_key, manifest_key = os.urandom(32), os.urandom(32)
    entries = []
    for (domain, rel), build in FILES.items():
        if rel in skip:
            continue
        data = b"not a database" * 10 if rel in broken else build(root)
        file_id = hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()
        meta = {"Size": len(data), "ProtectionClass": 3, "LastModified": 1700000000}
        objects = ["$null", meta]
        if password:
            key = os.urandom(32)
            data = _pad_encrypt(data, key)
            meta["EncryptionKey"] = plistlib.UID(2)
            objects.append({"NS.data": struct.pack("<l", 3) + _wrap(class_key, key)})
        blob = plistlib.dumps({"$top": {"root": plistlib.UID(1)}, "$objects": objects}, fmt=plistlib.FMT_BINARY)
        (path / file_id[:2]).mkdir(exist_ok=True)
        (path / file_id[:2] / file_id).write_bytes(data)
        entries.append(("INSERT INTO Files VALUES(?,?,?,1,?)", (file_id, domain, rel, blob)))
    manifest = _db(root / "m", "CREATE TABLE Files(fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT,"
                               " flags INTEGER, file BLOB);", entries)
    plist = {"IsEncrypted": bool(password)}
    if password:
        def tlv(tag, value):
            value = struct.pack(">L", value) if isinstance(value, int) else value
            return tag + struct.pack(">L", len(value)) + value
        salt, dpsl = os.urandom(20), os.urandom(20)
        kek = PBKDF2(PBKDF2(password.encode(), dpsl, 32, 10, hmac_hash_module=SHA256), salt, 32, 10, hmac_hash_module=SHA1)
        plist["BackupKeyBag"] = b"".join([
            tlv(b"VERS", 5), tlv(b"TYPE", 1), tlv(b"UUID", os.urandom(16)), tlv(b"WRAP", 0), tlv(b"SALT", salt),
            tlv(b"ITER", 10), tlv(b"DPWT", 0), tlv(b"DPIC", 10), tlv(b"DPSL", dpsl),
            tlv(b"UUID", os.urandom(16)), tlv(b"CLAS", 3), tlv(b"WRAP", 2), tlv(b"KTYP", 0),
            tlv(b"WPKY", _wrap(kek, class_key))])
        plist["ManifestKey"] = struct.pack("<l", 3) + _wrap(class_key, manifest_key)
        manifest = _pad_encrypt(manifest, manifest_key)
    (path / "Manifest.db").write_bytes(manifest)
    (path / "Manifest.plist").write_bytes(plistlib.dumps(plist))
    (path / "Info.plist").write_bytes(plistlib.dumps({
        "Device Name": name, "Product Version": "19.2", "Product Type": "iPhone14,5",
        "Last Backup Date": datetime(2026, 12, 1, 9, 30), "Unique Identifier": udid}))
    (path / "Status.plist").write_bytes(plistlib.dumps({"SnapshotState": "finished" if finished else "uploading"}))
    return path
