import sqlite3

c = sqlite3.connect(r"D:\ReelOrganizer\data\catalog.db")
c.row_factory = sqlite3.Row
rows = c.execute(
    "SELECT r.shortcode sc, c.category_path p, c.confidence conf, c.rationale rt,"
    " r.caption cap FROM classifications c JOIN reels r ON r.id=c.reel_id"
    " ORDER BY c.id DESC LIMIT 9"
).fetchall()
for x in rows:
    print(f"{x['sc'][:12]:12} -> {x['p']:<32} (conf {x['conf']:.2f}) {x['rt'][:70]}")
    print(f"             cap: {str(x['cap'])[:60].replace(chr(10), ' ')}")
print()
cats = c.execute("SELECT path, count(*) n FROM reels r JOIN categories c"
                 " ON r.final_category_id=c.id WHERE r.status='final'"
                 " GROUP BY path").fetchall()
print("FINAL CATEGORY DISTRIBUTION:")
for x in cats:
    print(f"  {x['path']}: {x['n']}")
