from __future__ import annotations

import shutil
from pathlib import Path

import random
import subprocess

import httpx
import typer
from rich.console import Console

from .config import load_config, ROOT
from . import db

app = typer.Typer(no_args_is_help=True, add_completion=False)
console = Console()


@app.command()
def init_db() -> None:
    """Create/upgrade the SQLite catalog schema."""
    db.init_schema()
    console.print(f"[green]schema ready[/] at {db.DB_PATH}")


@app.command("discover-taxonomy")
def discover_taxonomy(
    limit: int = typer.Option(None, help="Cluster at most N reels (pilot runs)"),
) -> None:
    """Cluster embeddings and propose a category taxonomy via Gemini."""
    from .taxonomy.discover import run_discovery
    run_discovery(limit)


@app.command("approve-taxonomy")
def approve_taxonomy(
    file: Path = typer.Option(None, help="Proposal JSON (default: data/taxonomy_proposal.json)"),
) -> None:
    """Import a taxonomy proposal into approved categories."""
    import json
    from .config import ROOT
    from .taxonomy.discover import PROPOSAL_PATH
    src = file or PROPOSAL_PATH
    if not src.exists():
        console.print(f"[red]no proposal at {src} — run discover-taxonomy first[/]")
        raise typer.Exit(1)
    payload = json.loads(src.read_text(encoding="utf-8"))
    db.init_schema()
    n = 0
    with db.closing_conn() as conn:
        for c in payload.get("categories", []):
            conn.execute(
                "INSERT OR IGNORE INTO categories(name, path, description, source, active)"
                " VALUES(?,?,?,?,1)",
                (c["name"], c["path"], c.get("description", ""), "user"))
            n += 1
        if payload.get("noise_count"):
            conn.execute(
                "INSERT OR IGNORE INTO categories(name, path, description, source, active)"
                " VALUES('Misc','Misc','Unclassifiable / mixed reels','user',1)")
    console.print(f"[green]{n} category path(s) approved + Misc bucket[/]")


@app.command()
def classify(
    limit: int = typer.Option(None, help="Classify at most N reels"),
) -> None:
    """Vote-classify enriched reels against the approved taxonomy."""
    from .classify.engine import run_classify
    run_classify(limit)


@app.command("eval-report")
def eval_report_cmd() -> None:
    """Accuracy metrics over hand-labeled reels."""
    from .eval.report import eval_report
    eval_report()


@app.command()
def signals(
    limit: int = typer.Option(None, help="Process at most N reels"),
) -> None:
    """Run OCR + build CLIP embeddings for enriched reels."""
    from .signals.embeddings import run_signals
    run_signals(limit)


@app.command()
def enrich(
    tier: str = typer.Option("0", help="0 = anonymous only, 01 = anonymous then dummy-cookies"),
    limit: int = typer.Option(None, help="Process at most N reels (dry-runs)"),
    retry_failed: bool = typer.Option(False, help="Retry reels stuck in review queue"),
) -> None:
    """Fetch caption/thumbnail for pending reels (throttled, resumable)."""
    from .enrich.fetcher import run_enrichment
    tiers = sorted(set(int(c) for c in tier if c.isdigit()))
    if not tiers:
        raise typer.BadParameter("tier")
    run_enrichment(tiers, limit, retry_failed)


@app.command()
def ingest(
    path: Path = typer.Argument(None, help="Export ZIP or unzipped folder (default: newest in imports/)"),
) -> None:
    """Parse an Instagram export's saved posts into the catalog."""
    from .ingest.export_parser import cmd_ingest
    cmd_ingest(path)


def _process_is_sweep(pid: int) -> bool:
    """True only if a live process with this PID is actually an app sweep.

    Protects against PID reuse after a reboot: a recycled PID belonging to
    any unrelated program means the lock is stale and must be taken over.
    """
    try:
        import json
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'"
             " -ErrorAction Stop).CommandLine"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        cmd = (out.stdout or "").strip()
        return bool(cmd) and "app sweep" in cmd and "python" in cmd.lower()
    except Exception:
        return False


