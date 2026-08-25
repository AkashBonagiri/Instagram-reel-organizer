# 📚 instagram-saved-reel-organizer

**Turn your Instagram saved reels into a searchable, auto-categorized, locally-hosted library — where the AI actually *watches and listens* to each reel before deciding where it belongs.**

![python](https://img.shields.io/badge/python-3.12%20%7C%203.14-blue) ![platform](https://img.shields.io/badge/platform-Windows-lightgrey) ![license](https://img.shields.io/badge/license-MIT-lightgrey) ![status](https://img.shields.io/badge/status-active-green)

> 🆕 **Never used a terminal?** Skip the README, open [`SETUP_GUIDE.md`](SETUP_GUIDE.md) — every keystroke is written out for you.

---

## 🎯 Why this exists

Instagram's "Saved" folder is a graveyard: hundreds of reels you meant to revisit, sortable only by the order you saved them. Deleted originals vanish. Search doesn't exist. This project fixes that:

- 📥 Pulls your saved-reel list through Instagram's **official data export** (no password scraping of your account)
- 🖼️ Captures a thumbnail + caption + author for each reel
- 👁️ **Watches** 6 keyframes per reel (vision model), **listens** via speech transcription, reads on-screen text (OCR)
- 🗂️ Categorizes with **3 independent AI votes**, supports multi-category membership, invents new categories when your collection demands them, and merges lookalike categories
- 🔍 Gives you semantic search ("funny dog cooking"), keyword search, category grids
- 💻 Runs 100% locally — dashboard on `localhost`, your data never leaves your machine except thumbnails/captions sent to Gemini for classification

## ✨ Feature matrix

| Feature | Implementation |
|---|---|
| Official-export ingestion | Parses `saved_posts.json` + collections from Instagram's data export; idempotent, handles both old & new export formats |
| 3-tier polite fetching | T0: anonymous public-page reads → T1: optional dummy-account cookie fallback → unavailable/dead marked forever |
| Deep AV signals | Transient yt-dlp download → ffmpeg keyframes → faster-whisper transcript → RapidOCR overlay text → MP4 deleted instantly |
| Visual embeddings | CLIP (ViT-B-32) over keyframes for clustering + semantic search |
| Key-pool voting classifier | N Gemini keys × soft daily budgets, instant 429 rotation, self-consistency voting, schema-constrained taxonomy output |
| Living taxonomy | Clustering proposes categories → you approve → classifier auto-creates missing ones → similarity engine auto-merges ≥0.90 / suggests 0.75–0.89 |
| Multi-category reels | Junction table; primary + secondaries; checkbox editor in UI |
| Human-in-the-loop | Split-vote/low-confidence reels queue up; one-click confirm writes few-shot examples that improve future runs |
| Crash-safe resume | Per-reel state machine in SQLite WAL; survives power loss, reboots, PID recycling |
| Desktop notifications | Windows toasts with live progress bar: started → % → ETA → "laptop can sleep now" |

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

**Stage details**

1. **ingest** — unzips/reads the export, extracts shortcode/URL/save-date/collection (+captions when present), upserts into SQLite.
2. **enrich** — fetches each public reel page like a logged-out browser: caption, author, audio title, `og:image` thumbnail. Jittered 20–35 s delays; login-walls escalate to Tier-1.
3. **signals** — RapidOCR text from images, CLIP embeddings (images + caption text) stored as numpy matrices powering search/clustering.
4. **deep** — downloads each reel transiently (150/day politeness cap), samples 6 evenly-spaced frames, transcribes audio locally, then deletes the video file. Resumable via flag.
5. **classify** — builds a multi-signal prompt (frames + transcript + caption + OCR + author + audio title), gets JSON-constrained votes, majority-rules primaries + secondary categories, force-places stragglers using vote history.
6. **web** — FastAPI + HTMX-style server-rendered pages, FTS5 keyword index blended with cosine-similarity semantic search.

## ⚠️ Honest limitations & risks (read this)

- **Instagram ToS:** automated fetching violates Instagram's Terms of Service even at polite speeds. Users have reported temporary locks for bulk scraping. Mitigations built in (throttles, caps, cookie fallback instead of password automation) but the risk is yours. Use a secondary account for cookies.
- **Deleted reels are gone forever** if they disappear before the enricher reaches them. The export preserves URLs regardless.
- **Quota-stacking ethics:** pooling multiple free-tier Gemini keys works technically but may violate the spirit of Google's free tier. The system functions identically with one key.
- **Reels belong to their creators.** Keep this personal — don't republish content.

## 📦 Requirements

| Requirement | Notes |
|---|---|
| Windows 10/11 | macOS/Linux work with path tweaks (not officially supported) |
| Python 3.12 or 3.14 | `winget install Python.Python.3.12` |
| ffmpeg static build | [gyan.dev essentials](https://www.gyan.dev/ffmpeg/builds/) — point `runtime.ffmpeg_bin` at it |
| ~2 GB disk | CLIP weights (~350 MB) + Whisper model (~460 MB) land in `.cache/` |
| Free Gemini API key(s) | https://aistudio.google.com/apikey |
| Git | `winget install Git.Git` |

## ⚡ Quick start (experienced users)

```powershell
git clone https://github.com/YOU/instagram-saved-reel-organizer.git
cd instagram-saved-reel-organizer
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env                # paste GEMINI_API_KEYS
copy config.yaml.example config.yaml  # adjust ffmpeg_bin
# put your IG export into imports\
powershell -File run.ps1 -m app ingest
powershell -File run.ps1 -m app enrich --limit 10   # sanity check
powershell -File run.ps1 -m app enrich              # full run (resumable)
powershell -File run.ps1 -m app signals
powershell -File run.ps1 -m app discover-taxonomy
powershell -File run.ps1 -m app approve-taxonomy
powershell -File run.ps1 -m app classify --limit 20 # pilot
powershell -File run.ps1 -m app sweep               # full auto mode
powershell -File run.ps1 -m app serve               # http://127.0.0.1:8321
```

🆕 **Want every click spelled out?** Follow [`SETUP_GUIDE.md`](SETUP_GUIDE.md) instead — atomic steps from installing Python to your first categorized reel.

## ⚙️ Configuration reference (`config.yaml`)

| Block | Key | Default | Meaning |
|---|---|---|---|
| `runtime` | `ffmpeg_bin` | *(path)* | Absolute path to ffmpeg.exe |
| `tier0` | `delay_s` | `[20, 35]` | Jittered pause between anonymous page fetches |
| | `max_retries` | `3` | Per-reel fetch attempts before review-queue |
| `tier1` | `enabled` | `true` | Use dummy-cookie fallback |
| | `daily_cap` | `120` | Max cookie-authenticated fetches/day |
| | `delay_s` | `[30, 60]` | Slower, safer pacing |
| `video_pass` | `mode` | `targeted` | `off` / boost-for-hard-reels / all |
| | `n_frames` | `6` | Keyframes sampled per reel |
| | `whisper_model` | `small` | tiny/base/small/medium tradeoff |
| `deep` | `enabled` / `daily_cap` | `true` / `150` | Videos processed per day for ALL reels |
| `notify` | `enabled` / `update_minutes` | `true` / `15` | Toast progress-bar refresh rate |
| | `daily_target_reels` | `330` | Denominator of the progress bar |
| `classify` | `model` | `gemini-flash-lite-latest` | Primary model; falls back automatically |
| | `votes` | `3` | Independent classification passes |
| | `conf_threshold` | `0.75` | Unanimous+confident = auto-final |
| | `per_key_daily_cap` | `250` | Soft budget per API key (rotation) |
| | `daily_cap` | `2000` | Absolute ceiling across pool |
| `web` | `host` / `port` | `127.0.0.1` / `8321` | Keep localhost unless `DASH_TOKEN` set |

### `.env` variables

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEYS` | Comma-separated key pool (recommended) |
| `GEMINI_API_KEY` | Legacy single key (pool fallback) |
| `DASH_TOKEN` | Optional dashboard password for non-localhost use |
| `REEL_ROOT` | Override install location (auto-detected by default) |

## 🧰 CLI reference

```
run.ps1 -m app <command> [options]
```

| Command | Flags | What it does |
|---|---|---|
| `doctor` | — | Verifies python/ffmpeg/caches/DB/keys/cookies |
| `init-db` | — | Creates/upgrades SQLite schema |
| `ingest` | `[path]` | Parse export ZIP/folder → catalog (idempotent) |
| `enrich` | `--tier 0\|01` · `--limit N` · `--retry-failed` | Fetch captions/thumbnails (resumable) |
| `signals` | `--limit N` | OCR + CLIP embeddings for enriched reels |
| `discover-taxonomy` | `--limit N` | Cluster + AI-name proposal → `data/taxonomy_proposal.json` |
| `approve-taxonomy` | `--file path` | Import proposal into active categories |
| `classify` | `--limit N` | Vote-classify enriched reels (quota-aware) |
| `force-place-review*` | *(internal via sweep)* | Finalizes stuck reviews from vote history |
| `sweep` | `--max-cycles N` | Full loop incl. deep stage + notifications |
| `serve` | — | Dashboard at localhost:8321 |
| `eval-report` | — | Accuracy metrics after labeling in UI |
| `ingest-cookies` | `<path>` | Validate + install dummy-account cookies |

## 📅 Operating rhythm

- **Sweep does everything**: enrichment → signals → deep → classify → force-place → purge → merge, then sleeps until midnight quota reset.
- **Notifications tell you when to close the laptop** — the day-done toast means it's safe.
- **New saves later?** Request a fresh IG export anytime → drop into `imports\` → re-run ingest/enrich/sweep. Incremental by design.

## 🤖 Automation recipes

```powershell
# Nightly sweep at 18:30, resumes on boot if missed:
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"Set-Location 'C:\path\to\instagram-saved-reel-organizer'; `$env:PYTHONPATH=(Get-Location).Path; & '.venv\Scripts\python.exe' -m app sweep *> 'logs\sweep.log'`""
$trigger = New-ScheduledTaskTrigger -Daily -At 18:30
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "ReelOrganizerSweep" -Action $action -Trigger $trigger -Settings $settings
```

*(Web-at-logon variant: swap `-m app sweep` for `-m app serve`, trigger `-AtLogOn`.)*

## 🧯 Troubleshooting

| Symptom | Fix |
|---|---|
| `429 RESOURCE_EXHAUSTED` storms | Normal near daily-cap exhaustion — automatic midnight resume |
| Many `WALL` lines during enrich | Instagram demanding login for anonymous views; add dummy cookies (Tier-1) |
| Sweep exits instantly: "stale sweep lock" | Auto-taken-over unless a REAL sweep runs; check Task Manager for python before manual launches |
| Antivirus quarantined `run.ps1`/`launcher.ps1` | Restore + exclude the project folder (AV dislikes script-spawning-scripts) |
| `database is locked` | Another pipeline stage holds a write — wait 30 s; persistent = reboot clears WAL locks |
| Thumbnails missing for some reels | Anonymous view didn't expose og:image; Tier-1 pass backfills them next cycle |
| doctor fails on ffmpeg | Point `runtime.ffmpeg_bin` in config.yaml to extracted `\bin\ffmpeg.exe` |
| Search returns nothing | Run `signals` — semantic index builds there |
| Wrong categories on obvious reels | Add examples via UI recategorize (becomes few-shot guidance), raise `conf_threshold` |
| Python wheel install errors on 3.14 | Use 3.12 venv (all deps verified on both) |

## ❓ FAQ

<details>
<summary><b>Will Instagram ban me?</b></summary>

Possibility exists for any automation. Built-in mitigations: official-export first (zero risk), anonymous reads at human-ish speeds, caps everywhere. Cookie tier carries the risk — use a disposable account.
</details>

<details>
<summary><b>What does it cost?</b></summary>

$0 on free tiers. ~1,000 Gemini calls/day across 4 keys ≈ 330 reels classified daily. Whisper/CLIP/OCR run locally on CPU.
</details>

<details>
<summary><b>Are multiple Google accounts' keys okay?</b></summary>

Technically seamless (independent quotas). Ethically gray vs Google's free-tier intent — your call; single-key works fine.
</details>

<details>
<summary><b>Does my data leave my machine?</b></summary>

Thumbnails/keyframe frames + caption/transcript text go to Gemini for classification. Everything else stays local. No third-party analytics, no telemetry.
</details>

<details>
<summary><b>Private followers-only reels?</b></summary>

Not fetchable anonymously; your dummy account needs to follow that creator. Otherwise stored as URL-only, marked unavailable.
</details>

<details>
<summary><b>Can I change categories after the fact?</b></summary>

Yes — reel detail page has a multi-category checkbox editor; corrections become few-shot guidance for future classifications.
</details>

<details>
<summary><b>Mac or Linux?</b></summary>

Untested but portable: replace paths, skip toast notifications, same commands inside bash.
</details>

<details>
<summary><b>How do I uninstall?</b></summary>

Delete the folder + unregister two scheduled tasks + revoke Gemini keys. Nothing installs system-wide except your own Python/ffmpeg choices.
</details>

## 🔐 Security & privacy

See [SECURITY.md](SECURITY.md). Secrets live only in gitignored `.env` + `config/cookies.txt`; dashboard is localhost-only unless you deliberately expose it with a token; reel content never executes anything.

## 🤝 Contributing

PRs welcome — especially macOS/Linux support, alternative classifiers, and UI polish. Run `python scripts/publish_check.py` before pushing.

## 📄 License

[MIT](LICENSE) — but you're responsible for how you use it.
