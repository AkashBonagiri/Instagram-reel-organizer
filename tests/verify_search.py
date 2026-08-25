from app.signals.embeddings import VectorStore, embed_texts
from app import db

store = VectorStore()
queries = ["dog puppy cute pet", "mountain trek himalaya", "technology robot engineering"]
with db.closing_conn() as conn:
    for q in queries:
        qv = embed_texts([q])[0]
        hits = store.search_txt(qv, top_k=3)
        out = []
        for rid, score in hits:
            r = conn.execute("SELECT shortcode, substr(caption,1,40) c FROM reels WHERE id=?",
                             (rid,)).fetchone()
            out.append(f"{score:.2f} {r['shortcode'][:10]} {str(r['c']).replace(chr(10), ' ')}")
        print(f"\nQ: {q}")
        for o in out:
            print("  ", o)
n = conn.execute if False else None
