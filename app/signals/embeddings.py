"""CLIP (open_clip ViT-B-32) embeddings for thumbnails and caption text.

Vectors land in data/vectors/{img.npy,txt.npy} with ids.json row->reel_id map.
"""
from __future__ import annotations

import json
import logging

import numpy as np

from ..config import DIR_VECTORS, DIR_OCR, load_config
from .. import db

_log = logging.getLogger(__name__)

MODEL_NAME = "ViT-B-32"
PRETRAINED = "openai"
BATCH = 32

_model = None
_preprocess = None
_tokenizer = None


def _get_model(device: str = "cpu"):
    global _model, _preprocess, _tokenizer
    if _model is None:
        import os

        import torch
        import open_clip
        torch.set_num_threads(max(1, (os.cpu_count() or 4) - 1))
        _model, _, _preprocess = open_clip.create_model_and_transforms(
            MODEL_NAME, pretrained=PRETRAINED)
        _tokenizer = open_clip.get_tokenizer(MODEL_NAME)
        _model = _model.to(device).eval()
    return _model, _preprocess, _tokenizer


def embed_images(paths: list[str]) -> np.ndarray:
    import torch
    from PIL import Image
    model, preprocess, _ = _get_model()
    out = []
    with torch.no_grad():
        for i in range(0, len(paths), BATCH):
            chunk = paths[i:i + BATCH]
            tensors = []
            for p in chunk:
                try:
                    im = Image.open(p).convert("RGB")
                    tensors.append(preprocess(im))
                except Exception as e:
                    _log.warning("image load failed %s: %s", p, e)
                    tensors.append(torch.zeros(3, 224, 224))
            feats = model.encode_image(torch.stack(tensors)).float().cpu().numpy()
            out.append(feats)
            if i % (BATCH * 20) == 0:
                _log.info("images embedded %d/%d", i + len(chunk), len(paths))
    m = np.vstack(out)
    m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
    return m


def embed_texts(texts: list[str]) -> np.ndarray:
    import torch
    model, _, tokenizer = _get_model()
    out = []
    with torch.no_grad():
        for i in range(0, len(texts), BATCH):
            chunk = [t[:400] or " " for t in texts[i:i + BATCH]]
            toks = tokenizer(chunk)
            feats = model.encode_text(toks).float().cpu().numpy()
            out.append(feats)
    m = np.vstack(out)
    m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
    return m


class VectorStore:
    def __init__(self):
        DIR_VECTORS.mkdir(parents=True, exist_ok=True)
        self.ids_path = DIR_VECTORS / "ids.json"
        self.img_path = DIR_VECTORS / "img.npy"
        self.txt_path = DIR_VECTORS / "txt.npy"
        self.ids: list[int] = []
        self.img: np.ndarray | None = None
        self.txt: np.ndarray | None = None
        if self.ids_path.exists():
            self.ids = json.loads(self.ids_path.read_text())
            self.img = np.load(self.img_path) if self.img_path.exists() else None
            self.txt = np.load(self.txt_path) if self.txt_path.exists() else None

    def save(self):
        self.ids_path.write_text(json.dumps(self.ids))
        np.save(self.img_path, self.img)
        np.save(self.txt_path, self.txt)

    def upsert(self, reel_ids: list[int], img_vecs: np.ndarray | None,
               txt_vecs: np.ndarray | None):
        """Append/replace vectors aligned to reel_ids."""
        known = {rid: k for k, rid in enumerate(self.ids)}
        keep_rows = [k for k, rid in enumerate(self.ids) if rid not in set(reel_ids)]
        self.ids = [self.ids[k] for k in keep_rows]
        for name in ("img", "txt"):
            m = getattr(self, name)
            if m is not None:
                setattr(self, name, m[keep_rows])
        n = len(reel_ids)
        iv = img_vecs if img_vecs is not None else np.zeros((n, 512), np.float32)
        tv = txt_vecs if txt_vecs is not None else np.zeros((n, 512), np.float32)
        self.img = iv if self.img is None or not len(self.ids) else np.vstack([self.img, iv])
        self.txt = tv if self.txt is None or not len(self.ids) else np.vstack([self.txt, tv])
        self.ids += list(reel_ids)
        self.save()

    def search_img(self, q: np.ndarray, top_k: int = 24):
        if self.img is None or not len(self.ids):
            return []
        s = self.img @ q
        idx = np.argsort(-s)[:top_k]
        return [(self.ids[int(k)], float(s[k])) for k in idx]

    def search_txt(self, q: np.ndarray, top_k: int = 24):
        if self.txt is None or not len(self.ids):
            return []
        s = self.txt @ q
        idx = np.argsort(-s)[:top_k]
        return [(self.ids[int(k)], float(s[k])) for k in idx]


def run_signals(limit: int | None = None) -> None:
    """OCR thumbnails then build CLIP vectors for reels lacking signals."""
    from .ocr import ocr_reel, sync_fts
    db.init_schema()
    with db.closing_conn() as conn:
        q = ("SELECT r.id, r.shortcode, r.thumb_path FROM reels r"
             " LEFT JOIN signals s ON s.reel_id=r.id AND s.kind='ocr'"
             " WHERE r.status='enriched' AND r.thumb_path IS NOT NULL AND s.reel_id IS NULL"
             " ORDER BY r.save_date")
        args: tuple = ()
        if limit:
            q += " LIMIT ?"; args = (limit,)
        ocr_targets = [dict(r) for r in conn.execute(q, args).fetchall()]
        console_ocr = len(ocr_targets)
        print(f"OCR targets: {console_ocr}")
        for i, r in enumerate(ocr_targets, 1):
            text = ocr_reel(r["shortcode"], [r["thumb_path"]])
            conn.execute(
                "INSERT OR REPLACE INTO signals(reel_id, kind, payload_path,"
                " text_content, model_ver) VALUES(?,?,?,?,?)",
                (r["id"], "ocr", str(DIR_OCR / f"{r['shortcode']}.json"),
                 text[:20000], "rapidocr"))
            sync_fts(conn, r["shortcode"], ocr_text=text)
            conn.commit()
            if i % 25 == 0:
                print(f"  OCR {i}/{console_ocr}")

        # embeddings: reels enriched+thumb but missing from vector store
        store = VectorStore()
        have = set(store.ids)
        q2 = ("SELECT id, shortcode, thumb_path, COALESCE(caption,'') cap,"
              " COALESCE(audio_title,'') aud FROM reels"
              " WHERE status='enriched' AND thumb_path IS NOT NULL ORDER BY save_date")
        rows = [dict(r) for r in conn.execute(q2).fetchall() if r["id"] not in have]
        if limit:
            rows = rows[:limit]
        print(f"embedding targets: {len(rows)}")
        if rows:
            img_v = embed_images([r["thumb_path"] for r in rows])
            txt_v = embed_texts([
                f"{r['cap']} {r['aud']}".strip() or r["shortcode"] for r in rows])
            store.upsert([r["id"] for r in rows], img_v, txt_v)
            print(f"vectors stored: {store.img.shape if store.img is not None else 0}")
