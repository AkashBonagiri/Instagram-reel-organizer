"""Pilot: classify deep-processed reels, then show AV understanding results."""
import json

from rich.console import Console
from rich.table import Table

from app import db
from app.classify.engine import run_classify
from app.config import load_config

console = Console()

cfg = load_config()
with db.closing_conn() as conn:
    n = conn.execute(
        "SELECT count(*) FROM reels WHERE has_video_pass=1 AND status='enriched'"
    ).fetchone()[0]
print(f"deep-processed unclassified reels available: {n}")

if n:
    run_classify(limit=min(6, n))

rows = db.all(
    "SELECT r.shortcode sc, r.caption cap, s.text_content av"
    " FROM signals s JOIN reels r ON r.id=s.reel_id"
    " WHERE s.kind='av_meta' ORDER BY s.rowid DESC LIMIT 6")
t = Table(title="Deep audio-visual understanding (pilot)")
t.add_column("reel", style="cyan", no_wrap=True)
t.add_column("visual seen")
t.add_column("audio heard")
t.add_column("keywords")
for x in rows:
    try:
        av = json.loads(x["av"])
    except Exception:
        continue
    t.add_row(x["sc"][:12],
              (av.get("visual") or "")[:70],
              (av.get("audio") or "")[:55],
              ", ".join((av.get("keywords") or [])[:7]))
console.print(t)
