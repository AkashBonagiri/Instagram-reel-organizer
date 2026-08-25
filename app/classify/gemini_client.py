"""Gemini client with a multi-key quota pool.

- Keys come from GEMINI_API_KEYS (comma-separated) with GEMINI_API_KEY as
  legacy fallback. Each key gets a soft daily budget (per_key_daily_cap);
  usage persists in the key_usage ledger so restarts don't reset budgets.
- Rotation: soft-cap hit -> next key; hard 429 (daily/RPM) -> smart handling:
  short RPM sleeps on the same key, daily-limit -> rotate immediately.
- Model fallback chain applies after all keys had a shot at the primary model.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date

from rich.console import Console

from ..config import load_config
from .. import db

console = Console()

FALLBACK_MODELS = ["gemini-flash-latest"]
TRANSIENT_RETRY_DELAYS = [4, 8]     # per key+model, for network/503 blips
RPM_SLEEP_CAP = 45                  # max seconds to honor a per-minute 429


class QuotaExhausted(Exception):
    pass


class GeminiError(Exception):
    pass


_clients: dict[str, object] = {}


def _client_for(key: str):
    if key not in _clients:
        from google import genai
        _clients[key] = genai.Client(api_key=key)
    return _clients[key]


def _pool_keys(cfg) -> list[str]:
    keys = [k.strip() for k in (cfg.gemini_api_keys or "").split(",") if k.strip()]
    if not keys and cfg.gemini_api_key and cfg.gemini_api_key != "PASTE_YOUR_KEY_HERE":
        keys = [cfg.gemini_api_key]
    return keys


class KeyPool:
    def __init__(self):
        self.cfg = load_config()
        self.keys = _pool_keys(self.cfg)
        self.cap = self.cfg.classify.per_key_daily_cap

    def usage_today(self) -> list[int]:
        u = [0] * len(self.keys)
        for r in db.all("SELECT key_idx, calls FROM key_usage WHERE day=?",
                        (date.today().isoformat(),)):
            if 0 <= r["key_idx"] < len(u):
                u[r["key_idx"]] = int(r["calls"])
        return u

    def record(self, idx: int, amount: int = 1) -> None:
        with db.closing_conn() as conn:
            conn.execute(
                "INSERT INTO key_usage(day, key_idx, calls) VALUES(?,?,?)"
                " ON CONFLICT(day, key_idx) DO UPDATE SET calls=calls+?",
                (date.today().isoformat(), idx, amount, amount))

    def available(self) -> list[tuple[int, str]]:
        u = self.usage_today()
        return [(i, k) for i, k in enumerate(self.keys) if u[i] < self.cap]

    def quota_left(self) -> int:
        return sum(max(0, self.cap - u) for u in self.usage_today())

    def total_daily_budget(self) -> int:
        return len(self.keys) * self.cap


def quota_left() -> int:
    pool = KeyPool()
    if not pool.keys:
        return 0
    return pool.quota_left()


def _is_transient(msg: str) -> bool:
    low = msg.lower()
    return ("getaddrinfo" in low or "connection" in low or "timeout" in low
            or "503" in msg or "unavailable" in low)


def _is_rpm_429(msg: str) -> float | None:
    """Per-minute style limit with a small retry hint -> seconds to sleep."""
    m = re.search(r"retry in\s*([\d.]+)\s*s", msg.lower())
    if m and "resource_exhausted" in msg.lower():
        secs = float(m.group(1))
        if secs <= RPM_SLEEP_CAP:
            return secs + 1.0
    return None


def _looks_daily_drain(msg: str) -> bool:
    low = msg.lower()
    if "free_tier_requests" in low or "per day" in low:
        return True
    m = re.search(r"retry in\s*([\d.]+)\s*(?:s|seconds)", low)
    if "resource_exhausted" in low:
        return m is None or float(m.group(1)) > RPM_SLEEP_CAP
    return False


def call_json(prompt_parts: list, schema: dict | None,
              temperature: float | None = None,
              system: str | None = None, model_override: str | None = None) -> dict:
    """One billed call from the pool. Rotates keys; returns parsed JSON."""
    from google.genai import types
    cfg = load_config()
    pool = KeyPool()
    if not pool.keys:
        raise QuotaExhausted("no GEMINI_API_KEYS configured in .env")
    if not pool.available():
        raise QuotaExhausted(
            f"all {len(pool.keys)} key(s) exhausted today "
            f"({pool.total_daily_budget()} call budget) — resuming tomorrow")

    primary = model_override or cfg.classify.model
    models = [primary] + FALLBACK_MODELS
    temperature = temperature if temperature is not None else cfg.classify.temperature

    def _gen_config():
        kw: dict = {"temperature": temperature}
        if schema is not None:
            kw["response_mime_type"] = "application/json"
            kw["response_schema"] = schema
        if system:
            kw["system_instruction"] = system
        return types.GenerateContentConfig(**kw)

    last_err: Exception | None = None
    drained_keys: set[int] = set()
    attempted_any = False

    for model in models:
        # (re)snapshot usable keys: under soft cap AND not live-drained
        u = pool.usage_today()
        usable = [(i, k) for i, k in enumerate(pool.keys)
                  if i not in drained_keys and u[i] < pool.cap]
        if not usable:
            break

        for idx, key in usable:
            client = _client_for(key)
            rpm_retries = 0
            blip_retries = 0
            while True:
                try:
                    resp = client.models.generate_content(
                        model=model, contents=prompt_parts,
                        config=_gen_config())
                    pool.record(idx)
                    txt = (resp.text or "").strip()
                    attempted_any = True
                    try:
                        return json.loads(txt)
                    except json.JSONDecodeError:
                        return json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
                except Exception as e:  # noqa: BLE001
                    msg = str(e)
                    last_err = e
                    rpm = _is_rpm_429(msg)
                    if _looks_daily_drain(msg):
                        drained_keys.add(idx)
                        console.print(f"[yellow]key#{idx + 1} daily-drained "
                                      f"-> rotating[/]")
                        break                        # next key, same model
                    if rpm is not None and rpm_retries < 2:
                        rpm_retries += 1
                        console.print(f"[yellow]key#{idx + 1} rpm-limited, "
                                      f"sleeping {rpm:.0f}s[/]")
                        time.sleep(rpm)
                        continue                     # same key+model
                    if _is_transient(msg) and blip_retries < len(TRANSIENT_RETRY_DELAYS):
                        time.sleep(TRANSIENT_RETRY_DELAYS[blip_retries])
                        blip_retries += 1
                        continue                     # same key+model
                    raise GeminiError(f"{model}: {msg}") from e

    m = str(last_err or "")
    if not pool.available() or not attempted_any:
        raise QuotaExhausted(
            f"all {len(pool.keys)} key(s) drained today "
            f"(budget {pool.total_daily_budget()} calls): {m[:120]}") from last_err
    raise GeminiError(f"all keys/models failed: {m[:200]}") from last_err
