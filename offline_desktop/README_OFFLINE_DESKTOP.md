# Elicius Energy — Offline Windows USB Desktop Application (`.exe`)

This folder (`offline_desktop/`) is a **100% standalone, internet-free Windows desktop copy** of the Elicius Energy / LEDL Motor Intelligence application. It does **not** touch or modify the existing cloud web application (`backend/`, `frontend/`).

## Key Capabilities
- **Direct Dashboard Launch:** Opens straight into the Dashboard in a native Windows window (no login screen, no user management).
- **100% Offline UART-to-USB Collection (`pyserial`):** Reads newline-delimited meter JSON (`{"dID": "...", "dTS": ..., "v12": ..., "i1": ..., "kw1": ..., ...}`) directly from any Windows `COM` port (`COM3`, `COM4`, etc.). Completely independent of MQTT and internet connectivity.
- **Auto-Registration & PC Clock Fallback:** Automatically registers unseen meter `dID`s on first USB packet and stamps PC UTC time whenever the meter's internal RTC has not synced (`dTS: 0`).
- **Identical Electrical Engine & Reports (Zero AI):**
  - 3P3W standard (`-30°/+30°`) and quadrature (`-90°/+90°`) phasor normalization + Fault Engine.
  - 6 Live KPI cards, Manual Temperature/RPM entry, Power Study Stopwatch (`LEDL0001...`), 6 Trend Charts, Period Summary, deterministic IEC 60034-30-1 Smart ROI Calculator, and 5-sheet Excel (`.xlsx`) + Raw CSV report export.
  - All AI/LLM/OCR features and heavy ML libraries (`openai`, `faiss-cpu`, `torch`, `sentence-transformers`) are completely removed.
- **One-Click `Send to Cloud`:** Local SQLite data is stored in `%LOCALAPPDATA%\EliciusEnergyOffline\elicius_offline.db`. Whenever the Windows laptop later connects to Wi-Fi/internet, click **`Send to Cloud`** in the top navbar to batch-upload all unsynced readings and device profiles to `https://power.eliciusenergy.com`.

---

## How to Build the Windows `.exe`

### Option A — Build on Any Windows 10/11 PC (One Click)
1. Install **Python 3.11+** and **Node.js 20+** on the build machine (end-user field laptops do **not** need Python or Node installed!).
2. Optional: Install **Inno Setup 6** if you want a single-file `Elicius_Energy_Offline_Setup.exe` wizard in addition to the portable `.exe`.
3. Double-click or run:
   ```bat
   cd offline_desktop
   build_windows.bat
   ```
4. Outputs:
   - **Installer Wizard:** `offline_desktop\dist_installer\Elicius_Energy_Offline_Setup.exe`
   - **Portable App Folder:** `offline_desktop\dist\EliciusEnergyOffline\EliciusEnergyOffline.exe`

### Option B — Build Automatically via GitHub Actions (No Local Windows Dev Machine Needed)
Push this branch to GitHub (or trigger **Actions → Build Offline Windows EXE → Run workflow**). GitHub's `windows-latest` runner automatically compiles and uploads:
- `Elicius_Energy_Offline_Setup_Exe` (`Elicius_Energy_Offline_Setup.exe`)
- `EliciusEnergyOffline_Portable_Win64` (`EliciusEnergyOffline_Portable_Win64.zip`)

---

## Field Engineer Usage on Windows
1. Install `Elicius_Energy_Offline_Setup.exe` and open **Elicius Energy Offline Datalogger** from the Desktop shortcut.
2. Plug the UART-to-USB converter from the energy meter into the laptop's USB port.
3. At the top of the Dashboard (**USB-UART Direct Connection** bar):
   - Select the `COM` port (click the refresh icon if just plugged in) and baud rate (default `115200`).
   - Click **Connect USB**.
4. Live cards, charts, Power Studies, Configuration, and Excel/CSV Reports work immediately with **zero internet**.
5. When back online later, click **Send to Cloud** in the top-right navbar (enter your cloud login once; saved thereafter) to sync all offline readings to the cloud server.
