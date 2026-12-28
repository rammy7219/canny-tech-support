"""Builds the double-clickable app into dist/. Run it on the system you are building for."""
import sys

import PyInstaller.__main__

from canny_phone import APP_NAME

options = ["run_app.py", "--name", APP_NAME, "--windowed", "--noconfirm", "--clean",
           "--collect-all", "pymobiledevice3", "--collect-all", "iphone_backup_decrypt",
           "--collect-submodules", "pillow_heif", "--recursive-copy-metadata", "pymobiledevice3",
           "--add-data", "LICENSE:."]
if sys.platform == "darwin":
    options += ["--osx-bundle-identifier", "uk.cannytech.phonemanager"]
PyInstaller.__main__.run(options)
