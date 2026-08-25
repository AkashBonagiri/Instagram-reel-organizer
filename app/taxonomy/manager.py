"""Taxonomy lifecycle: add/rename/retire + embedding-based merge engine."""
from __future__ import annotations

from rich.console import Console
from rich.table import Table

from ..signals.embeddings import embed_texts
from .. import db

console = Console()

AUTO_MERGE = 0.90
SUGGEST_MERGE = 0.75


def add_category(name: str, description: str = "", parent_path: str | None = None) -> dict:
    name = name.strip().strip(">").strip()
    path = f"{parent_path} > {name}" if parent_path else name
    with db.closing_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO categories(name, path, description, source,"
            " active, status) VALUES(?,?,?,?,1,'active')",
            (name, path, description[:200], "user"))
        row = conn.execute("SELECT * FROM categories WHERE path=?", (path,)).fetchone()
    return dict(row) if row else {}


def rename_category(cat_id: int, new_name: str, new_desc: str | None = None) -> None:
    with db.closing_conn() as conn:
        row = conn.execute("SELECT * FROM categories WHERE id=?", (cat_id,)).fetchone()
        if not row:
            return
        old_path = row["path"]
        if ">" in old_path:
            new_path = " > ".join(old_path.split(">")[:-1] + [new_name.strip()])
            new_name = new_name.strip()
        else:
            new_path = new_name.strip()
        conn.execute("UPDATE categories SET name=?, path=?,"
                     " description=COALESCE(?, description) WHERE id=?",
                     (new_name.strip(), new_path, new_desc, cat_id))
        conn.execute("UPDATE reel_categories SET category_id=? WHERE category_id=?",
                     (cat_id, cat_id))  # no-op; keeps FK happy
        # refresh denormalized primary pointer
        conn.execute(
            "UPDATE reels SET final_category_id=? WHERE final_category_id=?",
            (cat_id, cat_id))


def retire_category(cat_id: int) -> None:
    """Retire a category and drop its assignments (reels stay, lose that tag)."""
    with db.closing_conn() as conn:
        conn.execute("UPDATE categories SET active=0, status='retired' WHERE id=?",
                     (cat_id,))
        conn.execute("DELETE FROM reel_categories WHERE category_id=?", (cat_id,))


def _category_texts(cats: list[dict]) -> tuple[list[int], list[str]]:
    ids: list[int] = []
    texts: list[str] = []
    with db.closing_conn() as conn:
        for c in cats:
            caps = conn.execute(
                "SELECT r.caption FROM reel_categories rc JOIN reels r ON r.id=rc.reel_id"
                " WHERE rc.category_id=? AND r.caption IS NOT NULL LIMIT 8",
                (c["id"],)).fetchall()
            member_text = " ".join((r["caption"] or "")[:120] for r in caps)
            ids.append(c["id"])
            texts.append(f"{c['path']}. {c['description']} {member_text}"[:600])
    return ids, texts


def run_merge_engine(auto_apply: bool = True) -> dict:
    """Compare active categories by embedded text; auto-merge near-duplicates."""
    cats = db.all("SELECT id, path, description, source FROM categories"
                  " WHERE status='active' AND active=1 ORDER BY id")
    if len(cats) < 2:
        return {"merged": [], "suggested": []}
    ids, texts = _category_texts(cats)
    mat = embed_texts(texts)

    pairs: list[tuple[float, int, int]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            score = float(mat[i] @ mat[j])
            if score >= SUGGEST_MERGE:
                pairs.append((score, ids[i], ids[j]))
    pairs.sort(reverse=True)

    merged: list[tuple[str, str, float]] = []
    suggested: list[tuple[str, str, float]] = []

    with db.closing_conn() as conn:
        retired_ids: set[int] = set()
        for score, a_id, b_id in pairs:
            if a_id in retired_ids or b_id in retired_ids:
                continue
            ra = conn.execute("SELECT * FROM categories WHERE id=?", (a_id,)).fetchone()
            rb = conn.execute("SELECT * FROM categories WHERE id=?", (b_id,)).fetchone()
            if not ra or not rb:
                continue
            # keep the user-created / older / better-populated one
            keep, gone = ((ra, rb) if (ra["source"] == "user" or ra["source"] != rb["source"]
                                       and ra["source"] == "user")
                          else (rb, ra))
            if ra["source"] == rb["source"]:
                na = conn.execute("SELECT count(*) n FROM reel_categories WHERE category_id=?",
                                  (a_id,)).fetchone()["n"]
                nb = conn.execute("SELECT count(*) n FROM reel_categories WHERE category_id=?",
                                  (b_id,)).fetchone()["n"]
                keep, gone = (ra, rb) if na >= nb else (rb, ra)

            if score >= AUTO_MERGE and auto_apply:
                conn.execute(
                    "UPDATE OR IGNORE reel_categories SET category_id=? WHERE category_id=?",
                    (keep["id"], gone["id"]))
                # fix any PK collisions by dropping rows that already exist on target
                conn.execute(
                    "DELETE FROM reel_categories WHERE category_id=? AND reel_id IN"
                    " (SELECT reel_id FROM reel_categories WHERE category_id=?)",
                    (gone["id"], keep["id"]))
                conn.execute(
                    "UPDATE OR IGNORE reel_categories SET category_id=? WHERE category_id=?",
                    (keep["id"], gone["id"]))
                conn.execute("DELETE FROM reel_categories WHERE category_id=?", (gone["id"],))
                conn.execute("UPDATE categories SET active=0, status='retired' WHERE id=?",
                             (gone["id"],))
                conn.execute(
                    "INSERT INTO merge_suggestions(keep_id, merge_id, score, status)"
                    " VALUES(?,?,?,'applied')", (keep["id"], gone["id"], score))
                retired_ids.add(gone["id"])
                merged.append((keep["path"], gone["path"], score))
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO merge_suggestions(keep_id, merge_id, score)"
                    " VALUES(?,?,?)", (keep["id"], gone["id"], score))
                suggested.append((keep["path"], gone["path"], score))

    if merged:
        console.print("[cyan]auto-merged:[/] " + "; ".join(
            f"{g} → {k} ({s:.2f})" for k, g, s in merged))
    if suggested:
        console.print("[yellow]merge suggestions pending in /taxonomy[/]")
    return {"merged": merged, "suggested": suggested}


def apply_merge(suggestion_id: int) -> bool:
    with db.closing_conn() as conn:
        s = conn.execute("SELECT * FROM merge_suggestions WHERE id=?",
                         (suggestion_id,)).fetchone()
        if not s or s["status"] != "pending":
            return False
        conn.execute(
            "UPDATE OR IGNORE reel_categories SET category_id=? WHERE category_id=?",
            (s["keep_id"], s["merge_id"]))
        conn.execute(
            "DELETE FROM reel_categories WHERE category_id=? AND reel_id IN"
            " (SELECT reel_id FROM reel_categories WHERE category_id=?)",
            (s["merge_id"], s["keep_id"]))
        conn.execute("UPDATE categories SET active=0, status='retired' WHERE id=?",
                     (s["merge_id"],))
        conn.execute("UPDATE merge_suggestions SET status='applied' WHERE id=?",
                     (suggestion_id,))
    return True


def dismiss_merge(suggestion_id: int) -> None:
    with db.closing_conn() as conn:
        conn.execute("UPDATE merge_suggestions SET status='dismissed' WHERE id=?",
                     (suggestion_id,))
