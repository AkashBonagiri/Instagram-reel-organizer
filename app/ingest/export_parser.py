from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from rich.console import Console
from rich.table import Table

from ..config import DIR_IMPORTS
from .. import db

console = Console()

SHORTCODE_RE = re.compile(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]{5,})")
SAVED_FILE_RE = re.compile(r"saved_(posts|collections)[^/]*\.json$", re.IGNORECASE)


def _shortcode_from_href(href: str | None, fallback_key: str | None = None) -> str | None:
    if href:
        m = SHORTCODE_RE.search(href)
        if m:
            return m.group(1)
    if fallback_key:
        k = fallback_key.strip().strip("/")
        if re.fullmatch(r"[A-Za-z0-9_-]{5,}", k):
            return k
    return None


def _fix_mojibake(s: str | None) -> str | None:
    """IG exports sometimes store UTF-8 bytes decoded as latin-1 (âœŒ garbage)."""
    if not s or not any(ord(c) > 127 for c in s):
        return s
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def _iso(ts) -> str | None:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


# ---------- old generation (media_map_data) ----------

def _iter_legacy(payload) -> list[dict]:
    out: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("media_map_data"), dict):
                out.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(payload)
    return out


# ---------- new generation (label_values) ----------

def _entry_new_shape(e: dict) -> tuple | None:
    lvs = e.get("label_values") or []
    url = None
    for lv in lvs:
        if isinstance(lv, dict) and lv.get("label") == "URL":
            url = lv.get("href") or lv.get("value")
            break
    sc = _shortcode_from_href(url)
    if not sc:
        return None
    caption = owner = None
    for lv in lvs:
        if not isinstance(lv, dict):
            continue
        if caption is None and lv.get("label") == "Caption":
            caption = _fix_mojibake(lv.get("value"))
        if lv.get("title") == "Owner":
            for d in (lv.get("dict") or []):
                for kv in ((d or {}).get("dict") or []):
                    if isinstance(kv, dict) and kv.get("label") == "Username":
                        owner = kv.get("value")
    return (sc, url or f"https://www.instagram.com/reel/{sc}/",
            _iso(e.get("timestamp")), None, caption, owner)


def _walk_urls(node, acc: set[str]) -> None:
    if isinstance(node, dict):
        if node.get("label") == "URL" or "href" in node:
            h = node.get("href") or node.get("value")
            sc = _shortcode_from_href(h)
            if sc:
                acc.add(sc)
        for v in node.values():
            _walk_urls(v, acc)
    elif isinstance(node, list):
        for v in node:
            _walk_urls(v, acc)


def _collect_collections(payload, collection_map: dict[str, str]) -> int:
    names = 0
    roots = payload if isinstance(payload, list) else [payload]
    for root in roots:
        if not isinstance(root, dict):
            continue
        # legacy shape
        for entry in _iter_legacy(root):
            title = entry.get("title") or entry.get("name")
            if title:
                for key, meta in (entry.get("media_map_data") or {}).items():
                    sc = _shortcode_from_href(meta.get("href"), key)
                    if sc:
                        collection_map.setdefault(sc, str(title))
                        names += 0
        # new shape
        lvs = root.get("label_values")
        if isinstance(lvs, list):
            name = next((lv.get("value") for lv in lvs
                         if isinstance(lv, dict) and lv.get("label") == "Name"), None)
            if name:
                acc: set[str] = set()
                _walk_urls(lvs, acc)
                before = len(collection_map)
                for sc in acc:
                    collection_map.setdefault(sc, str(name))
                names += 1 if len(collection_map) > before or acc else 0
    return names


# ---------- main ingest ----------

