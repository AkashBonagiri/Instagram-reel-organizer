from __future__ import annotations

import os
import subprocess
import sys

from rich.console import Console
from rich.table import Table

from .config import ROOT, load_config, DIR_TMP
from . import db

console = Console()

EXPECTED_CACHE = {
    "PIP_CACHE_HOME": ROOT / ".cache" / "pip",
    "HF_HOME": ROOT / ".cache" / "huggingface",
    "TORCH_HOME": ROOT / ".cache" / "torch",
    "XDG_CACHE_HOME": ROOT / ".cache" / "xdg",
    "TMP": DIR_TMP,
    "TEMP": DIR_TMP,
}

HEAVY_IMPORTS = [
    ("httpx", "httpx"), ("bs4", "bs4"), ("lxml", "lxml"), ("yt_dlp", "yt-dlp"),
    ("PIL", "Pillow"), ("numpy", "numpy"), ("rapidocr_onnxruntime", "RapidOCR"),
    ("open_clip", "open_clip"), ("torch", "torch"), ("faster_whisper", "faster-whisper"),
    ("sklearn", "scikit-learn"), ("google.genai", "google-genai"),
    ("fastapi", "fastapi"), ("uvicorn", "uvicorn"), ("jinja2", "jinja2"),
    ("typer", "typer"), ("rich", "rich"), ("pydantic_settings", "pydantic-settings"),
]


def _run_doctor() -> int:
    cfg = load_config()
    table = Table(title="app doctor — environment check", show_lines=False)
    table.add_column("Check", style="cyan", no_wrap=True)
    table.add_column("Result")
    failures = 0

    # 1. python version
    v = sys.version_info
    ok = (v.major, v.minor) in ((3, 12), (3, 13), (3, 14))
    if not ok:
        failures += 1
    table.add_row("python", f"[{'green' if ok else 'red'}]{v.major}.{v.minor}.{v.micro}[/]")

    # 2. heavy imports
    missing = []
    for mod, pkg in HEAVY_IMPORTS:
        try:
            __import__(mod)
        except Exception:
            missing.append(pkg)
    if missing:
        failures += 1
        table.add_row("imports", f"[red]MISSING: {', '.join(missing)}[/]")
    else:
        table.add_row("imports", f"[green]all {len(HEAVY_IMPORTS)} packages OK[/]")

    # 3. ffmpeg
    ff = str(cfg.runtime.ffmpeg_bin)
    try:
        out = subprocess.run([ff, "-version"], capture_output=True, text=True, timeout=15)
        first = (out.stdout or "").splitlines()[0] if out.stdout else "no output"
        table.add_row("ffmpeg", f"[green]{first[:60]}[/]")
    except Exception as e:
        failures += 1
        table.add_row("ffmpeg", f"[red]FAILED: {e}[/]")

    # 4. D-drive cache redirection
    bad = {k: os.environ.get(k, "<unset>") for k, p in EXPECTED_CACHE.items()
           if os.environ.get(k) != str(p)}
    if bad:
        table.add_row("D-drive caches",
                      "[yellow]not all redirected — launch via run.ps1[/]\n"
                      + "\n".join(f"  {k}={v}" for k, v in bad.items()))
    else:
        table.add_row("D-drive caches", "[green]all 6 redirected to D:\\ReelOrganizer\\[/]")

    # 5. database
    try:
        db.init_schema()
        with db.closing_conn() as conn:
            n_tables = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        table.add_row("database", f"[green]init OK ({n_tables} tables)[/]")
    except Exception as e:
        failures += 1
        table.add_row("database", f"[red]FAILED: {e}[/]")

    # 6. gemini key pool
    from .classify.gemini_client import KeyPool
    pool = KeyPool()
    if not pool.keys:
        failures += 1
        table.add_row("gemini keys", "[red]none configured in .env[/]")
    else:
        u = pool.usage_today()
        chips = " ".join(f"#{i + 1}:{used}/{pool.cap}" for i, used in enumerate(u))
        table.add_row("gemini keys", f"[green]{len(pool.keys)} loaded[/] · {chips}")

    # 7. cookies file (tier-1)
    ck = cfg.tier1.cookies_path
    if ck.exists():
        head = ck.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
        looks_ok = bool(head) and head[0].startswith("# Netscape")
        has_sess = "sessionid" in ck.read_text(encoding="utf-8", errors="replace")
        if looks_ok and has_sess:
            table.add_row("tier-1 cookies", f"[green]{ck.name} valid format[/]")
        else:
            table.add_row("tier-1 cookies", "[yellow]file exists but not valid Netscape/sessionid[/]")
    else:
        table.add_row("tier-1 cookies", "[yellow]not set — Tier-1 disabled until provided[/]")

    console.print(table)
    if failures == 0:
        console.print("[bold green]RESULT: PASS[/]")
        return 0
    console.print(f"[bold red]RESULT: {failures} failure(s)[/]")
    return 1


def main() -> None:
    raise SystemExit(_run_doctor())


if __name__ == "__main__":
    main()
