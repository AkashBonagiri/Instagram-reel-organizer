from __future__ import annotations

import os
import yaml
from pathlib import Path
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo/install root: auto-detected from this file's location so clones work
# anywhere. Override with the REEL_ROOT environment variable if needed.
ROOT = Path(os.environ.get("REEL_ROOT") or Path(__file__).resolve().parents[1])
CONFIG_PATH = ROOT / "config.yaml"
DB_PATH = ROOT / "data" / "catalog.db"


class Tier0Cfg(BaseModel):
    delay_s: list[float] = Field(default_factory=lambda: [20.0, 35.0])
    max_retries: int = 3


class Tier1Cfg(BaseModel):
    enabled: bool = True
    daily_cap: int = 120
    delay_s: list[float] = Field(default_factory=lambda: [30.0, 60.0])
    cookies_path: Path = ROOT / "config" / "cookies.txt"


class VideoPassCfg(BaseModel):
    mode: str = "targeted"
    n_frames: int = 6
    whisper_model: str = "small"


class DeepCfg(BaseModel):
    enabled: bool = True
    daily_cap: int = 150


class NotifyCfg(BaseModel):
    enabled: bool = True
    update_minutes: float = 15.0
    daily_target_reels: int = 330


class ClassifyCfg(BaseModel):
    model: str = "gemini-flash-lite-latest"
    votes: int = 3
    temperature: float = 0.7
    conf_threshold: float = 0.75
    unanimous_auto_accept: bool = True
    daily_cap: int = 2000          # absolute safety ceiling across the pool
    per_key_daily_cap: int = 250   # soft budget per API key (rotation trigger)
    prompt_version: str = "v3"


class WebCfg(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8321


class RuntimeCfg(BaseModel):
    ffmpeg_bin: Path = ROOT / "runtime" / "ffmpeg" / "bin" / "ffmpeg.exe"


class AppConfig(BaseSettings):
    gemini_api_key: str = ""
    gemini_api_keys: str = ""      # comma-separated pool; overrides single key
    dash_token: str = ""           # optional dashboard gate for non-localhost use
    tier0: Tier0Cfg = Tier0Cfg()
    tier1: Tier1Cfg = Tier1Cfg()
    video_pass: VideoPassCfg = VideoPassCfg()
    deep: DeepCfg = DeepCfg()
    notify: NotifyCfg = NotifyCfg()
    classify: ClassifyCfg = ClassifyCfg()
    web: WebCfg = WebCfg()
    runtime: RuntimeCfg = RuntimeCfg()

    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_prefix="", extra="ignore")


def load_config() -> AppConfig:
    data: dict = {}
    if CONFIG_PATH.exists():
        data = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    return AppConfig(**data)


# media subfolders (fixed layout)
DIR_IMPORTS = ROOT / "imports"
DIR_THUMBS = ROOT / "media" / "thumbs"
DIR_KEYFRAMES = ROOT / "media" / "keyframes"
DIR_OCR = ROOT / "derived" / "ocr"
DIR_TRANSCRIPTS = ROOT / "derived" / "transcripts"
DIR_VECTORS = ROOT / "data" / "vectors"
DIR_LOGS = ROOT / "logs"
DIR_TMP = ROOT / ".tmp"
