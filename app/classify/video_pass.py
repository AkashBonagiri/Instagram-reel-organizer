"""Transient video processing: shared fetch/extract core, DEEP stage, MP4 boost.

Storage policy: the MP4 lives only inside the stage that fetched it. Extra
keyframes are purged once a reel is finalized; only the og:image thumbnail
plus the reel URL persist long-term.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from rich.console import Console

from ..config import (DIR_KEYFRAMES, DIR_TMP, DIR_TRANSCRIPTS, load_config)
from .. import db
from .gemini_client import console


def _ffmpeg() -> str:
    return str(load_config().runtime.ffmpeg_bin)


def _ffprobe_duration(mp4: Path) -> float:
    ffprobe = Path(_ffmpeg()).with_name("ffprobe.exe")
    out = subprocess.run(
        [str(ffprobe), "-v", "quiet", "-print_format", "json", "-show_format",
         str(mp4)], capture_output=True, text=True).stdout
    try:
        return float(json.loads(out)["format"]["duration"])
    except Exception:
        return 0.0


def _has_audio(mp4: Path) -> bool:
    ffprobe = Path(_ffmpeg()).with_name("ffprobe.exe")
    out = subprocess.run(
        [str(ffprobe), "-v", "quiet", "-select_streams", "a",
         "-show_entries", "stream=index", "-print_format", "json", str(mp4)],
        capture_output=True, text=True).stdout
    try:
        return len(json.loads(out).get("streams", [])) > 0
    except Exception:
        return False


def _extract_frames(mp4: Path, out_dir: Path, n: int) -> list[str]:
    dur = _ffprobe_duration(mp4)
    paths: list[str] = []
    if dur <= 0:
        return paths
    for k in range(n):
        t = dur * (k + 0.5) / n
        dst = out_dir / f"frame_{k:02d}.jpg"
        r = subprocess.run(
            [_ffmpeg(), "-y", "-ss", f"{t:.2f}", "-i", str(mp4),
             "-frames:v", "1", "-q:v", "3", str(dst)],
            capture_output=True)
        if r.returncode == 0 and dst.exists():
            paths.append(str(dst))
    return paths


def _transcribe(mp4: Path) -> str:
    cfg = load_config()
    if not _has_audio(mp4):
        console.print("      [dim]no audio track — skipping transcript[/]")
        return ""
    try:
        from faster_whisper import WhisperModel
    except Exception as e:  # pragma: no cover
        console.print(f"[yellow]whisper unavailable: {e}[/]")
        return ""
    model = WhisperModel(cfg.video_pass.whisper_model, device="cpu",
                         compute_type="int8")
    segments, _ = model.transcribe(str(mp4), beam_size=2, vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()


def fetch_and_extract(reel: dict) -> dict | None:
    """Download transiently + extract keyframes/transcript.

    Returns {"work": Path, "mp4": Path, "frames": [str], "transcript": str,
             "info": dict} or None. Caller MUST shutil.rmtree(work).
    """
    sc = reel["shortcode"]
    work = DIR_TMP / f"deep_{sc}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        import yt_dlp
        ydl_opts = {
            "outtmpl": str(work / "%(id)s.%(ext)s"),
            "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720]/b",
            "quiet": True, "no_warnings": True, "noplaylist": True,
            "retries": 1, "socket_timeout": 30,
        }
        ck = load_config().tier1.cookies_path
        if ck.exists():
            ydl_opts["cookiefile"] = str(ck)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(reel["url"], download=True)
        cand = sorted(work.glob("*.mp4")) or sorted(work.glob("*.*"))
        mp4 = next((p for p in cand if p.suffix.lower()
                    in (".mp4", ".webm", ".mkv")), None)
        if mp4 is None:
            shutil.rmtree(work, ignore_errors=True)
            return None
        frames = _extract_frames(Path(mp4), work,
                                 load_config().video_pass.n_frames)
        try:
            transcript = _transcribe(Path(mp4))
        except Exception as te:
            console.print(f"      [yellow]transcription failed "
                          f"({te.__class__.__name__}) — continuing[/]")
            transcript = ""
        return {"work": work, "mp4": Path(mp4), "frames": frames,
                "transcript": transcript, "info": info if isinstance(info, dict) else {}}
    except Exception as e:
        console.print(f"[yellow]fetch failed for {sc}: {e.__class__.__name__}: "
                      f"{str(e)[:110]}[/]")
        shutil.rmtree(work, ignore_errors=True)
        return None


def _persist_artifacts(conn, reel: dict, res: dict) -> None:
    sc = reel["shortcode"]
    frames, transcript = res["frames"], res["transcript"]
    kf_dir = DIR_KEYFRAMES / sc
    if frames:
        kf_dir.mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(frames):
            shutil.copyfile(f, kf_dir / f"kf_{i:02d}.jpg")
    if transcript:
        DIR_TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
        (DIR_TRANSCRIPTS / f"{sc}.txt").write_text(transcript, encoding="utf-8")

    from ..signals.ocr import ocr_reel, sync_fts
    ocr_extra = ocr_reel(sc, frames) if frames else ""
    conn.execute(
        "INSERT OR REPLACE INTO signals(reel_id, kind, payload_path,"
        " text_content, model_ver) VALUES(?,?,?,?,?)",
        (reel["id"], "transcript",
         str(DIR_TRANSCRIPTS / f"{sc}.txt") if transcript else None,
         transcript[:20000], f"whisper-{load_config().video_pass.whisper_model}"))
    conn.execute("UPDATE reels SET has_video_pass=1,"
                 " n_keyframes=CASE WHEN ?>0 THEN ? ELSE n_keyframes END,"
                 " audio_title=COALESCE(audio_title,?), updated_at=datetime('now')"
                 " WHERE id=?",
                 (len(frames), len(frames),
                  (res["info"].get("track") or "")[:80], reel["id"]))
    sync_fts(conn, sc, ocr_text=ocr_extra or None,
             transcript_text=transcript or None)


def run_deep_stage(limit: int | None = None) -> int:
    """DEEP stage: keyframes + transcript for every reel lacking them.

    Politeness-capped per day (config deep.daily_cap). Resumable via
    reels.has_video_pass flag. MP4 deleted inside this function.
    """
    cfg = load_config()
    if not getattr(cfg, "deep", None) or not cfg.deep.enabled:
        return 0
    db.init_schema()
    used = db.one_shot("SELECT deep_calls d FROM quota_log WHERE day=date('now')")
    if used and used["d"] >= cfg.deep.daily_cap:
        return 0

    targets = db.all(
        "SELECT id, shortcode, url FROM reels"
        " WHERE has_video_pass=0 AND status IN ('enriched','needs_review')"
        " ORDER BY save_date LIMIT ?",
        (min(cfg.deep.daily_cap - (used["d"] if used else 0),
             limit or 10**9),))
    if not targets:
        return 0
    console.print(f"[cyan]deep stage: {len(targets)} video(s) this pass[/]")
    done = 0
    for i, reel in enumerate(targets, 1):
        res = fetch_and_extract(reel)
        try:
            if res:
                with db.closing_conn() as conn:
                    _persist_artifacts(conn, reel, res)
                done += 1
                console.print(f"  [{i}/{len(targets)}] {reel['shortcode']} "
                              f"frames={len(res['frames'])} "
                              f"transcript={'y' if res['transcript'] else 'n'}")
            # failures stay has_video_pass=0 -> naturally retried next cycle
        finally:
            shutil.rmtree(res["work"], ignore_errors=True) if res else None
        with db.closing_conn() as conn:
            total = db.bump_quota(conn, "deep_calls")
        if total >= cfg.deep.daily_cap:
            console.print("[yellow]deep daily cap reached[/]")
            break
    return done


def run_video_boost(reel: dict) -> Path | None:
    """Native-MP4 boost: returns path to downloaded mp4 (caller deletes).

    Frames+transcript are persisted too, so nothing is wasted.
    """
    res = fetch_and_extract(reel)
    if not res:
        return None
    try:
        with db.closing_conn() as conn:
            _persist_artifacts(conn, reel, res)
    except Exception as e:
        console.print(f"[yellow]boost persist failed: {e}[/]")
    return res


def purge_keyframes_for_finals() -> int:
    """Storage rule: finalized reels keep only thumbnail + url."""
    rows = db.all("SELECT id, shortcode FROM reels WHERE status='final'"
                  " AND has_video_pass=1")
    purged = 0
    for r in rows:
        kf = DIR_KEYFRAMES / r["shortcode"]
        if kf.exists():
            shutil.rmtree(kf, ignore_errors=True)
            with db.closing_conn() as conn:
                conn.execute("UPDATE reels SET n_keyframes=1 WHERE id=?", (r["id"],))
            purged += 1
    return purged


def tmp_janitor(max_age_hours: float = 24.0) -> int:
    """Crash-hygiene: delete stale deep_* work dirs left by power-loss."""
    import time
    cleaned = 0
    if not DIR_TMP.exists():
        return 0
    cutoff = time.time() - max_age_hours * 3600
    for d in DIR_TMP.glob("deep_*"):
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
                cleaned += 1
        except Exception:
            continue
    return cleaned
