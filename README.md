# PhoneCleaner

A production-quality desktop application built with Python and PySide6 to scan a USB-connected mobile device, categorize all accessible files, and let you manually select and safely delete unwanted files.

## Features
- **USB Device Detection:** Auto-detects Android devices via ADB (`adbutils` + `adb` fallback), displaying model, brand, Android version, battery, and storage stats.
- **Fast On-Device Scanning:** Recursively scans `/sdcard` and external SD cards using `find -printf` / `stat` without pulling files to your PC.
- **Smart Categorization:** Sorts files into Images, Videos, Audio, Documents, Archives, APKs, Large Files (>100 MB), Duplicates (on-device `md5sum` for size-matched candidates), Cache/Temp/Junk, WhatsApp/App Media, and Others.
- **Virtualized Table:** Handles 100k+ files smoothly using `QAbstractTableModel` + `QSortFilterProxyModel`.
- **Safety-First Deletion:**
  - Manual selection only—never auto-deletes.
  - Explicit confirmation dialog with file preview.
  - Typed `"DELETE"` confirmation when deleting >50 files or >1 GB.
  - Optional **Backup to PC** before deleting.
  - **Dry Run** mode to simulate deletion.
  - Blocks critical system paths (`/system`, `/vendor`, `/data/system`, `/sdcard`, etc.).
  - Writes JSON and CSV audit logs to `logs/`.

## Setup & Installation

1. **Install Python 3.10+**
2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
3. **Install Android Platform-Tools (ADB):**
   Download from [Android Developer Platform-Tools](https://developer.android.com/tools/releases/platform-tools) and add the folder containing `adb.exe` to your system `PATH`.

## How to Enable USB Debugging on Android
1. Open **Settings → About Phone**.
2. Tap **Build Number** 7 times until you see *"You are now a developer!"*.
3. Go to **Settings → Developer Options** and enable **USB Debugging**.
4. Connect your phone via USB, unlock the screen, and tap **Allow** on the *"Allow USB debugging?"* prompt.

## Running the App
```bash
cd phonecleaner
python main.py
```

## User Guide
1. **Connect Your Device:** Plug your Android phone into your PC via USB (with USB Debugging enabled) and accept the authorization prompt on your phone.
2. **Detect & Inspect:** PhoneCleaner automatically detects the connected device and displays its model, Android version, battery level, and storage usage.
3. **Scan Storage:** Click **Scan** to index accessible files on `/sdcard` and external SD cards.
4. **Browse & Filter:** Use the category tabs (Images, Videos, Audio, Documents, Archives, APKs, Large Files, Duplicates, Cache/Junk, WhatsApp/App Media, Others) and the search/filter bar to locate unwanted files.
5. **Select Files:** Manually check the files you want to remove. Nothing is ever deleted automatically.
6. **Choose Safety Options:**
   - Enable **Dry Run** to simulate deletion and preview what would be removed without touching any files.
   - Enable **Backup to PC** to copy selected files to your computer before deleting them from the phone.
7. **Delete Safely:** Click **Delete**, review the confirmation dialog, and confirm. For bulk deletions (>50 files or >1 GB), type `DELETE` when prompted. Audit logs (JSON and CSV) are saved in `logs/`.

## Running Tests
```bash
pytest
```

## Building a Standalone `.exe` (PyInstaller)
```bash
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed --name PhoneCleaner ^
  --add-data "config;config" ^
  --add-data "ui/styles;ui/styles" ^
  main.py
```
The executable will be created in `dist/PhoneCleaner.exe`.

## Known Limitations
- **Android Scoped Storage:** `/sdcard/Android/data` and `/sdcard/Android/obb` are restricted on Android 11+ without root or special permissions and are skipped during scanning.
- **iOS Devices:** Without a jailbreak, Apple iOS only exposes the `DCIM` (camera roll) media area over USB (via `libimobiledevice` / `pymobiledevice3`). Full filesystem scanning and arbitrary file deletion are not possible on stock iOS.
