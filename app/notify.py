"""Desktop toast notifications (silent-fail: never break the pipeline)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .config import ROOT, load_config

_TOOLS = ROOT / "tools" / "notify.ps1"


def _ps_args(title: str, message: str, percent: float | None,
             progress_text: str, status: str) -> list[str]:
    args = [
        "-ExecutionPolicy", "Bypass", "-NoProfile", "-File", str(_TOOLS),
        "-Title", title,
    ]
    if message:
        args += ["-Message", message]
    if percent is not None:
        args += ["-Percent", f"{max(0.0, min(100.0, float(percent))):.1f}"]
    if progress_text:
        args += ["-ProgressText", progress_text]
    if status:
        args += ["-Status", status]
    return args


def toast(title: str, message: str = "", percent: float | None = None,
          progress_text: str = "", status: str = "") -> bool:
    """Fire a Windows toast. Returns True on best-effort success."""
    cfg = load_config()
    if not getattr(cfg, "notify", None) or not cfg.notify.enabled:
        return False
    try:
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        r = subprocess.run(
            ["powershell", *_ps_args(title, message, percent,
                                     progress_text, status)],
            capture_output=True, timeout=30, creationflags=flags)
        return r.returncode == 0
    except Exception:
        return False


def sweep_start(planned_reels: int) -> None:
    toast("Reel Sweep started",
          f"~{planned_reels} reels planned today — keep the laptop on for now.",
          percent=0, progress_text="0%", status="starting up")


def sweep_progress(done_today: int, target: int, quota_left: int,
                   eta_h: float | None) -> None:
    pct = max(0.0, min(100.0, done_today * 100.0 / max(1, target)))
    if eta_h is not None and eta_h >= 0:
        h, m = int(eta_h), int(round((eta_h - int(eta_h)) * 60))
        status = f"{h}h {m:02d}m left today"
        if eta_h <= 0.05:
            status = "wrapping up…"
    else:
        status = "estimating…"
    toast("Reel Sweep — running",
          f"{done_today}/{target} reels · {quota_left} calls left · "
          f"keep laptop on a bit more",
          percent=pct, progress_text=f"{int(pct)}%", status=status)


def day_done(resume_note: str) -> None:
    toast("Reel Sweep — day complete ✔",
          f"Quota exhausted. You can close the laptop now. {resume_note}",
          percent=100.0, progress_text="100%", status="see you tomorrow")


def all_done() -> None:
    toast("Library fully organized 🎉",
          "All saved reels are categorized. No further sweeps needed.",
          percent=100.0, progress_text="100%", status="complete")


def sweep_error(note: str) -> None:
    toast("Reel Sweep hit an error",
          f"{note[:120]} — will retry next cycle.", percent=None)
