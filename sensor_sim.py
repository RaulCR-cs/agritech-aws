"""Fake farm sensors. Phase 1 writes readings to a local SQLite DB (free, no cloud).
Phase 2 (later): point --endpoint at an AWS API Gateway URL to send the same JSON to the cloud.

  python sensor_sim.py --readings 200
"""
import argparse, json, random, sqlite3, time, urllib.request

import math
STATE = {}

def reading(sensor_id, t):
    """Daily temperature cycle + slow drift, humidity moving opposite to temperature, soil drying until 'watered'."""
    s = STATE.setdefault(sensor_id, {"soil": random.uniform(30, 40), "drift": 0.0})
    hour = (t / 3600) % 24
    s["drift"] += random.gauss(0, 0.05)
    temp = 22 + 6 * math.sin((hour - 9) / 24 * 2 * math.pi) + s["drift"] + random.gauss(0, 0.3)
    hum = max(30, min(95, 70 - 2.5 * (temp - 22) + random.gauss(0, 1.5)))
    s["soil"] -= random.uniform(0.02, 0.08)
    if s["soil"] < 18: s["soil"] = random.uniform(38, 42)  # irrigation kicks in
    return {"sensor_id": sensor_id, "ts": t, "temp_c": round(temp, 2), "humidity": round(hum, 1), "soil_moisture": round(s["soil"], 1)}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--readings", type=int, default=100)
    ap.add_argument("--endpoint"); ap.add_argument("--sleep", type=float, default=0)
    a = ap.parse_args()
    db = sqlite3.connect("farm.db")
    db.execute("CREATE TABLE IF NOT EXISTS readings (sensor_id TEXT, ts INTEGER, temp_c REAL, humidity REAL, soil_moisture REAL)")
    t0 = int(time.time()) - a.readings * 300
    for i in range(a.readings):
        for s in ("greenhouse-1", "greenhouse-2", "field-A"):
            r = reading(s, t0 + i * 300)  # one reading per 5 minutes
            if a.endpoint:
                req = urllib.request.Request(a.endpoint, data=json.dumps(r).encode(), headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=10)
            else:
                db.execute("INSERT INTO readings VALUES (:sensor_id,:ts,:temp_c,:humidity,:soil_moisture)", r)
        time.sleep(a.sleep)
    db.commit(); print(f"wrote {a.readings * 3} readings")

if __name__ == "__main__":
    main()
