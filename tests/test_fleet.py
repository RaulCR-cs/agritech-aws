"""Tests for the fleet simulation and the hashed send slot (no network, no AWS).  Run: python tests/test_fleet.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sensor_sim
from experiments.fleet_experiment import offsets, simulate

# A sensor's slot is inside the period and never changes.
slots = [sensor_sim.report_offset(f"sensor-{i}") for i in range(1000)]
assert all(0 <= s < 300 for s in slots)
assert sensor_sim.report_offset("field-A") == sensor_sim.report_offset("field-A")
# 1,000 sensors land all over the 5 minutes, not in a clump: every 30 s slice gets some.
assert all(any(k * 30 <= s < (k + 1) * 30 for s in slots) for k in range(10))
assert offsets("synced", 5) == [0.0] * 5 and max(offsets("spread_30", 200)) < 30

# Backoff never waits longer than the cap.
assert all(0 <= sensor_sim.backoff(a, 0.2, 5.0) <= min(5.0, 0.2 * 2 ** a) for a in range(10) for _ in range(50))

# Ten sensors at once fit in the burst of 10: nothing refused.
r = simulate("synced", 10, 0, 5.0, 10)
assert r["lost"] == 0 and r["requests"] == 10 and max(r["delays"]) == 0
# Every reading ends up either stored or lost, never both or neither.
for sched in ("synced", "spread_30", "spread_300"):
    r = simulate(sched, 300, 1, 5.0, 10)
    assert r["delivered"] + r["lost"] == 300 and len(r["delays"]) == r["delivered"]
# 100 synced sensors overflow the cap; the same 100 spread over 5 minutes do not.
assert simulate("synced", 100, 2, 5.0, 10)["lost"] > 30
assert simulate("spread_300", 100, 2, 5.0, 10)["lost"] == 0
# Same seed, same result.
assert simulate("synced", 100, 3, 5.0, 10) == simulate("synced", 100, 3, 5.0, 10)
print("fleet tests passed: 10 checks")
