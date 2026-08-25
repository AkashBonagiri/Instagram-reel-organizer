"""Phase 4: cluster reel embeddings -> Gemini names clusters -> taxonomy proposal."""
from __future__ import annotations

import json
from collections import Counter

import numpy as np
from rich.console import Console
from rich.table import Table
from sklearn.cluster import HDBSCAN, KMeans
from sklearn.metrics import silhouette_score

from ..classify.gemini_client import call_json
from ..config import ROOT
from ..signals.embeddings import VectorStore
from .. import db

console = Console()

IMG_WEIGHT = 0.6
TXT_WEIGHT = 0.4
PROPOSAL_PATH = ROOT / "data" / "taxonomy_proposal.json"

NAME_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "subtopics": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "description"],
}


def combined_features(store: VectorStore) -> tuple[list[int], np.ndarray]:
    ids = store.ids
    img = store.img[:len(ids)]
    txt = store.txt[:len(ids)]
    f = IMG_WEIGHT * img + TXT_WEIGHT * txt
    f /= np.linalg.norm(f, axis=1, keepdims=True) + 1e-9
    return ids, f


def cluster(ids: list[int], feats: np.ndarray) -> tuple[np.ndarray, str]:
    n = len(ids)
    if n < 12:
        labels = np.zeros(n, dtype=int)
        return labels, "tiny"
    best_k, best_s = None, -1.0
    kmax = min(30, max(6, n // 8))
    for k in range(6, kmax + 1):
        km = KMeans(n_clusters=k, n_init="auto", random_state=42).fit(feats)
        s = silhouette_score(feats, km.labels_, sample_size=min(2000, n))
        if s > best_s:
            best_s, best_k, best_labels = s, k, km.labels_
    try:
        hdb = HDBSCAN(min_cluster_size=max(8, n // 60), metric="euclidean").fit(feats)
        n_noise = int((hdb.labels_ == -1).sum())
        real = set(hdb.labels_) - {-1}
        noise_ratio = n_noise / n
        if len(real) >= 5 and noise_ratio < 0.35:
            return hdb.labels_, f"hdbscan({len(real)} clusters,{noise_ratio:.0%} noise)"
    except Exception:
        pass
    return best_labels, f"kmeans(k={best_k},silhouette={best_s:.3f})"


def name_clusters(labels: np.ndarray, ids: list[int]) -> list[dict]:
    with db.closing_conn() as conn:
        by_id = {r["id"]: r for r in conn.execute(
            "SELECT id, shortcode, caption, author_username FROM reels").fetchall()}
    proposals = []
    counts = Counter(int(l) for l in labels)
    for cl, size in sorted(counts.items(), key=lambda kv: -kv[1]):
        if cl == -1:
            continue
        member_ids = [ids[k] for k in np.where(labels == cl)[0]][:15]
        lines = []
        for rid in member_ids:
            r = by_id.get(rid)
            if not r:
                continue
            cap = (r["caption"] or "").replace("\n", " ")[:160]
            au = r["author_username"] or "?"
            lines.append(f"- @{au}: {cap}")
        prompt = (
            "These are captions of Instagram reels that a clustering algorithm put "
            "in the same group. Propose ONE concise category name (1-3 words, Title "
            "Case), a one-line description, and 2-4 subtopic keywords.\n\n"
            + "\n".join(lines))
        try:
            res = call_json([prompt], NAME_SCHEMA)
            name = str(res.get("name", ""))[:40].strip() or f"Cluster {cl}"
            desc = str(res.get("description", ""))[:200]
        except Exception as e:
            console.print(f"[yellow]naming failed for cluster {cl}: {e}[/]")
            name, desc = f"Cluster {cl}", ""
        proposals.append({
            "cluster": int(cl), "size": int(size), "name": name,
            "path": name, "description": desc,
            "sample_shortcodes": [by_id[r]["shortcode"] for r in member_ids][:10],
        })
        console.print(f"  cluster {cl:>3} n={size:<5} -> [cyan]{name}[/]")
    return proposals


def run_discovery(limit: int | None = None) -> None:
    store = VectorStore()
    if store.img is None or len(store.ids) == 0:
        console.print("[red]no vectors yet — run `signals` first[/]")
        raise SystemExit(1)
    ids, feats = combined_features(store)
    if limit:
        ids, feats = ids[:limit], feats[:limit]
    console.print(f"[cyan]clustering[/] {len(ids)} reels…")
    labels, method = cluster(ids, feats)

    t = Table(title=f"clusters ({method})")
    t.add_column("cluster"); t.add_column("size", justify="right")
    from collections import Counter as C2
    for c, s in sorted(C2(int(l) for l in labels).items()):
        t.add_row(str(c), str(s))
    console.print(t)

    console.print("[cyan]asking Gemini to name clusters…[/]")
    proposals = name_clusters(labels, ids)
    payload = {"method": method, "n": len(ids),
               "categories": proposals,
               "noise_count": int((labels == -1).sum())}
    PROPOSAL_PATH.write_text(json.dumps(payload, indent=1, ensure_ascii=False),
                             encoding="utf-8")
    console.print(f"[green]proposal written[/] -> {PROPOSAL_PATH}\n"
                  "Review/edit it in the web UI (/taxonomy) after enrichment completes.")
