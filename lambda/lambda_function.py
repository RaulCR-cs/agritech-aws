"""phase 2: lambda behind API Gateway. takes a sensor reading (JSON), or a list of up to 25, and stores it in DynamoDB.

table name comes from env TABLE_NAME (default "farm-readings"),
partition key "sensor_id" (String), sort key "ts" (Number).
"""
import base64
import json
import os
from decimal import Decimal

REQUIRED = ("sensor_id", "ts", "temp_c", "humidity", "soil_moisture")
RANGES = {"temp_c": (-20, 60), "humidity": (0, 100), "soil_moisture": (0, 100)}
MAX_BATCH = 25  # DynamoDB's batch write limit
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
    if not isinstance(r["sensor_id"], str) or not r["sensor_id"].strip():
        raise ValueError("sensor_id must be a name, not empty")
    try:
        if any(isinstance(r[k], bool) for k in ("ts", *RANGES)):
            raise ValueError
        ts = int(r["ts"])
        whole = ts == float(r["ts"])
        nums = {k: float(r[k]) for k in RANGES}
    except (TypeError, ValueError, OverflowError):
        raise ValueError("ts and readings must be numbers")
    if not whole:
        raise ValueError("ts must be a whole number")
    for k, (lo, hi) in RANGES.items():
        if not lo <= nums[k] <= hi:
            raise ValueError(f"{k} out of range")
    item = {"sensor_id": r["sensor_id"], "ts": ts}
    item.update({k: Decimal(str(r[k])) for k in RANGES})
    return item


def reply(code, body):
    return {"statusCode": code, "body": json.dumps(body)}


def store_many(readings):
    """a sensor's held readings in one go. bad ones get listed, the rest are still stored"""
    if not 1 <= len(readings) <= MAX_BATCH:
        return reply(400, {"error": f"send 1 to {MAX_BATCH} readings at a time"})
    items, rejected = [], []
    for i, r in enumerate(readings):
        try:
            items.append(validate(r))
        except ValueError as e:
            rejected.append({"index": i, "error": str(e)})
    if not items:
        return reply(400, {"error": "no good readings", "rejected": rejected})
    with table().batch_writer(overwrite_by_pkeys=["sensor_id", "ts"]) as batch:
        for item in items:
            batch.put_item(Item=item)
    rows = len({(i["sensor_id"], i["ts"]) for i in items})  # a repeated key overwrites its row
    return reply(200, {"ok": True, "accepted": len(items), "stored": rows, "rejected": rejected})


def lambda_handler(event, context):
    try:
        body = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode()
        data = json.loads(body) if isinstance(body, str) else body
        if isinstance(data, list):
            return store_many(data)
        item = validate(data)
    except ValueError as e:
        return reply(400, {"error": str(e)})
    table().put_item(Item=item)
    return reply(200, {"ok": True})