def _acquire_sweep_lock() -> int:
    """Returns 0 if lock acquired (writes our PID), else PID of live owner."""
    import ctypes
    import os
    lock = ROOT / ".tmp" / "sweep.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists():
        try:
            pid = int(lock.read_text().strip() or 0)
        except ValueError:
            pid = 0
        if pid and pid != os.getpid():
            alive = bool(ctypes.windll.kernel32.OpenProcess(1, False, pid))
            if alive and _process_is_sweep(pid):
                return pid
            console.print(f"[dim]stale sweep lock (pid {pid} "
                          f"{'dead' if not alive else 'not a sweep'}) — taking over[/]")
        elif pid == os.getpid():
            pass  # our own leftover; overwrite below
    lock.write_text(str(os.getpid()))
    return 0


def _release_sweep_lock() -> None:
    (ROOT / ".tmp" / "sweep.lock").unlink(missing_ok=True)


@app.command()
def sweep(
    max_cycles: int = typer.Option(None, help="Safety cap on loop iterations"),
) -> None:
    """Full pipeline loop: enrich -> signals -> classify -> force-place.

    Quota-aware: sleeps until midnight when the daily Gemini cap is hit.
    Single-instance guarded + fully resumable - safe to stop/restart anytime.
    """
    import datetime as dt
    import json as _json
    import time as _time

    from .classify.engine import force_place_review, run_classify, quota_left
    from .enrich.fetcher import run_enrichment
    from .signals.embeddings import run_signals
    from .taxonomy.manager import run_merge_engine

    cfg = load_config()
    notify_cfg = getattr(cfg, "notify", None)
    owner = _acquire_sweep_lock()
    if owner:
        console.print(f"[yellow]sweep already running (pid {owner}) — exiting[/]")
        return

    cycle = 0
    try:
        while True:
            cycle += 1
            console.print(f"[bold cyan]===== sweep cycle {cycle} "
                          f"({dt.datetime.now():%H:%M:%S}) =====[/]")
            classified_at_start = _classified_today()
            t_cycle = dt.datetime.now()
            last_notify = {"at": dt.datetime.now(), "count": classified_at_start}
            if notify_cfg and notify_cfg.enabled and cycle == 1:
                from .notify import sweep_start
                sweep_start(min(notify_cfg.daily_target_reels,
                                max(1, quota_left() // 2)))
            try:
                run_enrichment([0], None, False)          # new pendings (anonymous)
                run_enrichment([1], None, True)           # walled retries via cookies
                run_signals()                              # OCR + embeddings
                from .classify.video_pass import (purge_keyframes_for_finals,
                                                  run_deep_stage, tmp_janitor)
                cleaned = tmp_janitor()                    # crash-hygiene
                if cleaned:
                    console.print(f"[dim]janitor: removed {cleaned} stale tmp dir(s)[/]")
                run_deep_stage()                           # keyframes+transcript (150/day)
                run_classify()                             # voting classification
                force_place_review()                       # nothing left unchecked
                purge_keyframes_for_finals()               # storage rule
                run_merge_engine(auto_apply=True)
            except Exception as e:
                console.print(f"[red]cycle error: {e.__class__.__name__}: "
                              f"{str(e)[:150]}[/]")
                if notify_cfg and notify_cfg.enabled:
                    from .notify import sweep_error
                    sweep_error(f"{e.__class__.__name__}: {str(e)[:100]}")

            counts = one_shot_counts()
            console.print(f"[cyan]status:[/] {counts}")
            with db.closing_conn() as conn:
                conn.execute("INSERT INTO runs(kind) VALUES('sweep_cycle')")
                rid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                conn.execute("UPDATE runs SET finished_at=datetime('now'), stats_json=?"
                             " WHERE id=?", (_json.dumps(counts), rid))

            done = counts["pending"] == 0 and counts["enriched"] == 0 \
                and counts["walled"] == 0
            if done:
                if notify_cfg and notify_cfg.enabled:
                    from .notify import all_done
                    all_done()
                console.print("[bold green]SWEEP COMPLETE — all reels categorized.[/]")
                break
            if max_cycles and cycle >= max_cycles:
                break

            done_today = _classified_today()
            ql = quota_left()
            if ql <= 0:
                if notify_cfg and notify_cfg.enabled:
                    from .notify import day_done
                    day_done("Resumes automatically ~00:07.")
                now = dt.datetime.now()
                midnight = (now + dt.timedelta(days=1)).replace(hour=0, minute=7,
                                                                second=0)
                wait_s = int((midnight - now).total_seconds()) + random.randint(0, 600)
                console.print(f"[yellow]quota exhausted — sleeping "
                              f"{wait_s // 3600}h{(wait_s % 3600) // 60}m[/]")
                _time.sleep(wait_s)
            else:
                # progress toast: live rate -> ETA toward today's target
                if notify_cfg and notify_cfg.enabled:
                    elapsed_h = (dt.datetime.now() - t_cycle).total_seconds() / 3600.0
                    made = max(0, done_today - classified_at_start)
                    rate = made / elapsed_h if elapsed_h > 0.05 else None
                    remaining_reels = max(1, min(
                        notify_cfg.daily_target_reels - done_today, ql // 3))
                    eta = (remaining_reels / rate) if rate else None
                    since = (dt.datetime.now() - last_notify["at"]).total_seconds() / 60.0
                    if since >= notify_cfg.update_minutes or (
                            made != last_notify["count"] and since > 2):
                        from .notify import sweep_progress
                        sweep_progress(done_today,
                                       notify_cfg.daily_target_reels, ql, eta)
                        last_notify.update(at=dt.datetime.now(), count=done_today)
                _time.sleep(90)
    finally:
        _release_sweep_lock()


def _classified_today() -> int:
    return db.one_shot(
        "SELECT count(DISTINCT reel_id) c FROM classifications"
        " WHERE date(created_at)=date('now')")["c"]


def one_shot_counts() -> dict:
    rows = db.all("SELECT status, count(*) c FROM reels GROUP BY status")
    d = {r["status"]: r["c"] for r in rows}
    walled = db.one_shot(
        "SELECT count(*) c FROM review_queue WHERE status='open'"
        " AND reason IN ('login_walled','fetch_failed')")["c"]
    return {
        "pending": d.get("pending", 0),
        "enriched": d.get("enriched", 0),
        "final": d.get("final", 0),
        "review": d.get("needs_review", 0),
        "unavailable": d.get("unavailable", 0),
        "walled": walled,
    }


@app.command()
def doctor() -> None:
    """Verify the full environment (imports, ffmpeg, caches, DB, keys)."""
    from .doctor import main as doctor_main
    doctor_main()


@app.command("ingest-cookies")
def ingest_cookies(
    path: Path = typer.Argument(..., help="Path to Netscape cookies.txt exported from the dummy account"),
) -> None:
    """Validate dummy-account cookies and install them for Tier-1 fetching."""
    src = path.expanduser().resolve()
    if not src.exists():
        console.print(f"[red]file not found: {src}[/]")
        raise typer.Exit(1)

    text = src.read_text(encoding="utf-8", errors="replace")
    if not text.lstrip().startswith("# Netscape"):
        console.print("[red]not a Netscape cookies file (first line must start with '# Netscape')[/]")
        raise typer.Exit(1)
    if "sessionid" not in text or "instagram.com" not in text:
        console.print("[red]missing instagram.com sessionid — export while logged into the dummy account on an instagram.com tab[/]")
        raise typer.Exit(1)

    # live validation: /accounts/edit/ returns 200 when authed, 302 -> login when not
    jar = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7 and ".instagram.com" in parts[0] or (len(parts) >= 7 and parts[0] == ".instagram.com"):
            jar.setdefault(parts[5], parts[6])
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://www.instagram.com/",
    }
    verdict = "[yellow]could not verify live (network?) — installed anyway[/]"
    try:
        with httpx.Client(follow_redirects=False, timeout=20, headers=headers) as client:
            resp = client.get("https://www.instagram.com/accounts/edit/", cookies=jar)
            if resp.status_code == 200:
                verdict = "[bold green]LIVE VALIDATION PASSED — session authenticated[/]"
            elif resp.status_code in (301, 302, 303, 307):
                verdict = "[red]LIVE VALIDATION FAILED — session redirects to login (expired?)[/]"
                console.print(verdict)
                raise typer.Exit(2)
            else:
                verdict = f"[yellow]unexpected status {resp.status_code} — installed anyway[/]"
    except httpx.HTTPError as e:
        console.print(f"[dim]network check skipped: {e.__class__.__name__}[/]")

    dest = ROOT / "config" / "cookies.txt"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    db.init_schema()  # ensure quota table exists for tier-1 accounting
    console.print(f"{verdict}")
    console.print(f"[green]installed[/] -> {dest}")


@app.command()
def serve() -> None:
    """Start the local web UI."""
    cfg = load_config()
    import uvicorn
    uvicorn.run("app.web.main:app", host=cfg.web.host, port=cfg.web.port, reload=False)


if __name__ == "__main__":
    app()
