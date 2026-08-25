"""Local web UI for browsing/searching/reviewing the reel catalog."""
from __future__ import annotations

import json

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..classify.engine import load_taxonomy
from ..classify.gemini_client import quota_left
from ..config import ROOT, load_config
from ..signals.embeddings import VectorStore, embed_texts
from ..taxonomy import manager as txm
from .. import db

app = FastAPI(title="Reel Organizer")
templates = Jinja2Templates(directory=str(ROOT / "web" / "templates"))
app.mount("/static", StaticFiles(directory=str(ROOT / "web" / "static")), name="static")
app.mount("/thumbs", StaticFiles(directory=str(ROOT / "media" / "thumbs")), name="thumbs")

# Optional dashboard gate: set DASH_TOKEN in .env ONLY if you expose the
# dashboard beyond 127.0.0.1. Unset (default) = no auth, localhost-only.
DASH_TOKEN = load_config().dash_token.strip() if hasattr(load_config(), "dash_token") else ""
_PUBLIC_PREFIXES = ("/static", "/thumbs")


@app.middleware("http")
async def _token_gate(request: Request, call_next):
    if DASH_TOKEN and not request.url.path.startswith(_PUBLIC_PREFIXES):
        supplied = (request.query_params.get("token")
                    or request.headers.get("x-dash-token")
                    or request.cookies.get("dash_token"))
        if supplied != DASH_TOKEN:
            if request.query_params.get("token") is None:
                return HTMLResponse(
                    "<h3>401 — dashboard token required</h3>"
                    "<p>Append <code>?token=YOUR_DASH_TOKEN</code> once; "
                    "it will be remembered via cookie.</p>", status_code=401)
            resp = RedirectResponse(request.url.path, status_code=303)
            resp.set_cookie("dash_token", DASH_TOKEN, max_age=60 * 60 * 24 * 30)
            return resp
    return await call_next(request)


def q(sql: str, args: tuple = ()) -> list[dict]:
    return db.all(sql, args)


def one(sql: str, args: tuple = ()) -> dict | None:
    return db.one_shot(sql, args)


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    stats = {r["status"]: r["c"] for r in q(
        "SELECT status, count(*) c FROM reels GROUP BY status")}
    cats = q(
        "SELECT c.path, c.source, count(rc.reel_id) n FROM categories c"
        " LEFT JOIN reel_categories rc ON rc.category_id=c.id"
        " WHERE c.status='active' GROUP BY c.id ORDER BY n DESC")
    total = sum(stats.values())
    from ..classify.gemini_client import KeyPool, quota_left
    pool = KeyPool()
    key_usage = [{"idx": i + 1, "used": u, "cap": pool.cap}
                 for i, u in enumerate(pool.usage_today())]
    total = sum(stats.values())
    pending_merges = q(
        "SELECT ms.id, k.path keep_path, m.path merge_path, ms.score"
        " FROM merge_suggestions ms JOIN categories k ON k.id=ms.keep_id"
        " JOIN categories m ON m.id=ms.merge_id WHERE ms.status='pending'")
    last_cycle = None
    lc = one("SELECT stats_json, finished_at FROM runs WHERE kind='sweep_cycle'"
             " AND finished_at IS NOT NULL ORDER BY id DESC LIMIT 1")
    if lc:
        try:
            last_cycle = {"stats": json.loads(lc["stats_json"]),
                          "at": lc["finished_at"]}
        except json.JSONDecodeError:
            pass
    return templates.TemplateResponse(request, "dashboard.html", {
        "stats": stats, "total": total, "cats": cats,
        "quota_left": quota_left(),
        "key_usage": key_usage,
        "tier1_today": one("SELECT tier1_calls t FROM quota_log WHERE day=date('now')"),
        "pending_merges": pending_merges,
        "last_cycle": last_cycle,
    })


