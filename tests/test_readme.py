"""The README's numbers, worked out again from results/.

  python tests/test_readme.py
"""
import json
import pathlib
from decimal import ROUND_HALF_UP, Decimal

ROOT = pathlib.Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def load(name):
    return json.loads((ROOT / "results" / f"{name}.json").read_text(encoding="utf-8"))


def one(x):
    """one decimal place, with halves going up"""
    return str(Decimal(str(x)).quantize(Decimal("0.1"), ROUND_HALF_UP))


def pct(x):
    return "0%" if x == 0 else f"{x:.2f}%" if x < 0.1 else f"{one(x)}%"


def wait(seconds):
    return f"{seconds / 60:.0f} min" if seconds >= 60 else f"{seconds:.0f} s"


throttle, fleet, backlog = load("throttle"), load("fleet"), load("backlog")
modes = list(throttle["modes"].values())
lost = {(s, r["fleet"]): r["lost_pct"] for s, rows in fleet["schedules"].items() for r in rows}
kept = {(key, r["fleet"]): r for key, rows in backlog["results"].items() for r in rows}

quotes = [f"| {m['delivered']} | {m['lost']} | {m['attempts']} | {m['seconds']:.1f} s |" for m in modes]
quotes.append(f"Without retries {modes[0]['refused'] / modes[0]['sent']:.0%} got refused.")
for n in (25, 50, 100, 200, 400, 1200, 1500):
    quotes.append(f"| {n:,} | " + " | ".join(pct(lost[s, n]) for s in ("synced", "spread_30", "spread_300")) + " |")
quotes += [
    f"{pct(lost['synced', 25])} are lost at 25 sensors, {pct(lost['synced', 100])} at 100 and {pct(lost['synced', 1500])} at 1,500.",
    f"then {pct(lost['spread_30', 200])} at 200 and {pct(lost['spread_30', 1500])} at 1,500.",
    f"then {pct(lost['spread_300', 1200])} at 1,200 and {pct(lost['spread_300', 1500])} at 1,500.",
]
for c in fleet["check"]:
    real = sum(c["real_lost_pct"]) / len(c["real_lost_pct"])
    if (c["schedule"], c["fleet"]) == ("synced", 100):
        quotes.append(f"100 at :00 lost about {real:.0f}% for real against {c['sim_lost_pct']:.1f}% simulated")
    if (c["schedule"], c["fleet"]) == ("spread_30", 200):
        quotes.append(f"200 over 30 s lost about {real:.1f}% against {c['sim_lost_pct']:.1f}%")
for label, s, n in (("50 at :00", "synced", 50), ("100 at :00", "synced", 100), ("200 at :00", "synced", 200),
                    ("200 over 30 s", "spread_30", 200), ("1,500 over 5 min", "spread_300", 1500)):
    drop, hold, batch = (kept[f"{policy}/{s}", n] for policy in ("drop", "hold", "batch"))
    quotes.append(f"| {label} | {one(drop['dropped_pct'])}% | {one(hold['held_at_end_pct'])}% | "
                  f"{one(batch['held_at_end_pct'])}% | {wait(batch['delay_p50'])} |")


def pile(key, n):
    """readings each sensor still holds after the last round"""
    return kept[key, n]["held_by_round"][-1] / n


def left(key, n):
    return f"{one(kept[key, n]['held_at_end_pct'])}%"


quotes += [
    f"200 sensors climb to {pile('hold/synced', 200):.1f} each and 100 sensors climb to {pile('hold/synced', 100):.1f}",
    f"200 sensors climb to {pile('batch/synced', 200):.1f} and are still creeping up",
    f"100 sensors level off at about {pile('batch/synced', 100):.1f}.",
    f"100 sensors at :00 go from {left('hold/synced', 100)} unsent to {left('batch/synced', 100)}",
    f"only used {kept['batch/synced', 100]['cap_used_pct']:g}% of the limit",
    f"1,500 batched sensors spread over 5 minutes end with {left('batch/spread_300', 1500)} unsent.",
]

restart = load("restart")
mem, disk = restart["outage"]["memory"], restart["outage"]["disk"]
k, ms = restart["kills"], restart["write_ms"]


def drop(at):
    """readings waiting just before the restart at hour `at`, all of which memory forgets"""
    return [n for h, n in mem["timeline"] if h <= at][-1]


quotes += [
    f"losing {drop(mem['restart_hours'][0])} and then {drop(mem['restart_hours'][1])} readings, "
    f"and {mem['stored']} of {mem['taken']} arrive.",
    f"it climbs to {max(dict(disk['timeline']).values())} and all {disk['stored']} arrive.",   # as charted, after each send
    f"kills the script {k['disk']['kills']} times at random",
    f"one save took {ms['default']} ms",
    f"and {ms['disk']} ms with a write ahead log",
]
for label, key in (("In memory", "memory"), ("File, SQLite's default journal", "default"),
                   ("File, write ahead log", "disk")):
    quotes.append(f"| {label} | {k[key]['taken']:,} | {k[key]['lost']:,} | {k[key]['written_twice']:,} |")
# the README says a file only ever lost readings it was part way through writing
assert all(k[key]["lost"] == k[key]["lost_before_saved"] for key in ("default", "disk"))

missing = [q for q in quotes if q not in README]
assert not missing, "\n".join(["README doesn't match results/:"] + missing)
print(f"readme matches the saved results ({len(quotes)} lines)")
