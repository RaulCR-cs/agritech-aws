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

# a 200 that doesn't say clearly what got stored must not clear the readings
import json, http.client, urllib.request
import sensor_sim
ok = {"ok": True, "accepted": 2, "stored": 2, "rejected": []}
two = [{"sensor_id": "a", "ts": 1}, {"sensor_id": "a", "ts": 2}]
unclear = ["", "<html>", "{}", "null", "[]", '{"ok": true}',
           json.dumps({**ok, "rejected": None}), json.dumps({**ok, "ok": False}),
           json.dumps({**ok, "accepted": 1}), json.dumps({**ok, "accepted": "2"}),
           json.dumps({**ok, "stored": 3}), json.dumps({**ok, "stored": 0}), json.dumps({**ok, "stored": 1}),
           json.dumps({**ok, "accepted": 1, "stored": 0, "rejected": [{"index": 0}]}),
           json.dumps({**ok, "accepted": 0, "stored": 0, "rejected": [{"index": 0}, {"index": 0}]}),
           json.dumps({**ok, "accepted": 1, "stored": 1, "rejected": [{"index": 2}]}),
           json.dumps({**ok, "accepted": 1, "stored": 1, "rejected": [{"index": True}]}),
           json.dumps({**ok, "accepted": 1, "stored": 1, "rejected": [0]})]
for body in unclear:
    assert sensor_sim.reply_from(200, body, two) == 0, body
good = sensor_sim.reply_from(200, json.dumps({**ok, "accepted": 1, "stored": 1, "rejected": [{"index": 1, "error": "x"}]}), two)
assert (good, good.rejected) == (200, 1)
# two readings with the same sensor and time share a row, so one row is right for them
assert sensor_sim.reply_from(200, json.dumps({**ok, "stored": 1}), [two[0], two[0]]) == 200
assert sensor_sim.reply_from(200, json.dumps(ok), [two[0], two[0]]) == 0
assert sensor_sim.reply_from(200, '{"ok": true}', two[0]) == 200
assert sensor_sim.reply_from(429, "", two) == 429
print(f"backlog tests passed: {len(unclear) + 5} reply checks")

# a reply that breaks off part way counts as unknown too
class Broken:
    status = 200
    def __init__(self, fail): self.fail = fail
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self):
        if isinstance(self.fail, str):
            return self.fail.encode()
        raise self.fail

real_urlopen = urllib.request.urlopen
breaks = [http.client.IncompleteRead(b"{"), TimeoutError(), ConnectionResetError(), "", "{}"]
for fail in breaks:
    urllib.request.urlopen = lambda req, timeout, fail=fail: Broken(fail)
    assert sensor_sim.post("http://127.0.0.1:1/readings", two) == 0, fail
def hang_up(req, timeout): raise http.client.RemoteDisconnected("closed")
urllib.request.urlopen = hang_up
assert sensor_sim.post("http://127.0.0.1:1/readings", two) == 0
urllib.request.urlopen = real_urlopen
print(f"backlog tests passed: {len(breaks) + 1} broken reply checks")

# nothing is lost or counted twice, and retries stay limited
sensor_sim.SENSORS = ("field-A",)
sensor_sim.report_offset = lambda s, period=300: 0
now = [0.0]
def clock(): return now[0]
def nap(s): now[0] += s
posts = []
def never_clear(endpoint, batch):
    posts.append(len(batch))
    return sensor_sim.reply_from(200, "{}", batch)
st = sensor_sim.run_live("x", 3, retries=2, poster=never_clear, clock=clock, sleep=nap)
assert (st["delivered"], st["lost"], st["held"], len(posts)) == (0, 0, 3, 9), (st, posts)

# the write worked but the reply got mangled: send it again, store it once, count it once
now[0], stored, posts = 0.0, {}, []
def mangled_once(endpoint, batch):
    posts.append(len(batch))
    for r in batch:
        stored[r["sensor_id"], r["ts"]] = r
    body = "" if len(posts) == 1 else json.dumps({"ok": True, "accepted": len(batch), "stored": len(batch), "rejected": []})
    return sensor_sim.reply_from(200, body, batch)
st = sensor_sim.run_live("x", 1, retries=2, poster=mangled_once, clock=clock, sleep=nap)
assert (st["delivered"], st["lost"], st["held"], len(stored), posts) == (1, 0, 0, 1, [1, 1]), (st, posts)
print("backlog tests passed: 2 unclear reply runs")
