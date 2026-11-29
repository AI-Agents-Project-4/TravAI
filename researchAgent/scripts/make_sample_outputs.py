"""Generate sample research outputs for the rest of the team (backend, frontend, demos) with no keys, no CLI, no network.

Usage: make_sample_outputs.py [case-id ...] [--out DIR]

Flights and hotels come from the synthetic generator (research/synthetic.py), so they are visibly fake and safe to
commit. Everything else (places, activities, advisories, transport) replays from the committed cache in
tests/fixtures/, offline. A case the cache cannot answer is reported and skipped, not faked.

Writes <out>/<case-id>.json (default: sample_outputs/) and an index.json listing each case, its status and verdict.
Private keys (_usage, _schema_errors, ...) are dropped, since consumers must not depend on them."""
import json, os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["TRAVAI_SANDBOX_DATA"] = "synthetic"   # explicit choice: never a silent fallback
os.environ.pop("TRAVAI_ALLOW_NETWORK", None)
sys.path.insert(0, ROOT)
from research.agent import run  # noqa: E402


def main():
    args = sys.argv[1:]
    out_dir = os.path.join(ROOT, "sample_outputs")
    if "--out" in args:
        i = args.index("--out")
        out_dir = os.path.abspath(args[i + 1])
        del args[i:i + 2]
    cases = json.load(open(os.path.join(ROOT, "tests", "test_cases.json")))["cases"]
    wanted = args or [c["id"] for c in cases]
    unknown = [w for w in wanted if w not in {c["id"] for c in cases}]
    if unknown:
        sys.exit(f"unknown case id(s): {', '.join(unknown)}")
    os.makedirs(out_dir, exist_ok=True)
    index, failed = [], []
    for case in cases:
        cid = case["id"]
        if cid not in wanted:
            continue
        t = time.time()
        try:
            out = run({**case["input"], "request_id": cid}, offline=True, data_mode_override="sandbox")
        except Exception as e:  # e.g. CacheMiss: this case needs data we do not have
            failed.append((cid, f"{type(e).__name__}: {e}"))
            continue
        errs = out.get("_schema_errors") or []
        out = {k: v for k, v in out.items() if not k.startswith("_")}
        with open(os.path.join(out_dir, cid + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
            f.write("\n")
        fe = out.get("feasibility", {})
        index.append({"id": cid, "status": out.get("status"), "verdict": fe.get("verdict"),
                      "estimated_minimum_total": fe.get("estimated_minimum_total"),
                      "flights": len(out.get("flights", [])), "lodging": len(out.get("lodging", [])),
                      "activities": len(out.get("activities", [])), "gaps": len(out.get("gaps", [])),
                      "schema_errors": len(errs)})
        print(f"{cid}: {out.get('status')} verdict={fe.get('verdict')} schema_errors={len(errs)} ({time.time()-t:.0f}s)")
    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"note": "SYNTHETIC flights and hotels; other data replayed from cache. Regenerate with "
                           "scripts/make_sample_outputs.py", "cases": index}, f, indent=2)
        f.write("\n")
    for cid, why in failed:
        print(f"SKIPPED {cid}: {why}")
    print(f"wrote {len(index)} outputs to {out_dir}")


main()
