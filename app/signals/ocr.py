"""RapidOCR over reel thumbnails/keyframes -> derived/ocr/<sc>.json + FTS text."""
from __future__ import annotations

import json
import logging

from ..config import DIR_OCR
from .. import db

_log = logging.getLogger(__name__)
_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def ocr_image(path: str) -> tuple[list[list], str]:
    """Returns (raw_results, joined_text)."""
    result, _ = _get_engine()(path)
    if not result:
        return [], ""
    texts = [item[1] for item in result]
    return result, " ".join(t.strip() for t in texts if t and t.strip())


def ocr_reel(shortcode: str, image_paths: list[str]) -> str:
    """OCR all frames of a reel; store payload + return combined text."""
    combined: list[str] = []
    payload = []
    for p in image_paths:
        try:
            raw, text = ocr_image(p)
        except Exception as e:
            _log.warning("ocr failed %s: %s", p, e)
            continue
        if text:
            combined.append(text)
        payload.append({"image": p, "lines": [
            {"box": [pt for pt in (item[0] or [])], "text": item[1],
             "score": round(float(item[2]), 3)}
            for item in raw]})

    out = DIR_OCR / f"{shortcode}.json"
    DIR_OCR.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return " ".join(combined)


def sync_fts(conn, shortcode: str, ocr_text: str | None = None,
             transcript_text: str | None = None) -> None:
    sets, args = [], []
    if ocr_text is not None:
        sets.append("ocr_text=?"); args.append(ocr_text)
    if transcript_text is not None:
        sets.append("transcript_text=?"); args.append(transcript_text)
    if not sets:
        return
    args.append(shortcode)
    conn.execute(f"UPDATE fts_reels SET {', '.join(sets)} WHERE shortcode=?", args)
