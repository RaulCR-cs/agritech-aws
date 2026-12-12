"""Tests for the local request cap and the simulator's retries (no network, no AWS).  Run: python tests/test_throttle.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from throttle import TokenBucket, limits_from_template
import sensor_sim

# The local cap reads the same numbers the deploy uses.
assert limits_from_template() == (5.0, 10), limits_from_template()

# Token bucket on a fake clock: 10 at once, then one every 0.2 s.
now = [0.0]
b = TokenBucket(5, 10, clock=lambda: now[0])
assert sum(b.take() for _ in range(15)) == 10
now[0] += 0.2
assert b.take() and not b.take()
now[0] += 100  # a long quiet spell refills to the burst size, not past it
assert sum(b.take() for _ in range(15)) == 10

r = {"sensor_id": "x", "ts": 1, "temp_c": 20, "humidity": 50, "soil_moisture": 30}


def poster(*statuses):
    seq = iter(statuses)
    return lambda endpoint, reading: next(seq)


waits = []
assert sensor_sim.send(r, "u", retries=5, poster=poster(429, 503, 200), sleep=waits.append) == (200, 3)
assert len(waits) == 2 and all(w >= 0 for w in waits)
assert waits[0] <= 0.2 and waits[1] <= 0.4  # full jitter stays under base * 2^attempt

# No retries: a 429 is counted as lost instead of crashing the run like the old code did.
assert sensor_sim.send(r, "u", retries=0, poster=poster(429)) == (429, 1)
# A bad reading (400) is never retried.
assert sensor_sim.send(r, "u", retries=5, poster=poster(400), sleep=waits.append) == (400, 1)
# Retries run out: last status is returned after retries + 1 attempts.
assert sensor_sim.send(r, "u", retries=2, poster=poster(429, 429, 429), sleep=lambda s: None) == (429, 3)
# Network errors (status 0) are retried.
assert sensor_sim.send(r, "u", retries=2, poster=poster(0, 200), sleep=lambda s: None) == (200, 2)
print("throttle tests passed: 9 checks")