def _ingest_from_files(reader: dict[str, bytes]) -> tuple[int, int, int]:
    collection_map: dict[str, str] = {}
    post_files = [n for n in reader
                  if Path(n).name.lower().startswith("saved_posts")]
    coll_files = [n for n in reader if n not in post_files]

    ncoll = 0
    for name in coll_files:
        try:
            payload = json.loads(reader[name].decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if _collect_collections(payload, collection_map):
            ncoll += 1

    rows: list[tuple] = []
    seen: set[str] = set()

    def add_row(sc, url, save_date, coll, caption, owner):
        if sc in seen:
            return
        seen.add(sc)
        rows.append((sc, url,
                     save_date, collection_map.get(sc) or coll, caption, owner))

    for name in post_files:
        payload = json.loads(reader[name].decode("utf-8", errors="replace"))
        entries = payload if isinstance(payload, list) else [payload]

        legacy = []
        for e in entries:
            if isinstance(e, dict) and e.get("media_map_data"):
                legacy.extend(_iter_legacy(e))
                continue
            if isinstance(e, dict) and e.get("label_values"):
                r = _entry_new_shape(e)
                if r:
                    add_row(*r)

        for entry in legacy:
            for key, meta in (entry.get("media_map_data") or {}).items():
                sc = _shortcode_from_href(meta.get("href"), key)
                if not sc:
                    continue
                url = meta.get("href") or f"https://www.instagram.com/reel/{sc}/"
                add_row(sc, url, _iso(meta.get("save_timestamp")), None, None)

    new = 0
    with db.closing_conn() as conn:
        conn.execute("INSERT INTO runs(kind) VALUES('ingest')")
        run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        for sc, url, save_date, coll, caption, owner in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO reels"
                "(shortcode, url, save_date, collection_name, caption, author_username)"
                " VALUES(?,?,?,?,?,?)",
                (sc, url, save_date, coll, caption, owner),
            )
            new += cur.rowcount
        stats = json.dumps({"entries": len(rows), "new": new})
        conn.execute("UPDATE runs SET finished_at=datetime('now'), stats_json=? WHERE id=?",
                     (stats, run_id))
    return new, len(rows), max(ncoll, len(set(collection_map.values())))


def parse_saved_zip(zip_path: Path) -> tuple[int, int, int]:
    zf = zipfile.ZipFile(zip_path)
    files = {n: zf.read(n) for n in zf.namelist() if SAVED_FILE_RE.search(n)}
    if not files:
        raise RuntimeError(f"no saved_posts/saved_collections json inside {zip_path.name}. "
                           "Re-export including the 'Saved' category.")
    return _ingest_from_files(files)


def parse_saved_dir(dir_path: Path) -> tuple[int, int, int]:
    paths = sorted(p for p in dir_path.rglob("*.json") if SAVED_FILE_RE.search(p.name))
    if not paths:
        raise RuntimeError(f"no saved_posts/saved_collections json under {dir_path}")
    reader = {str(p.relative_to(dir_path)): p.read_bytes() for p in paths}
    return _ingest_from_files(reader)


def cmd_ingest(path_arg: Path | None) -> None:
    candidates: list[Path] = []
    if path_arg:
        candidates.append(path_arg)
    else:
        candidates += sorted(DIR_IMPORTS.glob("*.zip"), key=lambda p: p.stat().st_mtime,
                             reverse=True)
        candidates += [p for p in sorted(DIR_IMPORTS.iterdir(), key=lambda p: p.stat().st_mtime,
                                         reverse=True)
                       if p.is_dir() and not p.name.startswith(".")]
    if not candidates:
        console.print(f"[red]no export ZIP or folder found in {DIR_IMPORTS}[/]\n"
                      "Drop your Instagram export (ZIP or unzipped folder) there, or pass a path:\n"
                      "  run.ps1 ingest D:\\path\\to\\export")
        raise SystemExit(1)

    src = candidates[0]
    if not src.exists():
        console.print(f"[red]path not found: {src}[/]")
        raise SystemExit(1)

    if src.is_file():
        console.print(f"[cyan]parsing ZIP[/] {src}")
        new, total, ncoll = parse_saved_zip(src)
    else:
        console.print(f"[cyan]parsing folder[/] {src}")
        new, total, ncoll = parse_saved_dir(src)

    t = Table(title="Ingest summary")
    t.add_column("Metric"); t.add_column("Value", justify="right")
    t.add_row("saved entries parsed", str(total))
    t.add_row("new reels inserted", str(new))
    t.add_row("collections mapped", str(ncoll))
    with db.closing_conn() as conn:
        by_status = conn.execute(
            "SELECT status, count(*) c FROM reels GROUP BY status").fetchall()
        with_caption = conn.execute(
            "SELECT count(*) FROM reels WHERE caption IS NOT NULL").fetchone()[0]
    for r in by_status:
        t.add_row(f"status={r['status']}", str(r["c"]))
    t.add_row("captions from export", str(with_caption))
    console.print(t)
