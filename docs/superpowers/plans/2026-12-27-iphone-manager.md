# Canny Phone Manager Implementation Plan

**Goal:** A Windows/Mac desktop app for iPhone overview, backup/restore, reading backups, photos, apps and files.

**Architecture:** GUI-free core modules (backup reading, export, device access) with a thin PySide6 window. Device calls are asyncio, run on one background thread, and report back through Qt signals.

**Tech Stack:** Python 3.11+, pymobiledevice3, iphone_backup_decrypt, PySide6, pytest, PyInstaller.

**Spec:** `docs/superpowers/specs/2026-12-27-iphone-manager-design.md`

**Execution:** native, in the building session, as the owner asked to go straight to the build.

## Global Constraints
- GPL-3.0-or-later. Everything under `phone-manager/`, plus one CI workflow.
- No network calls of our own, no accounts, no telemetry.
- Backups opened read-only; decrypted copies live in a temporary folder deleted after reading.
- Restore, app removal and turning on encryption each need explicit confirmation.

## Review Focus
1. Wrong or missing backup password: clear message, never a silent no-op.
2. Copy interrupted or name already taken: no half-written file under the final name, nothing overwritten.
3. Unfinished backup: marked as such and not restorable.
4. A missing or changed database: the other sections still load, with a warning.
5. Hostile text in messages (HTML, spreadsheet formulas): shown literally in PDF and CSV.

## Tasks (each: failing tests, code, passing tests, commit)
- [x] **1. Backup reading.** `backups.py`: `list_backups(folder) -> list[BackupInfo]`, `read_backup(path, password=None) -> BackupData`, `WrongPassword`, `BackupError`. `decoders.py`: `attributed_body_text(blob)`, `note_text(gz_blob)`. Tests use generated plain and encrypted backups.
- [x] **2. Export.** `export.py`: `write_csv(path, headers, rows)`, `write_pdf(path, title, headers, rows)`.
- [x] **3. Device access.** `device.py`: `list_devices`, `overview`, `make_backup`, `restore_backup`, `list_photos`, `copy_photos`, `photo_preview`, `list_apps`, `remove_app`, `list_documents`, `download_documents`, `upload_documents`, `friendly_error`. Tests use fake services.
- [x] **4. Window.** `ui/`: device list plus Overview, Backups, Messages & data, Photos, Apps & files. Offscreen tests and screenshots.
- [x] **5. Packaging.** PyInstaller build for Windows, Apple silicon and Intel Macs in GitHub Actions; README with a real-device checklist.
