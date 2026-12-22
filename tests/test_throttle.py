"""local request cap and simulator retry tests (no network, no AWS). run: python tests/test_throttle.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from throttle import TokenBucket, limits_from_template
import sensor_sim

# local cap reads the same numbers the deploy uses
assert limits_from_template() == (5.0, 10), limits_from_template()

# token bucket on a fake clock: 10 at once, then one every 0.2 s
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
assert waits[0] <= 0.2 and waits[1] <= 0.4  # the random wait stays under base * 2^attempt

# no retries: a 429 counts as lost instead of crashing the run like the old code did
assert sensor_sim.send(r, "u", retries=0, poster=poster(429)) == (429, 1)
# a bad reading (400) never gets retried
assert sensor_sim.send(r, "u", retries=5, poster=poster(400), sleep=waits.append) == (400, 1)
# out of retries: returns the last status after retries + 1 attempts
assert sensor_sim.send(r, "u", retries=2, poster=poster(429, 429, 429), sleep=lambda s: None) == (429, 3)
# network errors (status 0) get retried
assert sensor_sim.send(r, "u", retries=2, poster=poster(0, 200), sleep=lambda s: None) == (200, 2)

# --rate covers retries too: first tries 429, second tries land, never two requests closer than 0.25 s
now, sent = [0.0], []


def fake_sleep(s):
    now[0] += max(s, 0)


def flaky(endpoint, reading):
    sent.append(now[0])
    return 429 if len(sent) % 2 else 200


st = sensor_sim.run("u", 2, retries=5, rate=4, poster=flaky, clock=lambda: now[0], sleep=fake_sleep)
assert (st["delivered"], st["attempts"]) == (6, 12), st
assert all(b - a >= 0.25 - 1e-9 for a, b in zip(sent, sent[1:])), sent

# live mode: every sensor sends once a period, on its own second
now, got = [1000.0], []


def ok(endpoint, reading):
    got.append((reading["sensor_id"], now[0], reading["ts"]))
    return 200


st = sensor_sim.run_live("u", 2, poster=ok, clock=lambda: now[0], sleep=fake_sleep)
assert st["delivered"] == 6 and len(got) == 6, st
for sensor in sensor_sim.SENSORS:
    times = [t for s, t, _ in got if s == sensor]
    assert len(times) == 2 and abs(times[1] - times[0] - 300) < 1e-6
    assert abs(times[0] % 300 - sensor_sim.report_offset(sensor)) < 1e-6
assert all(ts == int(t) for _, t, ts in got)
assert min(t for _, t, _ in got) >= 1000
print("throttle tests passed: 16 checks")
