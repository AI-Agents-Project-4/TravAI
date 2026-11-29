"""Geoapify credit ledger. Usage:
  credits.py show                        today's recorded spend, what is left for matrices, spend by kind
  credits.py add N [--kind K] [--note T] record N credits (negative to correct). Use it for what teammates spent, other
                                         Geoapify calls we do not count, or to match the dashboard once it updates.
  credits.py history [DAYS]              recorded spend per day, default last 7
The ledger is research/../credit_ledger.jsonl (gitignored, this machine only). See research/credit_ledger.py."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from research import credit_ledger as L


def main():
    a = sys.argv[1:]
    cmd = a[0] if a else "show"
    if cmd == "show":
        s = L.summary()
        print(f"{s['day']} (UTC): {s['spent']:g} of {s['daily_limit']} credits recorded on this machine")
        print(f"  held back for other Geoapify calls: {s['reserve']}")
        print(f"  still available for distance matrices: {s['available_for_matrices']:g}")
        for k, v in sorted(s["by_kind"].items()):
            print(f"  {k}: {v:g}")
        print("  Not counted: places/geocode/routing calls, and other machines using the same key.")
    elif cmd == "add":
        if len(a) < 2:
            sys.exit("usage: credits.py add N [--kind K] [--note TEXT]")
        n = float(a[1])
        kind = a[a.index("--kind") + 1] if "--kind" in a else "manual"
        note = a[a.index("--note") + 1] if "--note" in a else None
        L.record(n, kind, note)
        print(f"recorded {n:g} credits as {kind}. Today: {L.spent():g}")
    elif cmd == "history":
        days = int(a[1]) if len(a) > 1 else 7
        by = {}
        for r in L._rows():
            by[r["day"]] = by.get(r["day"], 0) + r.get("credits", 0)
        for d in sorted(by)[-days:]:
            print(f"{d}: {by[d]:g}")
    else:
        sys.exit(__doc__)


main()
