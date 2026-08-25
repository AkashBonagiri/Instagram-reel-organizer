# Security & Privacy Model

Read this before running the tool, and definitely before changing network
settings.

## Where YOUR secrets and data live (never committed)

| File / folder | Contents | Why it must never be published |
|---|---|---|
| `.env` | Your Gemini API keys, optional dashboard token | Keys = your free-tier quota; anyone with them spends it |
| `config/cookies.txt` | Instagram **session cookies** of the account used for Tier-1 fetching | Full account access equivalent to a password |
| `imports/` | Your official Instagram data export | Contains your entire saved-content history |
| `data/` | Catalog DB, embeddings, taxonomy choices | Personal browsing profile |
| `media/`, `derived/`, `logs/` | Thumbnails, keyframes, transcripts, OCR text, run logs | Personal content snapshots |

All of the above are covered by `.gitignore`. Verify any time:

```
git status --ignored
python scripts/publish_check.py
```

## Network posture

- The web dashboard binds to **127.0.0.1 only** by default. Nothing is
  reachable from your LAN or the internet.
- Outbound connections go to: `instagram.com` (public reel pages), the
  Gemini API over HTTPS, and Hugging Face (model downloads on first run).
- If you set `web.host` to anything other than `127.0.0.1`, **set a
  `DASH_TOKEN` in `.env` first** — otherwise anyone on that network can view
  and modify your catalog.

## Threat model assumptions

- Your laptop user account is trusted. Anyone who can read your disk can
  read `cookies.txt` and `.env` — same as any credential store.
- Captions/transcripts from public reels are untrusted text. They are passed
  to the Gemini classifier inside a schema-constrained prompt whose output
  can only select categories from *your* taxonomy — no code execution path
  exists from reel content.

## Prompt-injection note

Reel captions are public text and may contain adversarial instructions.
Impact is bounded to classification mistakes (wrong category/tag); the
classifier cannot take actions beyond choosing taxonomy paths.

## Reporting

Found a vulnerability? Open a private security advisory via GitHub
("Report a vulnerability") rather than a public issue.
