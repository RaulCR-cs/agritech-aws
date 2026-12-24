"""test the lambda locally with a fake table (no AWS). run: python tests/test_lambda.py"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "lambda"), ROOT]
import lambda_function as lf

class FakeTable:
    def __init__(self): self.items = []
    def put_item(self, Item): self.items.append(Item)

lf._table = FakeTable()
ok = lf.lambda_handler({"body": json.dumps({"sensor_id": "field-A", "ts": 1, "temp_c": 24.5, "humidity": 60, "soil_moisture": 30})}, None)
bad = lf.lambda_handler({"body": json.dumps({"sensor_id": "field-A"})}, None)
hot = lf.lambda_handler({"body": json.dumps({"sensor_id": "x", "ts": 1, "temp_c": 999, "humidity": 1, "soil_moisture": 1})}, None)
assert ok["statusCode"] == 200 and len(lf._table.items) == 1, ok
assert bad["statusCode"] == 400 and hot["statusCode"] == 400, (bad, hot)
print("lambda tests passed:", ok["body"], "|", json.loads(bad["body"])["error"], "|", json.loads(hot["body"])["error"])

# edge cases: bad types should 400 not crash, humidity/soil get checked, base64 bodies from API Gateway work
import base64
good = {"sensor_id": "field-A", "ts": 2, "temp_c": 20, "humidity": 50, "soil_moisture": 30}
cases = {
    "ts is null": {**good, "ts": None},
    "temp is text": {**good, "temp_c": "hot"},
    "humidity > 100": {**good, "humidity": 140},
    "soil < 0": {**good, "soil_moisture": -5},
    "body is a number": 5,
    "ts is infinite": {**good, "ts": float("inf")},
    "temp is true": {**good, "temp_c": True},
    "sensor id is null": {**good, "sensor_id": None},
    "sensor id is blank": {**good, "sensor_id": "  "},
    "sensor id is a number": {**good, "sensor_id": 7},
    "ts has a fraction": {**good, "ts": 1.75},
}
for name, body in cases.items():
    r = lf.lambda_handler({"body": json.dumps(body)}, None)
    assert r["statusCode"] == 400, (name, r)
assert len(lf._table.items) == 1, lf._table.items  # none of those got written
r = lf.lambda_handler({"body": "not json"}, None)
assert r["statusCode"] == 400, r
b64 = lf.lambda_handler({"body": base64.b64encode(json.dumps(good).encode()).decode(), "isBase64Encoded": True}, None)
assert b64["statusCode"] == 200, b64
print("edge cases passed:", len(cases) + 2, "checks")

# a sensor can send up to 25 held readings in one request
import local_api, sensor_sim


def send(body):
    res = lf.lambda_handler({"body": json.dumps(body)}, None)
    return res["statusCode"], json.loads(res["body"])


assert lf.MAX_BATCH == sensor_sim.BATCH == 25
lf._table = local_api.SqliteTable(":memory:")
rows = lambda: lf._table.db.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
batch = [{**good, "ts": i} for i in range(25)]
assert send(batch) == (200, {"ok": True, "accepted": 25, "stored": 25, "rejected": []}) and rows() == 25
# 26 readings or none at all get refused and nothing is stored
for body in (batch + [{**good, "ts": 99}], []):
    code, out = send(body)
    assert code == 400 and "1 to 25" in out["error"] and rows() == 25, (code, out)
# one bad reading doesn't sink the others, and the reply says which one it was
code, out = send([{**good, "ts": 100}, {**good, "humidity": 140}, {**good, "ts": 101}])
assert (code, out["stored"], out["rejected"]) == (200, 2, [{"index": 1, "error": "humidity out of range"}]), out
assert rows() == 27
# all bad is a 400
code, out = send([{**good, "humidity": 140}, "nope"])
assert code == 400 and [x["index"] for x in out["rejected"]] == [0, 1] and rows() == 27, out
# the same reading twice in one list is one row (DynamoDB refuses that unless the writer is told the key)
code, out = send([{**good, "ts": 200}, {**good, "ts": 200}])
assert code == 200 and rows() == 28, (code, out)
# two accepted, one row, and the later reading is the one kept
code, out = send([{**good, "ts": 300, "temp_c": 10}, {**good, "ts": 300, "temp_c": 11}])
assert (out["accepted"], out["stored"]) == (2, 1), out
assert lf._table.db.execute("SELECT temp_c FROM readings WHERE ts = 300").fetchone()[0] == 11
print("batch tests passed: 7 checks")

# a 200 can still refuse some readings, and those must not count as delivered
def real_post(endpoint, body):
    res = lf.lambda_handler({"body": json.dumps(body)}, None)
    return sensor_sim.reply_from(res["statusCode"], res["body"], body)

lf._table = local_api.SqliteTable(":memory:")
made = iter([good, {**good, "humidity": 140}])
real_reading, sensor_sim.reading = sensor_sim.reading, lambda s, t: next(made)
sensors, sensor_sim.SENSORS = sensor_sim.SENSORS, ("field-A",)
now = [0.0]
def clock(): return now[0]
def nap(s): now[0] += s
# the first send is refused outright, so both readings go together on the second round
tries = iter([429])
def busy_once(endpoint, body): return next(tries, None) or real_post(endpoint, body)
st = sensor_sim.run_live("x", 2, retries=0, poster=busy_once, clock=clock, sleep=nap)
assert (st["delivered"], st["lost"], rows()) == (1, 1, 1), st
sensor_sim.reading = real_reading
print("delivery count test passed")

# live mode keeps to --rate, retries included
sensor_sim.SENSORS = ("a", "b", "c")
sensor_sim.report_offset = lambda s, period=300: 0
now[0], sent_at = 0.0, []
def timed(endpoint, body):
    sent_at.append(now[0])
    return 429 if len(sent_at) == 1 else 200
sensor_sim.run_live("x", 1, poster=timed, clock=clock, sleep=nap, rate=0.5)
gaps = [b - a for a, b in zip(sent_at, sent_at[1:])]
assert len(sent_at) == 4 and min(gaps) >= 2 - 1e-9, sent_at
print("live rate test passed")
