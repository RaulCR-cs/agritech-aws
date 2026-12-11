"""Phase 2: AWS Lambda behind API Gateway. Receives one sensor reading (JSON) and stores it in DynamoDB.

DynamoDB table: name from env TABLE_NAME (default "farm-readings"),
partition key "sensor_id" (String), sort key "ts" (Number).
"""
import base64
import json
import os
from decimal import Decimal

REQUIRED = ("sensor_id", "ts", "temp_c", "humidity", "soil_moisture")
RANGES = {"temp_c": (-20, 60), "humidity": (0, 100), "soil_moisture": (0, 100)}
_table = None


def table():
    global _table
    if _table is None:
        import boto3
        _table = boto3.resource("dynamodb").Table(os.environ.get("TABLE_NAME", "farm-readings"))
    return _table


def validate(r):
    if not isinstance(r, dict):
        raise ValueError("body must be a JSON object")
    missing = [k for k in REQUIRED if k not in r]
    if missing:
        raise ValueError(f"missing fields: {', '.join(missing)}")
    try:
        ts = int(r["ts"])
        nums = {k: float(r[k]) for k in RANGES}
    except (TypeError, ValueError):
        raise ValueError("ts and readings must be numbers")
    for k, (lo, hi) in RANGES.items():
        if not lo <= nums[k] <= hi:
            raise ValueError(f"{k} out of range")
    item = {"sensor_id": str(r["sensor_id"]), "ts": ts}
    item.update({k: Decimal(str(r[k])) for k in RANGES})
    return item


def lambda_handler(event, context):
    try:
        body = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode()
        item = validate(json.loads(body) if isinstance(body, str) else body)
    except (ValueError, json.JSONDecodeError) as e:
        return {"statusCode": 400, "body": json.dumps({"error": str(e)})}
    table().put_item(Item=item)
    return {"statusCode": 200, "body": json.dumps({"ok": True})}
