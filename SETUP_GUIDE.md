# 🧭 SETUP GUIDE — Every Keystroke, Zero Assumptions

This guide assumes you have **never opened a terminal**. Follow phases in
order. Each step shows: **what to do → exact input → what success looks
like → what to do if it fails**.

Total time: ~60 min active work + waiting periods (IG export email, first
enrichment run).

---

## Phase A — Install Foundations (15 min)

### A1. Open PowerShell
1. Press the **Windows key**
2. Type: `powershell`
3. Click **Windows PowerShell** (regular, NOT "ISE", NOT admin needed)

✅ Success: a blue/black window with `PS C:\Users\YourName>`

### A2. Install Python 3.12
In that window, paste and press Enter:
```powershell
winget install Python.Python.3.12 --accept-source-agreements --accept-package-agreements
```
⏳ Takes 1–3 min.

✅ Success: ends with something like `Successfully installed`
❌ If "winget not found": install App Installer from Microsoft Store, reopen PowerShell.

### A3. Verify Python
Close PowerShell, open a NEW one, type:
```powershell
py -3.12 --version
```
✅ Success: `Python 3.12.x`

### A4. Download ffmpeg
1. Open browser → https://www.gyan.dev/ffmpeg/builds/
2. Under **release builds**, download **ffmpeg-release-essentials.zip**

### A5. Extract ffmpeg into the project area (we'll create it now)
1. Create folder: `D:\ReelOrganizer` (File Explorer → D: drive → right-click → New → Folder)
2. Inside it, create folder: `runtime`
3. Right-click the downloaded zip → **Extract All…** → choose `D:\ReelOrganizer\runtime`
4. Rename the extracted folder (e.g. `ffmpeg-7.x-essentials_build`) to exactly: `ffmpeg`

✅ Success: `D:\ReelOrganizer\runtime\ffmpeg\bin\ffmpeg.exe` exists

### A6. Install Git
```powershell
winget install Git.Git --accept-source-agreements --accept-package-agreements
```

### A7. Verify git (new PowerShell window)
```powershell
git --version
```
✅ `git version 2.x`

---

## Phase B — Get the Project (5 min)

### B1. Clone it
```powershell
cd D:\
git clone https://github.com/YOUR_USERNAME/instagram-saved-reel-organizer.git ReelOrganizer
cd ReelOrganizer
```
*(Or download ZIP from GitHub → extract → rename folder to `ReelOrganizer`.)*

### B2. Confirm layout
```powershell
dir
```
✅ You should see: `app`, `web`, `tools`, `scripts`, `README.md`, `SETUP_GUIDE.md`, `.env.example`, `config.yaml.example`…

---

## Phase C · Python Environment (10 min)

### C1. Create virtual environment
```powershell
py -3.12 -m venv .venv
```
✅ A `.venv` folder appears.

### C2. Upgrade pip
```powershell
.venv\Scripts\python.exe -m pip install --upgrade pip
```

### C3. Install dependencies (~5–10 min; torch is big)
```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```
✅ Ends with `Successfully installed ...`
❌ Wheel errors on Python 3.14? Use 3.12 as written here.

### C4. Sanity check imports
```powershell
.venv\Scripts\python.exe -c "import torch, fastapi, google.genai; print('OK')"
```
✅ Prints `OK`.

---

## Phase D · Gemini API Keys (10 min per account)

> One key minimum. More keys = bigger daily budget (the app rotates them).

### D1–D6. For EACH Google account you want to use:
1. Browser → https://aistudio.google.com
2. Sign in with the Google account
3. Click **Get API key** (left sidebar) or go to https://aistudio.google.com/apikey
4. Click **Create API key**
5. Choose **Create API key in a new project**
6. Copy the key (starts with `AIza...` or newer `AQ....`) — paste temporarily into Notepad

### D7. Create your .env
In project folder:
```powershell
copy .env.example .env
notepad .env
```

### D8. Edit it so it looks EXACTLY like this (one line, commas, no spaces):
```
GEMINI_API_KEYS=AIzaKeyOne...,AIzaKeyTwo...,AIzaKeyThree...
GEMINI_API_KEY=
DASH_TOKEN=
```
Save (Ctrl+S), close Notepad.

### D9. Verify keys are live
```powershell
powershell -ExecutionPolicy Bypass -File launcher.ps1 -m app doctor
```
✅ Shows: `gemini keys | N loaded · #1:0/250 #2:0/250 …` and `RESULT: PASS`

---

## Phase E · Instagram Export (5 min + waiting)

### E1–E10. On your phone or desktop Instagram:
1. Profile → ☰ menu
2. **Accounts Center**
3. **Your information and permissions**
4. **Export your information**
5. **Create export** → select your Instagram account
6. **Export to device**
7. *Customise information* → tick **Saved** (add others if you want)
8. Format: **JSON** · Date range: **All time**
9. Submit → wait for email (minutes to 48 h)
10. Email → **Download information** → save ZIP

### E11. Place it
Move the ZIP (or unzipped folder) into:
```
D:\ReelOrganizer\imports\
```

