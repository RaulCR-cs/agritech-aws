"""local rate limit and simulator retry tests (no network, no AWS). run: python tests/test_throttle.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from throttle import TokenBucket, limits_from_template
import sensor_sim

# local limit reads the same numbers the deploy uses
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


def ok(endpoint, readings):
    got.extend((x["sensor_id"], now[0], x["ts"]) for x in readings)
    return 200


st = sensor_sim.run_live("u", 2, poster=ok, clock=lambda: now[0], sleep=fake_sleep)
assert st["delivered"] == 6 and len(got) == 6, st
for sensor in sensor_sim.SENSORS:
    times = [t for s, t, _ in got if s == sensor]
    assert len(times) == 2 and abs(times[1] - times[0] - 300) < 1e-6
    assert abs(times[0] % 300 - sensor_sim.report_offset(sensor)) < 1e-6
assert all(ts == int(t) for _, t, ts in got)
assert min(t for _, t, _ in got) >= 1000


def live(rounds, answer, **kw):
    """run_live on a fake clock. answer(call number) gives the status, calls keeps each request's size"""
    now[0], calls = 1000.0, []

    def poster(endpoint, readings):
        calls.append(len(readings))
        return answer(len(calls))

    st = sensor_sim.run_live("u", rounds, retries=0, poster=poster, clock=lambda: now[0], sleep=fake_sleep, **kw)
    return st, calls


# a refused reading is kept and goes out with the next one
st, calls = live(2, lambda n: 429 if n == 1 else 200)
assert sorted(calls) == [1, 1, 1, 1, 1, 2] and (st["delivered"], st["lost"], st["held"], st["attempts"]) == (6, 0, 0, 6), (st, calls)
# nothing gets through: all of it is still held at the end
st, calls = live(3, lambda n: 429)
assert (st["sent"], st["delivered"], st["lost"], st["held"]) == (9, 0, 0, 9) and max(calls) == 3, (st, calls)
# back after 30 rounds: never more than 25 in a request, and the rest follows straight away
st, calls = live(31, lambda n: 429 if n <= 90 else 200)
assert max(calls) == 25 and calls[90:] == [25, 6] * 3 and (st["delivered"], st["held"]) == (93, 0), (st, calls[90:])
# a full queue drops its oldest
st, calls = live(4, lambda n: 429, hold_max=2)
assert (st["held"], st["lost"]) == (6, 6), st
# a 400 that doesn't say why sets the batch aside, so it isn't sent again
st, calls = live(2, lambda n: 400)
assert calls == [1] * 6 and (st["lost"], st["set_aside"], st["held"]) == (0, 6, 0), (st, calls)
print("throttle tests passed: 21 checks")
