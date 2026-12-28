# Canny Phone Manager

Backs up, browses and manages iPhones and iPads from Windows or Mac. Everything stays on
your computer: no accounts, no uploads.

| Section | What it does |
|---|---|
| Overview | Model, iOS version, storage, battery health |
| Backups | Back up to any folder or drive, encrypted if you like; restore to a phone |
| Messages & data | Read messages, contacts, calls and notes from a backup; search; save as PDF or CSV |
| Photos & videos | Preview and copy originals to the computer |
| Music | Copy songs to the computer, sorted into artist and album folders; add songs to a player app such as VLC |
| Apps & files | List and remove apps; copy documents in and out of apps that share them |

## Install

Download the zip for your computer from the latest **Phone Manager** run on the repository's
Actions tab (you need to be signed in to GitHub), and unzip it.

- **Windows:** install **Apple Devices** from the Microsoft Store first; it contains the driver
  Windows needs to see an iPhone. Then run `Canny Phone Manager.exe`. The app isn't signed, so
  SmartScreen may warn you: choose More info, then Run anyway.
- **Mac:** move the app to Applications and open it. It isn't signed, so the first time go to
  System Settings > Privacy & Security and choose Open Anyway.

## Good to know

- The phone must be unlocked and trust the computer. The app can't get past a passcode.
- A backup password is set on the phone itself and applies to every later backup, including ones
  made by iTunes or Finder. If it is lost, those encrypted backups can't be opened.
- Call history is only in encrypted backups. That is Apple's rule.
- Messages, contacts or notes that live only in iCloud may be missing from a backup, and photos
  kept only in iCloud can't be copied from the phone.
- Music covers songs synced from a computer and iTunes Store purchases stored on the phone. Apple
  Music subscription downloads are copy-protected and can't be copied.
- Music you add plays in the app you choose, not in Apple's Music app, which only takes songs from
  Apple's own software.
- Restoring can replace what is on the phone. Turn off Find My first, and don't restore a backup
  onto a phone with an older iOS version than the backup's.

## First test on a real phone

Development used simulated phones. Try these with a spare phone before using a customer's:

1. Plug in, tap Trust, and check Overview against Settings on the phone.
2. Copy a few photos, including a HEIC, a video and a Live Photo, and open them.
3. Make an encrypted backup. Open it and compare messages, contacts, calls and notes.
4. Unplug during a photo copy, then run it again: it should pick up where it stopped.
5. Copy some music and play it on the computer.
6. Install VLC on the phone, add a folder of songs to it, and play one there.
7. Copy a file into and out of an app such as VLC.
8. Last, on a phone you can afford to wipe: restore a backup.

## Develop

```bash
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m canny_phone
```

`python -m pytest` runs the tests and `python build_app.py` builds the app for the system you are on.

Not included yet: WhatsApp export, scheduled Wi-Fi backups, direct phone-to-phone transfer.

## Licence

GPL-3.0-or-later (see `LICENSE`), because it is built on
[pymobiledevice3](https://github.com/doronz88/pymobiledevice3). Anyone you give the app to is
entitled to its source code. Not affiliated with Apple or iMazing.
