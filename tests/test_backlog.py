"""backlog sim tests, sensors keep refused readings (no network, no AWS). run: python tests/test_backlog.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from experiments.backlog_experiment import simulate

# every reading ends up stored, dropped or still held, both policies
for hold in (True, False):
    for sched in ("synced", "spread_30", "spread_300"):
        r = simulate(sched, 150, 1, 5.0, 10, hold=hold, rounds=6)
        assert r["delivered"] + r["dropped"] + r["held_at_end"] == 150 * 6, (hold, sched, r["delivered"], r["dropped"])
        assert len(r["delays"]) == r["delivered"] and len(r["held"]) == 6
# holding never throws a reading away while the queues are short
assert simulate("synced", 100, 2, 5.0, 10, hold=True, rounds=6)["dropped"] == 0
# 10 synced sensors fit in the burst: nothing held, one request each
r = simulate("synced", 10, 0, 5.0, 10, hold=True, rounds=4)
assert r["held_at_end"] == 0 and r["requests"] == 40
# 100 synced sensors that hold their readings pile up round after round
held = simulate("synced", 100, 3, 5.0, 10, hold=True, rounds=8)["held"]
assert held[-1] > 3 * held[0] > 0, held
# same 100 spread over 5 min hold nothing
assert simulate("spread_300", 100, 3, 5.0, 10, hold=True, rounds=8)["held"] == [0] * 8
# same seed, same result
assert simulate("synced", 60, 4, 5.0, 10, rounds=4) == simulate("synced", 60, 4, 5.0, 10, rounds=4)
# 25 readings a request: one token can clear a sensor's whole pile
one = simulate("synced", 100, 3, 5.0, 10, hold=True, rounds=8)
many = simulate("synced", 100, 3, 5.0, 10, hold=True, rounds=8, batch=25)
assert many["delivered"] + many["dropped"] + many["held_at_end"] == 800
assert many["delivered"] > one["delivered"] and many["held_at_end"] < one["held_at_end"]
assert many["accepted"] < many["delivered"] <= 25 * many["accepted"], many["accepted"]
assert one["accepted"] == one["delivered"]
print("backlog tests passed: 11 checks")
