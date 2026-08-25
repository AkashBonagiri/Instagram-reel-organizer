"""Throttled enrichment fetcher — Tier 0 (anonymous) and Tier 1 (dummy cookies)."""
from __future__ import annotations

import random
import time
from enum import Enum

import httpx
from rich.console import Console
from rich.table import Table

from ..config import load_config, DIR_THUMBS
from .. import db
from .reel_parser import parse_reel_page, is_login_wall

console = Console()

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
BASE_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}


class Outcome(Enum):
    OK = "ok"
    WALL = "wall"
    GONE = "gone"
    ERROR = "error"


def _sleep_jitter(range_s: list[float]) -> None:
    lo, hi = range_s
    time.sleep(random.uniform(lo, hi))


def _load_cookie_jar(path) -> dict[str, str]:
    jar: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            jar.setdefault(parts[5], parts[6])
    return jar


def _mark_review(conn, reel_id: int, reason: str) -> None:
    conn.execute(
        "INSERT INTO review_queue(reel_id, reason) VALUES(?,?) "
        "ON CONFLICT(reel_id) DO UPDATE SET reason=excluded.reason, status='open',"
        " opened_at=datetime('now'), resolved_at=NULL",
        (reel_id, reason))
    conn.execute("UPDATE reels SET status='needs_review', updated_at=datetime('now')"
                 " WHERE id=?", (reel_id,))


def enrich_one(reel: dict, tier: int) -> Outcome:
    """Fetch one reel page + thumbnail; update catalog. Returns outcome.

    Opens its own short-lived DB connections — never holds one across
    network waits (keeps WAL writers cooperating with other processes).
    """
    cfg = load_config()
    shortcode, url = reel["shortcode"], reel["url"]

    headers = dict(BASE_HEADERS)
    cookies = {}
    if tier == 1:
        ck = cfg.tier1.cookies_path
        if not ck.exists():
            raise RuntimeError("Tier-1 requested but no cookies installed")
        cookies = _load_cookie_jar(ck)
        headers["Referer"] = "https://www.instagram.com/"
        headers["X-Requested-With"] = "XMLHttpRequest"

    attempts = cfg.tier0.max_retries
    for attempt in range(1, attempts + 1):
        try:
            with httpx.Client(headers=headers, cookies=cookies, timeout=30,
                              follow_redirects=True) as client:
                resp = client.get(url)
                if resp.status_code == 404:
                    with db.closing_conn() as conn:
                        conn.execute(
                            "UPDATE reels SET status='unavailable', fetch_tier_used=?,"
                            " error_note='404 deleted/private', updated_at=datetime('now')"
                            " WHERE id=?", (tier, reel["id"]))
                    return Outcome.GONE
                if resp.status_code in (429, 500, 502, 503):
                    raise httpx.HTTPError(f"status {resp.status_code}")
                resp.raise_for_status()
                html = resp.text
                if is_login_wall(html, str(resp.url)):
                    return Outcome.WALL
                data = parse_reel_page(html)
                thumb_path = None
                if data.og_image:
                    img = client.get(data.og_image)
                    if img.status_code == 200 and len(img.content) > 2048:
                        DIR_THUMBS.mkdir(parents=True, exist_ok=True)
                        thumb_path = str(DIR_THUMBS / f"{shortcode}.jpg")
                        (DIR_THUMBS / f"{shortcode}.jpg").write_bytes(img.content)

                with db.closing_conn() as conn:
                    conn.execute(
                        "UPDATE reels SET author_username=COALESCE(?,author_username),"
                        " caption=COALESCE(?,caption), audio_title=?, like_count=?,"
                        " thumb_path=?, n_keyframes=CASE WHEN ? IS NULL THEN 0 ELSE 1 END,"
                        " status='enriched', fetch_tier_used=?, error_note=NULL,"
                        " updated_at=datetime('now') WHERE id=?",
                        (data.author_username, data.caption, data.audio_title,
                         data.like_count, thumb_path, thumb_path, tier, reel["id"]))
                    conn.execute("DELETE FROM fts_reels WHERE shortcode=?", (shortcode,))
                    conn.execute(
                        "INSERT INTO fts_reels(shortcode, caption, author_username,"
                        " audio_title, ocr_text, transcript_text) VALUES(?,?,?,?,NULL,NULL)",
                        (shortcode, data.caption or "", data.author_username or "",
                         data.audio_title or ""))
                return Outcome.OK
        except httpx.HTTPError as e:
            if attempt == attempts:
                note = f"{e.__class__.__name__}: {e}"[:200]
                with db.closing_conn() as conn:
                    conn.execute(
                        "UPDATE reels SET error_note=?, updated_at=datetime('now')"
                        " WHERE id=?", (note, reel["id"]))
                return Outcome.ERROR
            time.sleep(min(60 * 2 ** attempt, 300))  # backoff between retries
    return Outcome.ERROR


