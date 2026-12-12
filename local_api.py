"""Phase 2 dry run, no AWS: a local stand-in for API Gateway + DynamoDB.

POST /readings is turned into the same event API Gateway would send, passed to the real
lambda_handler, and stored in a SQLite "table" (local_cloud.db) instead of DynamoDB.

  python local_api.py                      # terminal 1
  python sensor_sim.py --readings 50 --endpoint http://127.0.0.1:8600/readings   # terminal 2

Use 127.0.0.1, not localhost: on Windows, localhost tries IPv6 first and adds ~2 s to every request.
Add --throttle to apply the same request cap as template.yaml (extra requests get a 429).
Optional args: python local_api.py [port] [db_path] [--throttle]
"""
import argparse, json, os, sqlite3, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lambda"))
import lambda_function as lf
from throttle import TokenBucket, limits_from_template


class SqliteTable:
    """Same put_item call as a DynamoDB Table. Same key as DynamoDB too: (sensor_id, ts) overwrites."""
    def __init__(self, path="local_cloud.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS readings (sensor_id TEXT, ts INTEGER, temp_c REAL,"
                        " humidity REAL, soil_moisture REAL, PRIMARY KEY (sensor_id, ts))")

    def put_item(self, Item):
        self.db.execute("INSERT OR REPLACE INTO readings VALUES (:sensor_id,:ts,:temp_c,:humidity,:soil_moisture)",
                        {k: (float(v) if k not in ("sensor_id", "ts") else v) for k, v in Item.items()})
        self.db.commit()


class Handler(BaseHTTPRequestHandler):
    bucket = None  # a TokenBucket when --throttle is on

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if self.path != "/readings":
            return self.reply(404, json.dumps({"message": "Not Found"}))
        if self.bucket and not self.bucket.take():
            # Same status and body an HTTP API sends when its route is over the limit.
            return self.reply(429, json.dumps({"message": "Too Many Requests"}))
        res = lf.lambda_handler({"body": body, "isBase64Encoded": False, "rawPath": self.path}, None)
        self.reply(res["statusCode"], res["body"])

    def reply(self, code, body):
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):  # keep the terminal quiet
        pass


def make_server(port=8600, db_path="local_cloud.db", throttle=False):
    lf._table = SqliteTable(db_path)
    handler = type("H", (Handler,), {"bucket": TokenBucket(*limits_from_template()) if throttle else None})
    return HTTPServer(("127.0.0.1", port), handler)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("port", nargs="?", type=int, default=8600)
    ap.add_argument("db_path", nargs="?", default="local_cloud.db")
    ap.add_argument("--throttle", action="store_true", help="cap requests like template.yaml does")
    a = ap.parse_args()
    srv = make_server(a.port, a.db_path, a.throttle)
    cap = "%g/s, burst %d" % limits_from_template() if a.throttle else "off"
    print(f"local API on http://127.0.0.1:{a.port}/readings  (table: {a.db_path}, throttle: {cap})")
    srv.serve_forever()