### E12. Ingest it
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app ingest
```
✅ Summary table: `new reels inserted: <hundreds>` and `captions from export: ~99%`
❌ "no saved*.json found" → your export missed the Saved category; re-request.

---

## Phase F · Dummy-Account Cookies *(optional but recommended)*

> Unlocks reels Instagram refuses to show logged-out. Uses a SECONDARY account, never your main.

### F1–F8.
1. Chrome → install extension: search store for **Get cookies.txt LOCALLY** (by kairi003) → Add
2. Go to instagram.com → log into the **dummy/secondary** account
3. Scroll/watch for a couple minutes (human warm-up)
4. Click the extension icon (puzzle piece → pin it first)
5. Ensure cookie list shows `sessionid`
6. Click **Export** → format **Netscape** → file downloads
7. Validate + install:
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app ingest-cookies "$env:USERPROFILE\Downloads\www.instagram.com_cookies.txt"
```
✅ Ends with `LIVE VALIDATION PASSED` + `installed -> config\cookies.txt`
8. Delete the loose Downloads copy.

---

## Phase G · First Full Run (30 min active + hours background)

### G1. Health check
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app doctor
```
✅ RESULT: PASS (ffmpeg, DB, keys all green; cookies line green if Phase F done)

### G2. Dry-run enrichment (10 reels only)
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app enrich --tier 01 --limit 10
```
⏳ ~5 min (safety delays). ✅ Summary table with OK/WALL counts; thumbnails appear in `media\thumbs\`.

### G3. Full enrichment (background, resumable)
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app enrich
```
⏳ Hours (≈25 s/reel). Safe to close laptop — rerun same command tomorrow.

### G4. Signals (after enrichment finishes or partially)
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app signals
```

### G5. Propose taxonomy
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app discover-taxonomy
```

### G6. Start dashboard & approve taxonomy
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app serve
```
Browser → http://127.0.0.1:8321/taxonomy → edit names if you like → click **Approve this taxonomy**.

### G7. Pilot classification
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app classify --limit 20
```
Check results at http://127.0.0.1:8321/browse

### G8. Full auto mode (this is the "set and forget" command)
```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -m app sweep
```
Runs forever-ish: enrich→signals→deep→classify→cleanup→merge, sleeping at quota till midnight. **Ctrl+C stops it safely anytime.**

---

## Phase H · Set-and-Forget Automation (10 min)

### H1–H2. Nightly sweep task (18:30, resumes if laptop was off)
```powershell
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"Set-Location '<PROJECT_PATH>'; `$env:PYTHONPATH=(Get-Location).Path; & '.venv\Scripts\python.exe' -m app sweep *> 'logs\sweep.log'`""
$trigger = New-ScheduledTaskTrigger -Daily -At 18:30
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "ReelOrganizerSweep" -Action $action -Trigger $trigger -Settings $settings
```
Replace `<PROJECT_PATH>` with your clone path.

### H3–H5. Dashboard-at-logon task
Same pattern with `-m app serve` and trigger `-AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"`.

Test both: `Start-ScheduledTask -TaskName ReelOrganizerSweep`

---

## Phase I · Living With It

| Popup / situation | Meaning | Your action |
|---|---|---|
| 🟢 Sweep started | Pipeline launched | Keep laptop on |
| 📊 Progress bar %, ETA | Classification running | Nothing |
| 🔴 Day complete | Quota used up | **Laptop can sleep/off** |
| 🎉 Library fully organized | Everything categorized | Celebrate |
| ⚠️ Error toast | One stage hiccuped | Usually self-retries next cycle; check logs |

**Monthly new saves:** request fresh export → drop in `imports\` → re-run ingest → enrich → sweep (incremental).

**Fix categories:** reel page → checkboxes → Save (teaches future runs).

---

## 🧯 Per-phase failure quick-reference

| Phase | Symptom | Fix |
|---|---|---|
| A | winget missing | Microsoft Store → App Installer |
| A | ffmpeg exe missing after extract | You renamed wrong level — ensure `\ffmpeg\bin\ffmpeg.exe` |
| C | pip wheel errors on 3.14 | Recreate venv with `py -3.12` |
| D | doctor: keys FAIL 401 | Key truncated/pasted with spaces — redo .env line exactly |
| D | doctor: keys count = 1 despite 4 | Keys separated by newlines instead of commas — fix line |
| E | Export has no Saved category | Re-request ticking Saved explicitly |
| F | LIVE VALIDATION FAILED | Session expired — relog browser, re-export cookies |
| G | enrich stuck at WALL×N forever | Normal without cookies; add Phase F |
| G | `database is locked` | Wait 30 s; persistent → reboot (clears WAL lock) |
| H | Task never fires | Check Task Scheduler → task → History; confirm StartWhenAvailable ticked |

---

## ✅ Definition of Done

- [ ] `doctor` → PASS with N keys green
- [ ] `ingest` inserted hundreds of reels
- [ ] `enrich` processed library (WALLs acceptable)
- [ ] `signals` completed without errors
- [ ] Taxonomy approved in UI
- [ ] `classify --limit 20` pilot looks correct
- [ ] `sweep` running OR scheduled task registered
- [ ] Test toast appeared
- [ ] Dashboard browsable at localhost:8321

Welcome to your organized reel library. 🎬
