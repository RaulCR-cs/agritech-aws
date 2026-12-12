"""Fleet test: how many sensors can the 5 requests a second cap carry, and does it matter when they send?

The throttle test sent one stream of 300 readings. A real farm has many sensors, each sending one
reading every 5 minutes. On average the cap allows 5 x 300 = 1,500 requests per 5 minutes, but if
every sensor's clock says :00 at once they all arrive together. This simulates one 5 minute round
for fleets of different sizes and three send schedules:

  synced     every sensor sends at the start of the period
  spread_30  each sensor sends at its own second in the first 30 s (report_offset with period 30)
  spread_300 each sensor sends at its own second in the full 5 minutes

The cap is the same TokenBucket the local API uses, on a simulated clock, and the retries are the
same backoff the simulator uses (5 retries, 0.2 s base, 5 s cap, full jitter). A small check then
runs real sensors as threads against local_api.py over HTTP to make sure the simulation matches.

  python -m experiments.fleet_experiment
  python chart_fleet.py
"""
import heapq, json, pathlib, random, statistics, threading, time

import local_api  # puts lambda/ on the path, so this import has to come first
import lambda_function as lf
import sensor_sim
from throttle import TokenBucket, limits_from_template

PERIOD = 300
RETRIES, BASE, CAP = 5, 0.2, 5.0
FLEETS = [10, 25, 50, 100, 200, 400, 800, 1200, 1500]
SCHEDULES = {"synced": 0, "spread_30": 30, "spread_300": PERIOD}  # name: seconds the fleet is spread over
SEEDS = 30
CHECK = [("synced", 50), ("synced", 100), ("spread_30", 200)]  # (schedule, fleet) run for real over HTTP
CHECK_REPEATS = 3


def offsets(schedule, n):
    spread = SCHEDULES[schedule]
    ids = [f"sensor-{i:04d}" for i in range(n)]
    return [sensor_sim.report_offset(s, spread) if spread else 0.0 for s in ids]


def simulate(schedule, n, seed, rate, burst):
    """One reporting round on a simulated clock. Returns delivered, lost, requests and delivery delays."""
    rng, now = random.Random(seed), [0.0]
    bucket = TokenBucket(rate, burst, clock=lambda: now[0])
    events = [(t, i, i, 0, t) for i, t in enumerate(offsets(schedule, n))]  # (time, tiebreak, sensor, attempt, due)
    heapq.heapify(events)
    seq, delays, lost, requests = n, [], 0, 0
    while events:
        t, _, s, attempt, due = heapq.heappop(events)
        now[0] = t
        requests += 1
        if bucket.take():
            delays.append(t - due)
        elif attempt == RETRIES:
            lost += 1
        else:
            seq += 1
            heapq.heappush(events, (t + sensor_sim.backoff(attempt, BASE, CAP, rng), seq, s, attempt + 1, due))
    return {"delivered": len(delays), "lost": lost, "requests": requests, "delays": delays}


def summarise(runs, n):
    delays = sorted(d for r in runs for d in r["delays"])
    total = n * len(runs)
    pct = lambda q: round(delays[min(len(delays) - 1, int(q * len(delays)))], 2) if delays else None
    return {"fleet": n, "lost_pct": round(100 * sum(r["lost"] for r in runs) / total, 2),
            "lost_pct_runs": [round(100 * r["lost"] / n, 1) for r in runs],
            "requests_per_reading": round(sum(r["requests"] for r in runs) / total, 2),
            "delay_p50": pct(0.5), "delay_p95": pct(0.95), "delay_max": pct(1.0)}


def real_round(schedule, n):
    """The same round with real threads, real HTTP, the real send() and wall-clock sleeps."""
    srv = local_api.make_server(0, ":memory:", throttle=True)
    srv.socket.listen(512)  # the default backlog of 5 would refuse connections a real API Gateway accepts
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/readings"
    results, start = [None] * n, time.perf_counter() + 0.5  # half a second for every thread to be waiting

    def sensor(i, off):
        r = sensor_sim.reading(f"sensor-{i:04d}", 1_700_000_000)
        time.sleep(max(0, start + off - time.perf_counter()))
        log = []
        results[i] = sensor_sim.send(r, url, RETRIES, BASE, CAP, log=log) + (log,)

    threads = [threading.Thread(target=sensor, args=(i, off)) for i, off in enumerate(offsets(schedule, n))]
    for th in threads: th.start()
    for th in threads: th.join()
    stored = lf._table.db.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
    srv.shutdown(); srv.server_close()
    refused_conn = sum(st == 0 for *_, log in results for _, st in log)
    delivered = sum(st == 200 for st, *_ in results)
    # The local server answers one request at a time, so a wave of first tries takes a while to get
    # through and the bucket refills meanwhile. API Gateway answers them side by side.
    # Only means something when every sensor fires at once.
    firsts = [log[0][0] for *_, log in results] if SCHEDULES[schedule] == 0 else []
    assert stored == delivered, (stored, delivered)
    return {"delivered": delivered, "lost": n - delivered, "requests": sum(a for _, a, _ in results),
            "connection_errors": refused_conn,
            "first_wave_s": round(max(firsts) - min(firsts), 2) if firsts else None}


def main():
    rate, burst = limits_from_template()
    out = {"date": time.strftime("%Y-%m-%d"), "cap_rate": rate, "cap_burst": burst, "period_s": PERIOD,
           "retries": RETRIES, "backoff_base_s": BASE, "backoff_cap_s": CAP, "seeds": SEEDS,
           "schedules": {}, "check": []}
    for name in SCHEDULES:
        rows = []
        for n in FLEETS:
            rows.append(summarise([simulate(name, n, seed, rate, burst) for seed in range(SEEDS)], n))
            r = rows[-1]
            print(f"{name:10} {n:5} sensors  lost {r['lost_pct']:5.1f}%  {r['requests_per_reading']:4.2f} req/reading  "
                  f"delay p50 {r['delay_p50']} s, p95 {r['delay_p95']} s")
        out["schedules"][name] = rows
    print("\ncheck against real HTTP (local_api.py with the cap on):")
    for name, n in CHECK:
        sim = summarise([simulate(name, n, seed, rate, burst) for seed in range(SEEDS)], n)
        real = [real_round(name, n) for _ in range(CHECK_REPEATS)]
        lost = [round(100 * r["lost"] / n, 1) for r in real]
        out["check"].append({"schedule": name, "fleet": n, "sim_lost_pct": sim["lost_pct"], "real_lost_pct": lost,
                             "real_requests_per_reading": [round(r["requests"] / n, 2) for r in real],
                             "sim_requests_per_reading": sim["requests_per_reading"],
                             "real_connection_errors": [r["connection_errors"] for r in real],
                             "real_first_wave_s": [r["first_wave_s"] for r in real]})
        print(f"{name:10} {n:5} sensors  simulated lost {sim['lost_pct']}%   real lost {lost}%   "
              f"connection errors {[r['connection_errors'] for r in real]}   "
              f"first wave took {[r['first_wave_s'] for r in real]} s")
    path = pathlib.Path(__file__).resolve().parent.parent / "results"; path.mkdir(exist_ok=True)
    (path / "fleet.json").write_text(json.dumps(out, indent=1))
    print("saved results/fleet.json")


if __name__ == "__main__":
    main()
