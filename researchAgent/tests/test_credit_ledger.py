"""The Geoapify credit ledger (research/credit_ledger.py) and how distance_matrix uses it. Each test gets an empty ledger
(see conftest.py). Geoapify is faked, so no network and no credits."""
import json, os, runpy, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from research import core, credit_ledger as L, distances as D, sources
from research.core import ApiError
from research.security.fetch_guard import FetchResult

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PTS = [(48.0 + i * 0.001, 2.0 + i * 0.002) for i in range(60)]


@pytest.fixture
def net(tmp_path, monkeypatch):
    """A fake Geoapify behind the real cache. `net.calls` lists the requests that really went out."""
    monkeypatch.setenv("TRAVAI_ALLOW_NETWORK", "1")
    monkeypatch.setattr(core, "HTTP_CACHE", str(tmp_path / "http"))
    monkeypatch.setattr(core, "_TTL", None)
    monkeypatch.setattr(core, "ENV", {"GEOAPIFY_API_KEY": "key-123456"})
    monkeypatch.delenv("GEOAPIFY_DAILY_CREDITS", raising=False)
    monkeypatch.delenv("GEOAPIFY_CREDIT_RESERVE", raising=False)
    calls = []

    def fake(url, **kw):
        calls.append(json.loads(kw["body"]))
        b = calls[-1]
        s, t = len(b["sources"]), len(b["targets"])
        grid = [[{"distance": 500.0, "time": 400.0} for _ in range(t)] for _ in range(s)]
        return FetchResult(url, 200, json.dumps({"sources_to_targets": grid}).encode())

    monkeypatch.setattr(core, "guarded_fetch", fake)
    return calls


def test_record_and_totals_per_day_including_corrections():
    L.record(100, "matrix")
    L.record(50, "manual", note="a teammate")
    L.record(-20, "manual", note="dashboard says less")
    assert L.spent() == 130
    other_day = {"ts": "x", "day": "2020-01-01", "credits": 999, "kind": "matrix"}
    with open(L.LEDGER_PATH, "a") as f:
        f.write(json.dumps(other_day) + "\n")
    assert L.spent() == 130 and L.spent("2020-01-01") == 999            # a new day starts from zero
    assert L.summary()["by_kind"] == {"matrix": 100, "manual": 30}


def test_a_torn_or_hand_edited_line_does_not_break_the_ledger():
    L.record(10)
    with open(L.LEDGER_PATH, "a") as f:
        f.write('{"day": "oops\nnot json\n')
    L.record(5)
    assert L.spent() == 15


def test_reserve_and_limit_settings(monkeypatch):
    assert L.daily_limit() == 3000 and L.reserve() == 500 and L.available_for_matrices() == 2500
    monkeypatch.setenv("GEOAPIFY_DAILY_CREDITS", "1000")
    monkeypatch.setenv("GEOAPIFY_CREDIT_RESERVE", "100")
    L.record(850)
    assert L.available_for_matrices() == 50
    assert L.can_spend(50) == (True, "") and L.can_spend(51)[0] is False
    assert "850" in L.can_spend(51)[1] and "100 held back" in L.can_spend(51)[1]
    monkeypatch.setenv("GEOAPIFY_DAILY_CREDITS", "lots")
    with pytest.raises(RuntimeError, match="whole number"):
        L.daily_limit()


def test_a_real_request_is_recorded_once_and_a_replay_records_nothing(net):
    first = D.distance_matrix(PTS[:3], "walk")
    assert first["method"] == "road" and first["credits_used"] == 9 and L.spent() == 9 and len(net) == 1
    again = D.distance_matrix(PTS[:3], "walk")
    assert again["credits_used"] == 0 and L.spent() == 9 and len(net) == 1 and "no credits spent" in again["note"]
    row = json.loads(open(L.LEDGER_PATH).read().splitlines()[0])
    assert row["kind"] == "matrix" and row["credits"] == 9 and row["mode"] == "walk" and row["cells"] == 9


def test_a_chunked_matrix_records_each_request(net):
    m = D.distance_matrix(PTS[:32], "walk", max_credits=500)
    assert m["method"] == "road" and len(net) == 4
    assert L.spent() == m["credits_used"] == D.estimate_credits(32, 32) == 373
    assert len(open(L.LEDGER_PATH).read().splitlines()) == 4


def test_cached_blocks_do_not_count_toward_the_per_call_cap(net):
    D.distance_matrix(PTS[:32], "walk", max_credits=500)
    spent = L.spent()
    again = D.distance_matrix(PTS[:32], "walk", max_credits=10)         # would be refused if cached blocks were charged
    assert again["method"] == "road" and again["credits_used"] == 0 and L.spent() == spent


def test_only_the_uncached_part_is_charged(net):
    D.distance_matrix(PTS[:32], "walk", max_credits=500)
    before = L.spent()
    m = D.distance_matrix(PTS[:33], "walk", max_credits=500)            # the 31x31 block is cached; the other three are new
    assert m["method"] == "road" and m["credits_used"] == 62 + 62 + 4 and L.spent() == before + 128   # 31x2, 2x31, 2x2


def test_refuses_to_spend_into_the_reserve_and_makes_no_request(net):
    L.record(2450, "manual", note="spent elsewhere")                    # 3000 - 500 reserve - 2450 = 50 left
    big = D.distance_matrix(PTS[:20], "walk")                           # 20 x 20 costs 200
    assert big["method"] == "estimate" and "daily Geoapify credit limit" in big["note"] and net == []
    assert "50 are left" in big["note"] and L.spent() == 2450
    small = D.distance_matrix(PTS[:5], "walk")                          # 25 credits fits
    assert small["method"] == "road" and L.spent() == 2475


def test_replays_still_work_when_the_day_is_spent(net):
    D.distance_matrix(PTS[:5], "walk")
    L.record(5000, "manual")
    replay = D.distance_matrix(PTS[:5], "walk")
    assert replay["method"] == "road" and replay["credits_used"] == 0


def test_a_failure_part_way_keeps_what_was_really_spent(net, monkeypatch):
    real = core.guarded_fetch
    n = {"i": 0}
    def flaky(url, **kw):
        n["i"] += 1
        return real(url, **kw) if n["i"] == 1 else FetchResult(url, 402, b'{"message":"quota"}')
    monkeypatch.setattr(core, "guarded_fetch", flaky)
    m = D.distance_matrix(PTS[:32], "walk", max_credits=500)
    assert m["method"] == "estimate" and "ApiError" in m["note"]
    assert L.spent() == 310 == m["credits_used"]                        # the 31x31 block went through; the rest did not


def test_estimates_and_transit_never_touch_the_ledger(net):
    D.distance_matrix(PTS[:5], "transit")
    D.distance_matrix(PTS[:5], "walk", use_roads=False)
    assert L.spent() == 0 and net == []


def test_credits_cli_add_show_and_history(capsys, monkeypatch):
    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["credits.py", *args])
        runpy.run_path(os.path.join(ROOT, "scripts", "credits.py"), run_name="__main__")
        return capsys.readouterr().out
    assert "recorded 391 credits as manual" in cli("add", "391", "--note", "live tests")
    out = cli("show")
    assert "391 of 3000" in out and "still available for distance matrices: 2109" in out and "Not counted" in out
    assert L.today() in cli("history")
