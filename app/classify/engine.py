"""Phase 5 core: multi-category classification with self-consistency voting.

v2: each reel gets 1-3 categories (primary first); if nothing fits, the model
proposes a new category which is created automatically (flagged source='auto').
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
from collections import Counter

from PIL import Image
from rich.console import Console
from rich.table import Table

from ..config import DIR_KEYFRAMES, DIR_THUMBS, load_config
from .. import db
from .gemini_client import call_json, quota_left, GeminiError, QuotaExhausted

console = Console()

SYSTEM = (
    "You are a precise Instagram-reel librarian with full audio-visual "
    "understanding. Assign each reel to 1-3 categories from the provided "
    "taxonomy (most fitting first). Judge by EVERYTHING: what is visibly "
    "happening across all frames, spoken words in the transcript, caption, OCR "
    "overlay text, author handle and audio title. Use secondary categories only "
    "for genuine multi-topic reels. If NOTHING fits reasonably, leave "
    "category_paths empty and propose ONE new category. Always fill "
    "visual_description (what is literally seen), audio_description (what is "
    "heard/spoken), and keywords (5-10 content words a person might search for)."
)


def _reel_images(reel: dict) -> list[Image.Image]:
    """Prefer deep-stage keyframes; fall back to the saved thumbnail."""
    imgs: list[Image.Image] = []
    kf_dir = DIR_KEYFRAMES / reel["shortcode"]
    if kf_dir.exists():
        for p in sorted(kf_dir.glob("kf_*.jpg"))[:6]:
            try:
                imgs.append(Image.open(p).convert("RGB"))
            except Exception:
                continue
    if not imgs:
        thumb = DIR_THUMBS / f"{reel['shortcode']}.jpg"
        if thumb.exists():
            try:
                imgs.append(Image.open(thumb).convert("RGB"))
            except Exception:
                pass
    return imgs


def build_schema(paths: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "category_paths": {
                "type": "array",
                "items": {"type": "string", "enum": paths},
                "minItems": 0, "maxItems": 3,
            },
            "tags": {"type": "array", "items": {"type": "string"}},
            "confidence": {"type": "number"},
            "rationale": {"type": "string"},
            "visual_description": {"type": "string"},
            "audio_description": {"type": "string"},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "new_category": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                },
            },
        },
        "required": ["category_paths", "confidence", "rationale",
                     "visual_description", "audio_description", "keywords"],
    }


def load_taxonomy(include_auto: bool = True) -> list[dict]:
    with db.closing_conn() as conn:
        rows = conn.execute(
            "SELECT id, path, description, source FROM categories"
            " WHERE active=1 AND status='active' ORDER BY path"
        ).fetchall()
    return [dict(r) for r in rows]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()


def ensure_category(name: str, description: str, source: str = "auto") -> dict | None:
    """Create a category if no close match exists. Returns row or None."""
    name = name.strip().strip(">").strip()
    if not name or len(name) > 40:
        return None
    with db.closing_conn() as conn:
        existing = [dict(r) for r in conn.execute(
            "SELECT id, path, description FROM categories WHERE status='active'")]
    target = None
    for e in existing:
        leaf = e["path"].split(">")[-1].strip()
        if _norm(leaf) == _norm(name) or _norm(e["path"]) == _norm(name):
            target = e
            break
        if difflib.SequenceMatcher(None, _norm(leaf), _norm(name)).ratio() >= 0.85:
            target = e
            break
    if target:
        if not target["description"] and description:
            with db.closing_conn() as conn:
                conn.execute("UPDATE categories SET description=? WHERE id=?",
                             (description[:200], target["id"]))
        return target
    with db.closing_conn() as conn:
        conn.execute(
            "INSERT INTO categories(name, path, description, source, active, status)"
            " VALUES(?,?,?,?,1,'active')", (name, name, description[:200], source))
        row = conn.execute("SELECT id, path, description, source FROM categories"
                           " WHERE path=?", (name,)).fetchone()
    console.print(f"[magenta]+ new category created:[/] {name}")
    return dict(row)


def build_prompt(reel: dict, taxonomy: list[dict]) -> list:
    tree_lines = []
    for c in taxonomy:
        d = f" - {c['description']}" if c["description"] else ""
        tree_lines.append(f"- {c['path']}{d}")
    parts: list = ["TAXONOMY (assign 1-3, best first):\n" + "\n".join(tree_lines)]
    sig = []
    if reel.get("author_username"):
        sig.append(f"Author: @{reel['author_username']}")
    if reel.get("caption"):
        sig.append(f"Caption: {reel['caption'][:800]}")
    if reel.get("audio_title"):
        sig.append(f"Audio: {reel['audio_title']}")
    if reel.get("ocr_text"):
        sig.append(f"On-screen text (OCR): {reel['ocr_text'][:600]}")
    if reel.get("transcript_text"):
        sig.append(f"Spoken transcript: {reel['transcript_text'][:900]}")
    parts.append("SIGNALS:\n" + ("\n".join(sig) if sig else "(no text signals)"))
    imgs = _reel_images(reel)
    for im in imgs:
        parts.append(im)
    n_img = len(imgs)
    parts.append(
        "Return JSON: category_paths (1-3 listed paths, most fitting first; empty "
        "only if proposing new_category), tags (2-4 keywords), confidence (0-1), "
        "rationale (one line citing signals), visual_description, "
        f"audio_description, keywords (5-10 searchable content words). "
        f"{n_img} image frame(s) provided"
        + (" - interpret the actual visual content." if n_img > 1 else ".")
        + " new_category ONLY when nothing fits.")
    return parts


def classify_once(reel: dict, taxonomy: list[dict], temperature: float,
                  extra_parts: list | None = None) -> dict | None:
    paths = [c["path"] for c in taxonomy]
    try:
        parts = extra_parts if extra_parts else build_prompt(reel, taxonomy)
        res = call_json(parts, build_schema(paths),
                        temperature=temperature, system=SYSTEM)
    except (QuotaExhausted, GeminiError):
        raise
    chosen = []
    for p in (res.get("category_paths") or [])[:3]:
        if p in paths and p not in chosen:
            chosen.append(p)
    conf = max(0.0, min(1.0, float(res.get("confidence", 0))))
    nc = res.get("new_category") if isinstance(res.get("new_category"), dict) else None
    if nc and not nc.get("name"):
        nc = None
    av = {
        "visual": str(res.get("visual_description", ""))[:400],
        "audio": str(res.get("audio_description", ""))[:300],
        "keywords": [str(k)[:40] for k in (res.get("keywords") or [])[:10]],
    }
    return {
        "paths": chosen,
        "tags": [str(t)[:30] for t in (res.get("tags") or [])[:4]],
        "confidence": conf,
        "rationale": str(res.get("rationale", ""))[:300],
        "new_category": nc,
        "av": av,
    }


def persist_av_meta(reel_id: int, shortcode: str, votes: list[dict]) -> None:
    """Store visual/audio descriptions + keywords from the first vote that has them."""
    for v in votes:
        if not v:
            continue
        av = v.get("av") or {}
        if not (av.get("visual") or av.get("audio") or av.get("keywords")):
            continue
        payload = json.dumps(av, ensure_ascii=False)
        with db.closing_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO signals(reel_id, kind, payload_path,"
                " text_content, model_ver) VALUES(?,?,?,?,?)",
                (reel_id, "av_meta", None, payload, load_config().classify.model))
            kw = " ".join(av.get("keywords") or [])
            extra = (kw + " " + (av.get("visual") or "")[:200]).strip()
            if extra:
                conn.execute("UPDATE fts_reels SET transcript_text="
                             "COALESCE(transcript_text,'') || ' ' || ?"
                             " WHERE shortcode=?", (extra, shortcode))
        return


def decide(votes: list[dict], cfg) -> tuple[str, object]:
    """Returns ('final', (primary, secondaries)) | ('review', reason)."""
    valid = [v for v in votes if v]
    if not valid:
        return ("review", "no_valid_votes")
    primaries = [v["paths"][0] for v in valid if v["paths"]]
    if not primaries:
        return ("review", "empty_paths")
    tally = Counter(primaries)
    primary, top_n = tally.most_common(1)[0]
    confs = [v["confidence"] for v in valid if v["paths"] and v["paths"][0] == primary]
    avg_conf = sum(confs) / max(1, len(confs))

    # secondaries: appear as non-first path in at least half the votes
    sec_counter = Counter()
    for v in valid:
        for p in v["paths"][1:]:
            sec_counter[p] += 1
    secondaries = [p for p, n in sec_counter.most_common(2)
                   if n * 2 > len(valid) and p != primary]

    if len(valid) < cfg.classify.votes:
        return ("review", "incomplete_votes")
    if top_n == len(primaries) and avg_conf >= cfg.classify.conf_threshold:
        return ("final", (primary, secondaries))
    if top_n == len(primaries):
        return ("review", "low_conf")
    return ("review", "split_vote")


def maybe_create_from_proposals(votes: list[dict]) -> dict | None:
    """If >=2 votes propose similar new categories, create it once."""
    props = [v["new_category"] for v in votes if v and v.get("new_category")]
    if len(props) < 2:
        return None
    base = props[0]
    for other in props[1:]:
        r = difflib.SequenceMatcher(None, _norm(base["name"]), _norm(other["name"])).ratio()
        if r < 0.7:
            return None
    return ensure_category(str(base["name"]), str(base.get("description", "")),
                           source="auto")


def assign_junction(conn, reel_id: int, primary_path: str,
                    secondaries: list[str]) -> None:
    ids: list[tuple[int, int]] = []
    cat = conn.execute("SELECT id FROM categories WHERE path=?", (primary_path,)).fetchone()
    if not cat:
        return
    ids.append((cat["id"], 1))
    for p in secondaries:
        c2 = conn.execute("SELECT id FROM categories WHERE path=?", (p,)).fetchone()
        if c2 and all(c2["id"] != cid for cid, _ in ids):
            ids.append((c2["id"], 0))
    conn.execute("DELETE FROM reel_categories WHERE reel_id=?", (reel_id,))
    for cid, is_p in ids:
        conn.execute(
            "INSERT OR IGNORE INTO reel_categories(reel_id, category_id,"
            " is_primary, assigned_by) VALUES(?,?,?,'model')",
            (reel_id, cid, is_p))


def record_votes(conn, reel_id: int, run_id: int, votes: list[dict]) -> None:
    cfg = load_config()
    for v in votes:
        if not v:
            continue
        conn.execute(
            "INSERT INTO classifications(reel_id, run_id, category_path, tags_json,"
            " confidence, rationale, votes_json, model, prompt_version)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (reel_id, run_id, " > ".join(v["paths"]) if v["paths"] else "(new)",
             json.dumps(v["tags"]), v["confidence"], v["rationale"],
             json.dumps({k: v[k] for k in ("paths", "confidence", "rationale")}),
             cfg.classify.model, cfg.classify.prompt_version))


def apply_decision(conn, reel_id: int, decision: str, arg) -> bool:
    """Returns True when finalized."""
    if decision == "final":
        primary, secondaries = arg
        assign_junction(conn, reel_id, primary, secondaries)
        cat = conn.execute("SELECT id FROM categories WHERE path=?",
                           (primary,)).fetchone()
        conn.execute(
            "UPDATE reels SET status='final', final_category_id=?,"
            " updated_at=datetime('now') WHERE id=?",
            (cat["id"] if cat else None, reel_id))
        conn.execute("DELETE FROM review_queue WHERE reel_id=?", (reel_id,))
        return True
    conn.execute(
        "INSERT INTO review_queue(reel_id, reason) VALUES(?,?)"
        " ON CONFLICT(reel_id) DO UPDATE SET reason=excluded.reason,"
        " status='open', opened_at=datetime('now')",
        (reel_id, arg))
    conn.execute(
        "UPDATE reels SET status='needs_review', updated_at=datetime('now')"
        " WHERE id=?", (reel_id,))
    return False


def run_classify(limit: int | None = None) -> None:
    cfg = load_config()
    taxonomy = load_taxonomy()
    if not taxonomy:
        console.print("[red]no approved taxonomy yet[/]")
        raise SystemExit(1)
    db.init_schema()

    targets = db.all(
        "SELECT r.id, r.shortcode, r.author_username, r.caption, r.audio_title,"
        " so.text_content AS ocr_text, st.text_content AS transcript_text"
        " FROM reels r LEFT JOIN signals so ON so.reel_id=r.id AND so.kind='ocr'"
        " LEFT JOIN signals st ON st.reel_id=r.id AND st.kind='transcript'"
        " WHERE r.status='enriched' ORDER BY r.save_date"
        + (" LIMIT ?" if limit else ""),
        (limit,) if limit else ())
    console.print(f"[cyan]{len(targets)} reel(s) to classify · quota left today: "
                  f"{quota_left()}[/]")

    fin = rev = created_cats = 0
    for i, reel in enumerate(targets, 1):
        votes: list[dict] = []
        try:
            for _ in range(cfg.classify.votes):
                try:
                    votes.append(classify_once(reel, taxonomy, cfg.classify.temperature))
                except GeminiError as e:
                    console.print(f"      [red]vote failed: {str(e)[:90]}[/]")
                    votes.append(None)
            if not any(votes):
                raise QuotaExhausted("all votes failed — pausing run")
        except QuotaExhausted as e:
            console.print(f"[yellow]stopping: {e}[/]")
            break

        new_cat = maybe_create_from_proposals([v for v in votes if v])
        if new_cat:
            created_cats += 1
            # place under the freshly created path via one extra vote round
            taxonomy = load_taxonomy()
            try:
                extra = classify_once(reel, taxonomy, 0.3)
                if extra:
                    votes = [extra]
            except (GeminiError, QuotaExhausted):
                pass

        with db.closing_conn() as conn:
            conn.execute("INSERT INTO runs(kind) VALUES('classify_reel')")
            run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            record_votes(conn, reel["id"], run_id, [v for v in votes if v])
            decision, arg = decide([v for v in votes if v], cfg)

        persist_av_meta(reel["id"], reel["shortcode"], [v for v in votes if v])

        finalized = False
        if decision == "final":
            primary, secondaries = arg
            if not primary and new_cat:
                primary, secondaries = new_cat["path"], []
            finalized = primary is not None
        if finalized:
            with db.closing_conn() as conn:
                apply_decision(conn, reel["id"], "final", (primary, secondaries))
        else:
            # native-MP4 boost: Gemini watches + hears the actual video once
            boost_done = False
            if cfg.video_pass.mode in ("targeted", "all"):
                res = None
                try:
                    from .video_pass import run_video_boost
                    res = run_video_boost(reel)
                    if (res and res["mp4"].exists() and quota_left() > 0):
                        mp4_bytes = res["mp4"].read_bytes()
                        if len(mp4_bytes) < 45 * 1024 * 1024:
                            from google.genai import types as gtypes
                            bvotes: list[dict] = []
                            try:
                                for _ in range(cfg.classify.votes):
                                    parts = build_prompt(reel, taxonomy)
                                    parts.insert(len(parts) - 1,
                                                 gtypes.Part.from_bytes(
                                                     data=mp4_bytes,
                                                     mime_type="video/mp4"))
                                    bvotes.append(classify_once(
                                        reel, taxonomy, cfg.classify.temperature,
                                        extra_parts=parts))
                            except GeminiError as e:
                                console.print(f"      [red]boost vote failed: "
                                              f"{str(e)[:80]}[/]")
                            bvotes = [v for v in bvotes if v]
                            if bvotes:
                                with db.closing_conn() as conn:
                                    record_votes(conn, reel["id"], run_id, bvotes)
                                    decision, arg = decide(bvotes, cfg)
                                    if decision == "final":
                                        apply_decision(conn, reel["id"], "final", arg)
                                persist_av_meta(reel["id"], reel["shortcode"], bvotes)
                                boost_done = True
                except Exception as be:
                    console.print(f"      [yellow]boost skipped: "
                                  f"{be.__class__.__name__}: {str(be)[:80]}[/]")
                finally:
                    if res:
                        shutil.rmtree(res["work"], ignore_errors=True)
                    # storage rule: hard reels keep only thumbnail after categorization
                    kf = DIR_KEYFRAMES / reel["shortcode"]
                    if boost_done and kf.exists():
                        shutil.rmtree(kf, ignore_errors=True)
            if boost_done:
                finalized = True
            else:
                with db.closing_conn() as conn:
                    apply_decision(conn, reel["id"], "review", arg)

        fin += 1 if finalized else 0
        rev += 0 if finalized else 1
        mark = "[green]final[/]" if finalized else "[yellow]review[/]"
        console.print(f"  [{i}/{len(targets)}] {reel['shortcode']} {mark}")

    t = Table(title="Classification summary")
    t.add_column("final", justify="right")
    t.add_column("to review", justify="right")
    t.add_column("new cats", justify="right")
    t.add_row(str(fin), str(rev), str(created_cats))
    console.print(t)

    if fin >= 100 or created_cats:
        from ..taxonomy.manager import run_merge_engine
        try:
            run_merge_engine()
        except Exception as e:
            console.print(f"[yellow]merge engine skipped: {e}[/]")


def force_place_review() -> dict:
    """Finalize every stuck review reel using its recorded vote history.

    split_vote/low_conf -> most-voted primary path wins (confidence ignored).
    No usable votes/signals at all -> Misc. login_walled/fetch_failed untouched.
    """
    targets = db.all(
        "SELECT rq.reel_id, r.shortcode FROM review_queue rq"
        " JOIN reels r ON r.id=rq.reel_id WHERE rq.status='open' AND rq.reason IN"
        " ('split_vote','low_conf','incomplete_votes','empty_paths','no_valid_votes')")
    placed = misc = created = 0
    for t in targets:
        primaries: list[str] = []
        sec_counter: Counter = Counter()
        def _iter_vote_dicts(raw):
            """votes_json may be a v2 dict or a legacy list of vote dicts."""
            if isinstance(raw, dict):
                yield raw
            elif isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict):
                        yield item

        for vr in db.all("SELECT votes_json FROM classifications WHERE reel_id=?"
                         " ORDER BY id DESC LIMIT 9", (t["reel_id"],)):
            try:
                parsed = json.loads(vr["votes_json"] or "{}")
            except json.JSONDecodeError:
                continue
            for v in _iter_vote_dicts(parsed):
                paths = v.get("paths") or (
                    [v["category_path"]] if v.get("category_path") else [])
                if paths:
                    primaries.append(paths[0])
                    for p in paths[1:]:
                        sec_counter[p] += 1
        if primaries:
            primary = Counter(primaries).most_common(1)[0][0]
            secondaries = [p for p, n in sec_counter.most_common(2)
                           if p != primary and n >= max(1, len(primaries) // 3)]
        else:
            cat = ensure_category("Misc", "Unclassifiable / mixed reels", source="user")
            if not cat:
                continue
            primary, secondaries = cat["path"], []
            misc += 1
        with db.closing_conn() as conn:
            apply_decision(conn, t["reel_id"], "final", (primary, secondaries))
        placed += 1
    if placed:
        console.print(f"[cyan]force-placed {placed} review reel(s) "
                      f"({misc} to Misc)[/]")
    return {"placed": placed, "misc": misc, "created": created}
