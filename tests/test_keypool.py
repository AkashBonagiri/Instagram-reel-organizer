"""KeyPool mechanics test: forced mini-cap rotation without real API calls."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.classify import gemini_client as gc


class FakeCfg:
    gemini_api_keys = "KEY_A,KEY_B,KEY_C,KEY_D"

    class classify:  # noqa: N801
        per_key_daily_cap = 3
        model = "fake-model"
        temperature = 0.5


def fake_load_config():
    return FakeCfg()


gc.load_config = fake_load_config

# simulate 4 keys, pre-existing ledger usage 3/3 for key#1 (soft cap reached)
gc.db.all = lambda sql, args=(): (
    [{"key_idx": 0, "calls": 3}] if "key_usage" in sql else [])
recorded = []
gc.db.closing_conn = lambda: _FakeCtx()


class _FakeCtx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a):
        recorded.append(a)
        return _FakeRow()


class _FakeRow:
    def __getitem__(self, k):
        return 0


pool = gc.KeyPool()
print("keys:", len(pool.keys), "| cap:", pool.cap)
print("usage_today:", pool.usage_today())
avail = [i for i, _ in pool.available()]
print("available idx:", avail, "(expect [1,2,3] — key#1 over soft cap)")
assert avail == [1, 2, 3], "soft-cap exclusion failed"

# exhaust everything -> call_json must raise QuotaExhausted before any API hit
calls = {"n": 0}


class FakeClient:
    class models:
        @staticmethod
        def generate_content(**kw):
            calls["n"] += 1
            raise RuntimeError(
                "429 RESOURCE_EXHAUSTED ... generate_content_free_tier_requests, "
                "limit: 20, Please retry in 30.5s")


gc._client_for = lambda key: FakeClient()
FakeCfg.classify.per_key_daily_cap = 0   # nothing under soft cap
try:
    gc.call_json(["x"], None)
    print("FAIL: expected QuotaExhausted")
except gc.QuotaExhausted as e:
    print("PASS: all-drained raises QuotaExhausted |", str(e)[:60])
print("api calls made (expect 0):", calls["n"])

# live-429 rotation: cap back to 3, all fresh; every call returns daily-drain
FakeCfg.classify.per_key_daily_cap = 3
rotated_to: list[int] = []
orig_client_for = gc._client_for


def draining_client(key):
    idx = pool.keys.index(key) if key in pool.keys else -1
    rotated_to.append(idx)

    class M:
        @staticmethod
        def generate_content(**kw):
            raise RuntimeError("429 RESOURCE_EXHAUSTED. quota exceeded, "
                               "generate_content_free_tier_requests limit: 25")
    class C:
        models = M
    return C()


gc._client_for = draining_client
gc.time.sleep = lambda s: None
try:
    gc.call_json(["x"], None)
    print("FAIL: expected exhaustion after rotating through 4 keys")
except gc.QuotaExhausted:
    print("PASS: rotated through keys until drained; rotation order:",
          sorted(set(rotated_to)))
assert set(rotated_to) == {1, 2, 3}, f"unexpected rotation set {set(rotated_to)}"
# (key#1 correctly absent: its ledger usage already hit the soft cap)

print("\nALL KEYPOOL MECHANICS PASS")
