"""Accuracy metrics over hand-labeled eval reels."""
from __future__ import annotations

from collections import Counter

from rich.console import Console
from rich.table import Table

from .. import db

console = Console()


def eval_report() -> None:
    with db.closing_conn() as conn:
        rows = conn.execute(
            "SELECT e.true_category_path truth, c.category_path pred,"
            " c.confidence conf, r.final_category_id fid, c.votes_json vj"
            " FROM eval_labels e"
            " JOIN classifications c ON c.reel_id=e.reel_id"
            " JOIN reels r ON r.id=e.reel_id"
            " ORDER BY c.id DESC").fetchall()
        n_labels = conn.execute("SELECT count(*) FROM eval_labels").fetchone()[0]

    if not n_labels:
        console.print("[red]no labels yet — label reels in the web UI (/reel/<id>)"
                      " or via /review[/]")
        return

    seen: set[int] = set()
    latest: dict[int, tuple] = {}
    label_rows = conn_latest(rows)
    top1 = top3 = 0
    confusion: Counter = Counter()
    for lid, (truth, preds) in label_rows.items():
        pred_paths = [p for p in preds]
        if pred_paths and pred_paths[0] == truth:
            top1 += 1
        if truth in pred_paths[:3]:
            top3 += 1
        else:
            confusion[(pred_paths[0] if pred_paths else "?", truth)] += 1

    t = Table(title=f"Eval on {len(label_rows)} labeled reels")
    t.add_column("metric"); t.add_column("value", justify="right")
    t.add_row("top-1 accuracy", f"{top1}/{len(label_rows)} = {top1/len(label_rows):.1%}")
    t.add_row("top-3 recall", f"{top3}/{len(label_rows)} = {top3/len(label_rows):.1%}")
    console.print(t)

    if confusion:
        ct = Table(title="most confused (predicted -> truth)")
        ct.add_column("pair"); ct.add_column("count", justify="right")
        for (pred, truth), n in confusion.most_common(8):
            ct.add_row(f"{pred} -> {truth}", str(n))
        console.print(ct)


def conn_latest(rows) -> dict[int, tuple]:
    """group classification rows per reel keeping insertion order."""
    out: dict[int, list[str]] = {}
    order: list[int] = []
    truths: dict[int, str] = {}
    for r in rows:  # ordered by id DESC already
        lid = r["fid"]
        if lid is None:
            continue
        if lid not in out:
            out[lid] = []
            order.append(lid)
            try:
                votes = __import__("json").loads(r["vj"] or "[]")
                out[lid] = [v["category_path"] for v in votes if v]
            except Exception:
                out[lid] = [r["pred"]]
            truths[lid] = r["truth"]
    return {lid: (truths[lid], out[lid]) for lid in order}
