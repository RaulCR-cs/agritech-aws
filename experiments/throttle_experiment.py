"""Throttle rehearsal: what happens when the simulator meets the 5 requests a second cap in template.yaml.

Last night's dry run pushed 300 readings through in 7.7 s, about 39 a second. The deployed API
would refuse most of that. This runs the same 300 readings against local_api.py with the cap on,
four ways, and saves what got through to results/throttle.json.

  python -m experiments.throttle_experiment
"""
import json, pathlib, threading, time

import local_api  # puts lambda/ on the path, so this import has to come first
import lambda_function as lf
import sensor_sim
from throttle import limits_from_template

READINGS = 100  # x 3 sensors = 300 requests, same as the dry run
MODES = [  # (key, label, retries, rate)
    ("no_retry", "Old simulator, no retries", 0, None),
    ("retry", "Retry with backoff", 5, None),
    ("pace_5", "Paced at exactly 5 a second", 5, 5.0),
    ("pace_4_5", "Paced at 4.5 a second", 5, 4.5),
]


def one_run(retries, rate):
    srv = local_api.make_server(0, ":memory:", throttle=True)  # fresh table and full bucket each run
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/readings"
    log, t_start = [], time.perf_counter()
    st = sensor_sim.run(url, READINGS, retries=retries, rate=rate, log=log)
    stored = lf._table.db.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
    srv.shutdown(); srv.server_close()
    # Per second of the run: requests let through vs refused with a 429.
    secs = int(max(t for t, _ in log) - t_start) + 1
    ok, refused = [0] * secs, [0] * secs
    for t, status in log:
        (ok if status == 200 else refused)[int(t - t_start)] += 1
    st.update(stored=stored, refused=sum(refused), per_sec_ok=ok, per_sec_429=refused)
    return st


def main():
    rate, burst = limits_from_template()
    out = {"readings": READINGS * 3, "cap_rate": rate, "cap_burst": burst, "date": time.strftime("%Y-%m-%d"), "modes": {}}
    for key, label, retries, pace in MODES:
        st = one_run(retries, pace)
        assert st["stored"] == st["delivered"], (key, st)
        out["modes"][key] = {"label": label, "retries": retries, "rate": pace, **st}
        print(f"{label:30} delivered {st['delivered']:3}/{st['sent']}  lost {st['lost']:3}  "
              f"429s {st['refused']:4}  requests {st['attempts']:4}  {st['seconds']:6.1f} s")
    path = pathlib.Path(__file__).resolve().parent.parent / "results"; path.mkdir(exist_ok=True)
    (path / "throttle.json").write_text(json.dumps(out, indent=1))
    print("saved results/throttle.json")


if __name__ == "__main__":
    main()