def run_enrichment(tiers: list[int], limit: int | None, retry_failed: bool) -> None:
    cfg = load_config()
    db.init_schema()
    stats = {t: {"ok": 0, "wall": 0, "gone": 0, "error": 0} for t in tiers}

    with db.closing_conn() as conn:
        conn.execute("INSERT INTO runs(kind) VALUES('enrich')")
        run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    for tier in tiers:
        if tier == 1:
            if not cfg.tier1.enabled:
                continue
            used = db.one_shot("SELECT tier1_calls t FROM quota_log WHERE day=date('now')")
            if used and used["t"] >= cfg.tier1.daily_cap:
                console.print("[yellow]tier-1 daily cap reached — skipping[/]")
                continue

        # target selection
        if retry_failed:
            q = ("SELECT r.id, r.shortcode, r.url FROM reels r JOIN review_queue rq"
                 " ON rq.reel_id=r.id WHERE rq.status='open' AND rq.reason IN"
                 " ('login_walled','fetch_failed') AND r.status='needs_review'"
                 " ORDER BY r.save_date")
            args: tuple = ()
        elif tier == 1:
            # new pendings + already-enriched reels missing thumbnails (og:image gap)
            q = ("SELECT id, shortcode, url FROM reels WHERE status='pending'"
                 " UNION SELECT id, shortcode, url FROM reels"
                 " WHERE status='enriched' AND thumb_path IS NULL"
                 " ORDER BY save_date")
            args = ()
        else:
            q = ("SELECT id, shortcode, url FROM reels WHERE status='pending'"
                 " ORDER BY save_date")
            args = ()
        if limit:
            q += " LIMIT ?"
            args = (limit,)
        targets = db.all(q, args)
        console.print(f"[cyan]tier-{tier}: {len(targets)} reel(s) queued[/]")

        delay = cfg.tier1.delay_s if tier == 1 else cfg.tier0.delay_s
        for i, reel in enumerate(targets, 1):
            outcome = enrich_one(reel, tier)
            stats[tier][outcome.value] += 1
            if tier == 1:
                with db.closing_conn() as c2:
                    total = db.bump_quota(c2, "tier1_calls")
                if total >= cfg.tier1.daily_cap:
                    console.print("[yellow]tier-1 daily cap reached mid-run[/]")
                    break
            if outcome == Outcome.OK:
                mark = "[green]OK[/]"
            elif outcome == Outcome.WALL:
                mark = "[yellow]WALL[/]"
                with db.closing_conn() as c2:
                    _mark_review(c2, reel["id"],
                                 "login_walled" if tier == 0 else "fetch_failed")
            elif outcome == Outcome.GONE:
                mark = "[red]GONE[/]"
            else:
                mark = "[red]err[/]"
                if retry_failed:
                    with db.closing_conn() as c2:
                        _mark_review(c2, reel["id"], "fetch_failed")
            console.print(f"  [{i}/{len(targets)}] {reel['shortcode']} {mark}")
            if i < len(targets):
                _sleep_jitter(delay)

    import json as _json
    with db.closing_conn() as conn:
        conn.execute("UPDATE runs SET finished_at=datetime('now'), stats_json=? WHERE id=?",
                     (_json.dumps(stats).replace("'", '"'), run_id))

    t = Table(title="Enrichment summary")
    t.add_column("tier"); t.add_column("ok"); t.add_column("wall"); t.add_column("gone"); t.add_column("error")
    for tier, s in stats.items():
        t.add_row(str(tier), str(s["ok"]), str(s["wall"]), str(s["gone"]), str(s["error"]))
    console.print(t)
