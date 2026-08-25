"""Direct video-pass test on one needs_review reel (transient MP4, deleted after)."""
import sys

from app import db
from app.classify.video_pass import run_video_pass

with db.closing_conn() as conn:
    row = conn.execute(
        "SELECT r.id, r.shortcode, r.url FROM reels r JOIN review_queue q"
        " ON q.reel_id=r.id WHERE q.status='open' LIMIT 1").fetchone()
    if not row:
        print("no open review reels to test on")
        sys.exit(0)
    reel = dict(row)
    print("testing video pass on:", reel["shortcode"])
    extra = run_video_pass(reel)
    if extra:
        print("transcript:", repr((extra.get("transcript_text") or "")[:200]))
        print("ocr extra:", repr((extra.get("ocr_text") or "")[:120]))
    else:
        print("video pass returned None")
import os
leftovers = os.listdir(r"D:\ReelOrganizer\.tmp")
print(".tmp leftovers after cleanup:", leftovers)
