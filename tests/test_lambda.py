"""Test the Lambda locally with a fake table (no AWS needed).  Run: python tests/test_lambda.py"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lambda"))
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

# Edge cases: bad types must give 400 (not crash), humidity/soil checked, base64 bodies from API Gateway work.
import base64
good = {"sensor_id": "field-A", "ts": 2, "temp_c": 20, "humidity": 50, "soil_moisture": 30}
cases = {
    "ts is null": {**good, "ts": None},
    "temp is text": {**good, "temp_c": "hot"},
    "humidity > 100": {**good, "humidity": 140},
    "soil < 0": {**good, "soil_moisture": -5},
    "body is a list": [good],
}
for name, body in cases.items():
    r = lf.lambda_handler({"body": json.dumps(body)}, None)
    assert r["statusCode"] == 400, (name, r)
r = lf.lambda_handler({"body": "not json"}, None)
assert r["statusCode"] == 400, r
b64 = lf.lambda_handler({"body": base64.b64encode(json.dumps(good).encode()).decode(), "isBase64Encoded": True}, None)
assert b64["statusCode"] == 200, b64
print("edge cases passed:", len(cases) + 2, "checks")
