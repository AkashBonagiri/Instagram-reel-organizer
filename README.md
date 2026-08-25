# 📚 instagram-saved-reel-organizer

Turn your Instagram **saved reels** into a searchable, auto-categorized,
locally-hosted library — with AI that actually *watches and listens* to each
reel before deciding where it belongs.

![status](https://img.shields.io/badge/status-active-green) ![python](https://img.shields.io/badge/python-3.12%20|%203.14-blue) ![license](https://img.shields.io/badge/license-MIT-lightgrey)

## ✨ What it does

| Capability | How |
|---|---|
| **Official-export ingestion** | You request Instagram's own data export; the tool parses your saved-reel URLs (no password scraping of your account) |
| **3-tier polite fetching** | Anonymous public-page reads → optional dummy-account cookie fallback → everything else marked unavailable. Daily caps + jittered delays |
| **Deep audio-visual understanding** | For every reel: 6 keyframes + on-screen OCR + Whisper speech transcript (videos are transient — deleted immediately after processing) |
| **AI classification** | Gemini (free tier) votes 3× per reel across a taxonomy it helps grow: multi-category assignments (up to 3), confidence scores, written rationales |
| **Living taxonomy** | Clusters discovered from *your* library; new categories auto-created when nothing fits; near-duplicate categories auto-merged / suggested for merge |
| **Local web app** | Browse grid, semantic + keyword search, review queue for uncertain reels, one-click recategorize, per-key quota dashboards |
| **Hands-off operation** | Windows Task Scheduler templates, crash-safe resume (survives power loss), desktop toast notifications with live progress bars |

> ⚠️ **Disclaimers**
> - Automated fetching touches Instagram in ways its ToS frowns upon. This
>   tool is for **personal archival use at gentle speeds**. Use a secondary
>   account for cookie-based fallbacks and understand the risk is yours.
> - Pooling multiple free-tier Gemini keys may violate the spirit of Google's
>   free tier. The pool works with a single key just as well.
> - Reels belong to their creators. Keep this personal.

## 🏗️ Architecture

```
IG export ZIP ──► ingest ──► enrich (T0 anon ─► T1 cookies ─► skip)
                                  │
                    signals: OCR + CLIP embeddings
                                  │
                       DEEP: keyframes + Whisper transcript
                        (transient MP4, deleted after)
                                  │
              classify: 3-vote Gemini w/ key-pool rotation
               • multi-category • auto-new-categories
               • confidence gate → human review queue
                                  │
        FastAPI dashboard: browse · search · review · taxonomy editor
```

## 🚀 Quick start

### Prerequisites
- Windows 10/11 (macOS/Linux work with minor path tweaks)
- Python **3.12+** (`winget install Python.Python.3.12`)
- [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) static build (for frame extraction)
- A free **Gemini API key** → https://aistudio.google.com/apikey
- Your Instagram data export (step 1 below)

### 1 · Get your saved-reels list from Instagram
Profile ☰ → **Accounts Center** → *Your information and permissions* →
**Export your information** → Create export → *Export to device* →
select **Saved** → format **JSON** → range **All time**.
Download link arrives by email (link expires ~4 days).

### 2 · Install
```powershell
git clone https://github.com/YOU/instagram-saved-reel-organizer.git
cd instagram-saved-reel-organizer
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env       # then paste your GEMINI_API_KEYS
copy config.yaml.example config.yaml   # adjust ffmpeg_bin path
```

### 3 · Drop your export & run the pipeline
```powershell
# put the export ZIP/folder into imports\ then:
powershell -File run.ps1 -m app ingest          # parse URLs (+captions)
powershell -File run.ps1 -m app enrich          # fetch thumbnails/captions
powershell -File run.ps1 -m app signals         # OCR + embeddings
powershell -File run.ps1 -m app discover-taxonomy
powershell -File run.ps1 -m app approve-taxonomy # or approve in web UI
powershell -File run.ps1 -m app classify        # daily, quota-aware
powershell -File run.ps1 -m app serve           # http://127.0.0.1:8321
```
Everything is **resumable** — stop/reboot anytime and re-run the same command.

### 4 · Optional: dummy-account cookies (unlocks login-walled reels)
Log into any secondary Instagram account in your browser → install the
extension ["Get cookies.txt LOCALLY"](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc)
→ while on instagram.com, export **Netscape** format → then:

```powershell
powershell -File run.ps1 -m app ingest-cookies C:\path\to\cookies.txt
```

### 5 · Optional: full automation
Register the included scheduled tasks (nightly sweep + dashboard-at-logon):

```powershell
# see docs in SECURITY.md / config.yaml.example for the exact commands
```

## 🔧 Key configuration (`config.yaml`)

| Block | Meaning |
|---|---|
| `tier0/tier1` | Fetch politeness: delays + daily caps |
| `deep` | Videos-per-day budget for keyframe/transcript extraction |
| `classify` | Model, votes, confidence threshold, per-key daily cap |
| `notify` | Toast progress-bar notifications |
| `web` | Bind host/port (**keep localhost unless you set DASH_TOKEN**) |

## 🔐 Security & privacy

See [SECURITY.md](SECURITY.md). TL;DR: secrets live only in `.env` +
`config/cookies.txt`, both gitignored; dashboard is localhost-only by
default; reel content never executes anything.

## 🧯 Troubleshooting

| Symptom | Fix |
|---|---|
| `429 RESOURCE_EXHAUSTED` storms | Normal at day's end — sweep sleeps till midnight automatically |
| Many `WALL` lines during enrich | Expected; install Tier-1 cookies or wait for the daily cookie retry pass |
| Dashboard empty | Run `ingest`/`enrich` first — the UI reflects the catalog, not live IG |
| doctor fails on ffmpeg | Point `runtime.ffmpeg_bin` in `config.yaml` to your extracted build |

## 📄 License

[MIT](LICENSE) — but you are responsible for how you use it.
