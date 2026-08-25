import os
import sqlite3

from PIL import Image

c = sqlite3.connect(r"D:\ReelOrganizer\data\catalog.db")
c.row_factory = sqlite3.Row
rows = c.execute(
    "SELECT shortcode, author_username, substr(caption,1,60) cap, audio_title,"
    " thumb_path, fetch_tier_used FROM reels WHERE status='enriched' LIMIT 10"
).fetchall()
for r in rows:
    img_ok = "-"
    if r["thumb_path"]:
        try:
            im = Image.open(r["thumb_path"])
            img_ok = f"{im.format} {im.size[0]}x{im.size[1]}"
        except Exception as e:
            img_ok = "BAD:" + str(e)[:25]
    au = str(r["author_username"])[:15]
    at = str(r["audio_title"])[:24]
    print(f"{r['shortcode'][:14]:14} t{r['fetch_tier_used']} @{au:15} aud={at:24} {img_ok}")
    if r["cap"]:
        print("   cap:", r["cap"].replace("\n", " "))
n = len(os.listdir(r"D:\ReelOrganizer\media\thumbs"))
print(f"\nthumbnails on disk: {n}")
