"""Phase 2 dry run, no AWS: a local stand-in for API Gateway + DynamoDB.

POST /readings is turned into the same event API Gateway would send, passed to the real
lambda_handler, and stored in a SQLite "table" (local_cloud.db) instead of DynamoDB.

  python local_api.py                      # terminal 1
  python sensor_sim.py --readings 50 --endpoint http://127.0.0.1:8600/readings   # terminal 2

Use 127.0.0.1, not localhost: on Windows, localhost tries IPv6 first and adds ~2 s to every request.
Optional args: python local_api.py [port] [db_path]
"""
import json, os, sqlite3, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lambda"))
import lambda_function as lf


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
    def do_POST(self):
        if self.path != "/readings":
            return self.reply(404, json.dumps({"message": "Not Found"}))
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        res = lf.lambda_handler({"body": body, "isBase64Encoded": False, "rawPath": self.path}, None)
        self.reply(res["statusCode"], res["body"])

    def reply(self, code, body):
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):  # keep the terminal quiet
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8600
    path = sys.argv[2] if len(sys.argv) > 2 else "local_cloud.db"
    lf._table = SqliteTable(path)
    print(f"local API on http://127.0.0.1:{port}/readings  (table: {path})")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
