"""Backlog test: if a sensor keeps the readings the API refused and sends them again next round,
does a synced fleet catch up, or does the backlog keep growing?

The fleet test ran one 5 minute round, and a reading that ran out of retries was gone. Here every
sensor holds on to refused readings and runs for ROUNDS rounds in a row. Each round it adds its new
reading to the end of its queue and sends the queue oldest first, one request per reading, with
the usual retries. When a reading runs out of retries the sensor stops for that round and tries
again at its next slot. A sensor that is still working through its queue when its next slot comes
just adds the new reading to the end.

Two policies are compared on the same simulated clock and the same TokenBucket as the fleet test:

  drop   a reading that runs out of retries is thrown away (what the simulator does today)
  hold   it stays in the sensor's queue, up to HOLD_MAX readings, then the oldest is dropped

  python -m experiments.backlog_experiment
  python chart_backlog.py
"""
import collections, heapq, json, pathlib, random, time

import sensor_sim
from experiments.fleet_experiment import BASE, CAP, PERIOD, RETRIES, SCHEDULES, offsets
from throttle import TokenBucket, limits_from_template

ROUNDS = 24            # two hours of 5 minute rounds
HOLD_MAX = 288         # a day of readings; more than any queue reaches in 24 rounds
FLEETS = [25, 50, 100, 200, 400, 800, 1200, 1500]
SEEDS = 10


def simulate(schedule, n, seed, rate, burst, hold=True, rounds=ROUNDS):
    """Run `rounds` reporting rounds back to back. Returns totals plus per round counts."""
    rng, now = random.Random(seed), [0.0]
    bucket = TokenBucket(rate, burst, clock=lambda: now[0])
    queues = [collections.deque() for _ in range(n)]   # each item is the time the reading was due
    busy = [False] * n
    events, seq = [], 0                                 # (time, tiebreak, kind, sensor, attempt)
    for i, off in enumerate(offsets(schedule, n)):
        for k in range(rounds):
            heapq.heappush(events, (k * PERIOD + off, seq, "new", i, 0)); seq += 1
    delivered, dropped, requests, delays = 0, 0, 0, []
    per_round = [{"requests": 0, "delivered": 0, "dropped": 0} for _ in range(rounds)]
    held_at_round_end, next_mark = [], PERIOD

    def push(t, kind, s, attempt):
        nonlocal seq
        heapq.heappush(events, (t, seq, kind, s, attempt)); seq += 1

    end = rounds * PERIOD
    while events and events[0][0] < end:   # stop the clock after the last round
        t, _, kind, s, attempt = heapq.heappop(events)
        while t >= next_mark and len(held_at_round_end) < rounds:
            held_at_round_end.append(sum(len(q) for q in queues)); next_mark += PERIOD
        now[0] = t
        rnd = int(t // PERIOD)
        if kind == "new":
            queues[s].append(t)
            if len(queues[s]) > HOLD_MAX:
                queues[s].popleft(); dropped += 1; per_round[rnd]["dropped"] += 1
            if not busy[s]:
                busy[s] = True
                push(t, "send", s, 0)
            continue
        requests += 1; per_round[rnd]["requests"] += 1
        if bucket.take():
            delays.append(t - queues[s].popleft())
            delivered += 1; per_round[rnd]["delivered"] += 1
            if queues[s]:
                push(t, "send", s, 0)      # next held reading straight away
            else:
                busy[s] = False
        elif attempt < RETRIES:
            push(t + sensor_sim.backoff(attempt, BASE, CAP, rng), "send", s, attempt + 1)
        else:
            if not hold:
                queues[s].popleft(); dropped += 1; per_round[rnd]["dropped"] += 1
            busy[s] = False                # wait for the next slot, which adds a reading and restarts
    while len(held_at_round_end) < rounds:
        held_at_round_end.append(sum(len(q) for q in queues))
    return {"delivered": delivered, "dropped": dropped, "held_at_end": sum(len(q) for q in queues),
            "requests": requests, "delays": delays, "per_round": per_round, "held": held_at_round_end}


def summarise(runs, n, rate, rounds=ROUNDS):
    readings = n * rounds * len(runs)
    delays = sorted(d for r in runs for d in r["delays"])
    pct = lambda q: round(delays[min(len(delays) - 1, int(q * len(delays)))], 1) if delays else None
    avg = lambda key, k: round(sum(r[key][k] for r in runs) / len(runs), 1)
    return {"fleet": n,
            "delivered_pct": round(100 * sum(r["delivered"] for r in runs) / readings, 2),
            "dropped_pct": round(100 * sum(r["dropped"] for r in runs) / readings, 2),
            "held_at_end_pct": round(100 * sum(r["held_at_end"] for r in runs) / readings, 2),
            "requests_per_delivered": round(sum(r["requests"] for r in runs) / max(1, sum(r["delivered"] for r in runs)), 2),
            "cap_used_pct": round(100 * sum(r["delivered"] for r in runs) / (len(runs) * rounds * rate * PERIOD), 1),
            "delay_p50": pct(0.5), "delay_p95": pct(0.95), "delay_max": pct(1.0),
            "held_by_round": [avg("held", k) for k in range(rounds)],
            "requests_by_round": [round(sum(r["per_round"][k]["requests"] for r in runs) / len(runs), 1) for k in range(rounds)],
            "delivered_by_round": [round(sum(r["per_round"][k]["delivered"] for r in runs) / len(runs), 1) for k in range(rounds)]}


def main():
    rate, burst = limits_from_template()
    out = {"date": time.strftime("%Y-%m-%d"), "cap_rate": rate, "cap_burst": burst, "period_s": PERIOD,
           "rounds": ROUNDS, "hold_max": HOLD_MAX, "retries": RETRIES, "backoff_base_s": BASE,
           "backoff_cap_s": CAP, "seeds": SEEDS, "results": {}}
    for policy in ("drop", "hold"):
        for name in SCHEDULES:
            rows = []
            for n in FLEETS:
                runs = [simulate(name, n, seed, rate, burst, hold=policy == "hold") for seed in range(SEEDS)]
                rows.append(summarise(runs, n, rate))
                r = rows[-1]
                print(f"{policy:4} {name:10} {n:5} sensors  delivered {r['delivered_pct']:6.2f}%  dropped {r['dropped_pct']:5.2f}%  "
                      f"held at end {r['held_at_end_pct']:5.2f}%  cap used {r['cap_used_pct']:5.1f}%  {r['requests_per_delivered']:5.2f} req/delivered  "
                      f"delay p50 {r['delay_p50']} s p95 {r['delay_p95']} s max {r['delay_max']} s")
            out["results"][f"{policy}/{name}"] = rows
    path = pathlib.Path(__file__).resolve().parent.parent / "results"; path.mkdir(exist_ok=True)
    (path / "backlog.json").write_text(json.dumps(out, indent=1))
    print("saved results/backlog.json")


if __name__ == "__main__":
    main()