@app.get("/browse", response_class=HTMLResponse)
def browse(request: Request, q_: str = "", category: str = "", page: int = 1):
    per = 48
    where = ["r.status IN ('enriched','final','needs_review','classified')"]
    args: list = []
    if category:
        where.append("r.id IN (SELECT rc.reel_id FROM reel_categories rc"
                     " JOIN categories c ON c.id=rc.category_id WHERE c.path=?)")
        args.append(category)

    ids_order: list[int] | None = None
    if q_:
        store = VectorStore()
        hits = store.search_txt(embed_texts([q_])[0], top_k=200)
        id_score: dict[int, float] = {}
        for rid, s in hits:
            id_score[rid] = max(s, id_score.get(rid, 0))
        fts = q("SELECT shortcode FROM fts_reels WHERE fts_reels MATCH ? LIMIT 100",
                (_fts_escape(q_),))
        for row in fts:
            r = one("SELECT id FROM reels WHERE shortcode=?", (row["shortcode"],))
            if r:
                id_score.setdefault(r["id"], 0.5)
        ranked = sorted(id_score.items(), key=lambda kv: -kv[1])
        ids_order = [rid for rid, _ in ranked] or [-1]
        placeholders = ",".join("?" * len(ids_order))
        where.append(f"r.id IN ({placeholders})")
        args.extend(ids_order)

    wsql = " AND ".join(where)
    base_from = ("FROM reels r LEFT JOIN categories pc"
                 " ON pc.id=(SELECT category_id FROM reel_categories rc2"
                 "           WHERE rc2.reel_id=r.id ORDER BY is_primary DESC LIMIT 1)")
    total = (q(f"SELECT count(*) c {base_from} WHERE {wsql}", tuple(args)) or [{"c": 0}])[0]["c"]

    if ids_order:
        order_sql = ("CASE " + " ".join(f"WHEN r.id=? THEN {i}"
                                        for i in range(len(ids_order))) + " END")
        sql = (f"SELECT r.*, COALESCE(pc.path,'') AS cat_path {base_from}"
               f" WHERE {wsql} ORDER BY {order_sql} LIMIT ? OFFSET ?")
        args2 = tuple(args) + tuple(ids_order) + (per, max(0, page - 1) * per)
        rows = q(sql, args2)
    else:
        sql = (f"SELECT r.*, COALESCE(pc.path,'') AS cat_path {base_from}"
               f" WHERE {wsql} ORDER BY r.save_date DESC LIMIT ? OFFSET ?")
        rows = q(sql, tuple(args + [per, max(0, page - 1) * per]))

    cats = q("SELECT path FROM categories WHERE status='active' AND active=1 ORDER BY path")
    pages = max(1, -(-total // per))
    return templates.TemplateResponse(request, "browse.html", {
        "rows": rows, "total": total, "page": page, "pages": pages,
        "q": q_, "category": category, "cats": cats,
    })


def _fts_escape(s: str) -> str:
    toks = [t for t in s.replace('"', " ").split() if t][:8]
    return " OR ".join(f'"{t}"' for t in toks) or '""'


@app.get("/reel/{reel_id}", response_class=HTMLResponse)
def reel_detail(request: Request, reel_id: int):
    r = one("SELECT * FROM reels WHERE id=?", (reel_id,))
    if not r:
        raise HTTPException(404)
    assigned = q(
        "SELECT c.id, c.path, rc.is_primary FROM reel_categories rc"
        " JOIN categories c ON c.id=rc.category_id WHERE rc.reel_id=?"
        " ORDER BY rc.is_primary DESC", (reel_id,))
    sigs = {s["kind"]: s for s in q(
        "SELECT * FROM signals WHERE reel_id=?", (reel_id,))}
    votes = q("SELECT * FROM classifications WHERE reel_id=?"
              " ORDER BY id DESC LIMIT 3", (reel_id,))
    taxonomy = load_taxonomy()
    assigned_paths = {a["path"] for a in assigned}
    primary_path = next((a["path"] for a in assigned if a["is_primary"]), None)
    return templates.TemplateResponse(request, "reel.html", {
        "r": r, "assigned": assigned, "sig": sigs, "votes": votes,
        "taxonomy": taxonomy, "assigned_paths": assigned_paths,
        "primary_path": primary_path,
    })


@app.post("/reel/{reel_id}/recategorize")
def recategorize(reel_id: int, paths: list[str] = Form([]), primary: str = Form("")):
    cur = one("SELECT status FROM reels WHERE id=?", (reel_id,))
    if not cur:
        raise HTTPException(404)
    paths = [p for p in paths[:3] if p]
    if not paths and not primary:
        raise HTTPException(400, "no categories selected")
    with db.closing_conn() as conn:
        conn.execute("DELETE FROM reel_categories WHERE reel_id=?", (reel_id,))
        ordered = ([primary] if primary in paths else []) + \
                  [p for p in paths if p != primary]
        old = q("SELECT DISTINCT c.path p FROM reel_categories rc JOIN categories c"
                " ON c.id=rc.category_id WHERE rc.reel_id=?", (reel_id,))
        for i, p in enumerate(ordered):
            cat = one("SELECT id FROM categories WHERE path=?", (p,))
            if cat:
                conn.execute(
                    "INSERT OR IGNORE INTO reel_categories(reel_id, category_id,"
                    " is_primary, assigned_by) VALUES(?,?,?,'user')",
                    (reel_id, cat["id"], 1 if i == 0 else 0))
        first_cat = one(
            "SELECT category_id FROM reel_categories WHERE reel_id=?"
            " ORDER BY is_primary DESC LIMIT 1", (reel_id,))
        conn.execute("UPDATE reels SET status='final', final_category_id=?,"
                     " updated_at=datetime('now') WHERE id=?",
                     (first_cat["category_id"] if first_cat else None, reel_id))
        for o in old:
            if o["p"] not in ordered:
                conn.execute(
                    "INSERT INTO corrections(reel_id, wrong_path, right_path)"
                    " VALUES(?,?,?)", (reel_id, o["p"],
                                       ordered[0] if ordered else "(removed)"))
        conn.execute("UPDATE review_queue SET status='resolved',"
                     " resolved_at=datetime('now') WHERE reel_id=?", (reel_id,))
    return RedirectResponse(f"/reel/{reel_id}", status_code=303)


@app.get("/review", response_class=HTMLResponse)
def review_page(request: Request):
    rows = q(
        "SELECT r.id, r.shortcode, r.caption, r.thumb_path, rq.reason,"
        " cl.category_path AS suggestion, cl.confidence AS conf"
        " FROM review_queue rq JOIN reels r ON r.id=rq.reel_id"
        " LEFT JOIN classifications cl ON cl.reel_id=rq.reel_id"
        " WHERE rq.status='open'"
        " GROUP BY rq.reel_id HAVING cl.id IS NULL OR cl.id=MAX(cl.id)"
        " ORDER BY rq.opened_at LIMIT 60")
    taxonomy = load_taxonomy()
    return templates.TemplateResponse(request, "review.html", {
        "rows": rows, "taxonomy": taxonomy})


@app.post("/review/{reel_id}/dismiss")
def review_dismiss(reel_id: int):
    with db.closing_conn() as conn:
        conn.execute("UPDATE review_queue SET status='dismissed',"
                     " resolved_at=datetime('now') WHERE reel_id=?", (reel_id,))
        conn.execute("UPDATE reels SET status='classified',"
                     " updated_at=datetime('now') WHERE id=? AND status='needs_review'",
                     (reel_id,))
    return RedirectResponse("/review", status_code=303)


# ---------------- taxonomy management ----------------

@app.get("/taxonomy", response_class=HTMLResponse)
def taxonomy_page(request: Request):
    approved = q("SELECT * FROM categories WHERE status='active' ORDER BY path")
    autos = [c for c in approved if c["source"] == "auto"]
    pending_merges = q(
        "SELECT ms.id, k.path keep_path, m.path merge_path, ms.score"
        " FROM merge_suggestions ms JOIN categories k ON k.id=ms.keep_id"
        " JOIN categories m ON m.id=ms.merge_id WHERE ms.status='pending'")
    prop_path = ROOT / "data" / "taxonomy_proposal.json"
    proposal = json.loads(prop_path.read_text(encoding="utf-8")) if prop_path.exists() else None
    parents = sorted({c["path"].split(" > ")[0] for c in approved})
    return templates.TemplateResponse(request, "taxonomy.html", {
        "approved": approved, "autos": autos, "pending_merges": pending_merges,
        "proposal": proposal, "parents": parents})


@app.post("/taxonomy/add")
def taxonomy_add(name: str = Form(...), description: str = Form(""),
                 parent: str = Form("")):
    txm.add_category(name, description, parent_path=parent or None)
    return RedirectResponse("/taxonomy", status_code=303)


@app.post("/taxonomy/rename")
def taxonomy_rename(cat_id: int = Form(...), name: str = Form(...),
                    description: str = Form("")):
    txm.rename_category(cat_id, name, description or None)
    return RedirectResponse("/taxonomy", status_code=303)


@app.post("/taxonomy/retire")
def taxonomy_retire(cat_id: int = Form(...)):
    txm.retire_category(cat_id)
    return RedirectResponse("/taxonomy", status_code=303)


@app.post("/taxonomy/merge/{sid}/apply")
def taxonomy_merge_apply(sid: int):
    txm.apply_merge(sid)
    return RedirectResponse("/taxonomy", status_code=303)


@app.post("/taxonomy/merge/{sid}/dismiss")
def taxonomy_merge_dismiss(sid: int):
    txm.dismiss_merge(sid)
    return RedirectResponse("/taxonomy", status_code=303)


@app.post("/taxonomy/approve-proposal")
def taxonomy_approve_proposal():
    prop_path = ROOT / "data" / "taxonomy_proposal.json"
    payload = json.loads(prop_path.read_text(encoding="utf-8"))
    from ..classify.engine import ensure_category
    for c in payload.get("categories", []):
        ensure_category(c["name"], c.get("description", ""), source="user")
    return RedirectResponse("/taxonomy", status_code=303)
