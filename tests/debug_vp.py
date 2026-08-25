import traceback

from app import db
from app.classify import video_pass as vp
from app.config import load_config, DIR_TMP
from pathlib import Path

with db.closing_conn() as conn:
    row = conn.execute(
        "SELECT r.id, r.shortcode, r.url FROM reels r JOIN review_queue q"
        " ON q.reel_id=r.id WHERE q.status='open' LIMIT 1").fetchone()
reel = dict(row)
print("debug on:", reel["shortcode"])

sc = reel["shortcode"]
work = DIR_TMP / sc
work.mkdir(parents=True, exist_ok=True)
try:
    import yt_dlp
    ydl_opts = {
        "outtmpl": str(work / "%(id)s.%(ext)s"),
        "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720]/b",
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "retries": 1, "socket_timeout": 30,
    }
    ck = load_config().tier1.cookies_path
    if ck.exists():
        ydl_opts["cookiefile"] = str(ck)
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(reel["url"], download=True)
        print("info id:", info.get("id") if isinstance(info, dict) else None)
        fn = ydl.prepare_filename(info)
        print("prepare_filename:", fn)
        cand = list(work.glob("*.mp4")) + list(work.glob("*.*"))
        print("files:", [p.name for p in work.iterdir()])
except Exception:
    traceback.print_exc()
finally:
    import shutil
    shutil.rmtree(work, ignore_errors=True)
