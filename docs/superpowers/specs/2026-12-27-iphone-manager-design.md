# Canny Phone Manager: design

**Status:** approved in conversation, 2026-12-27.

## Intent
A Windows and Mac desktop app that manages iPhones and iPads in the way iMazing
does, without iTunes. Assumed user (our reading, not confirmed): the owner of
Canny Tech Support, working on customers' phones: rescuing photos and messages,
moving people to new phones.

## Goals (stage one)
Connected devices on the left, and these sections:
- **Overview:** model, iOS version, storage, battery health.
- **Backups:** full backups, encrypted if chosen, to any folder or external
  drive. Restore asks for clear confirmation first.
- **Messages, contacts, call history, notes:** read from a backup, searchable,
  exportable to PDF or CSV.
- **Photos and videos:** browse and copy to the computer, keeping originals.
- **Music** (added at the owner's request): copy songs off the phone into artist and
  album folders. Copy-protected Apple Music downloads are counted, not copied.
  Songs can also be added to a player app that shares its files, such as VLC, but not to
  Apple's Music app: its sync system is private and a mistake could damage a library.
- **Apps and files:** list and remove apps; copy documents in and out where an
  app allows it.

## Non-goals (later stages)
WhatsApp export, scheduled Wi-Fi backups, direct phone-to-phone transfer.

## Anti-goals
- No accounts, uploads or telemetry. Data stays on the computer.
- No passcode bypassing. The phone must be unlocked and trust the computer;
  encrypted backups need their password.
- Never alter an original: photos are copied, backups are opened read-only.

## Constraints
- pymobiledevice3 is GPL-3.0-or-later, so the app is too.
- No iPhone is available in development: device code is tested against fakes
  and needs a real-device check by the owner.

## Approaches
1. **Python desktop app on pymobiledevice3 (chosen).** One language, and the
   library covers every device service needed. Costs a larger download.
2. **Electron over the libimobiledevice tools.** Easier styling, but native
   binaries to build and ship per platform.
3. **Native Swift and C# apps.** Best feel, twice the work.

## Our calls
- Lives in `phone-manager/`, separate from the website.
- PySide6 for the window; PyInstaller for the app bundles.
- Decrypted backup data goes to a private temporary folder, removed on close.
