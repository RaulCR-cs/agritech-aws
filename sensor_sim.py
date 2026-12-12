"""Fake farm sensors. Phase 1 writes readings to a local SQLite DB (free, no cloud).
Phase 2: point --endpoint at the API (local_api.py or the AWS URL) to send the same JSON there.

  python sensor_sim.py --readings 200
  python sensor_sim.py --readings 100 --endpoint http://127.0.0.1:8600/readings --rate 4.5

The run back-fills history, so it sends as fast as it can unless --rate is set. The deployed API
allows 5 requests a second, so a refused request (429) is retried with a growing, random wait.
"""
import argparse, hashlib, json, math, random, sqlite3, time, urllib.error, urllib.request

STATE = {}
SENSORS = ("greenhouse-1", "greenhouse-2", "field-A")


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


def post(endpoint, r):
    """POST one reading and return the HTTP status. Network errors count as 0."""
    req = urllib.request.Request(endpoint, data=json.dumps(r).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status
    except urllib.error.HTTPError as e:
        return e.code
    except urllib.error.URLError:
        return 0


def backoff(attempt, base=0.2, cap=5.0, rng=random):
    """Wait before retry number attempt + 1: exponential backoff with full jitter."""
    return rng.uniform(0, min(cap, base * 2 ** attempt))


def report_offset(sensor_id, period=300):
    """Second within each reporting period when this sensor sends, picked from a hash of its id.

    A fleet whose clocks all say :00 would hit the API at the same moment. Hashing the id spreads
    the sensors across the period with no coordination, and each sensor keeps the same slot every time.
    """
    h = int(hashlib.sha256(sensor_id.encode()).hexdigest(), 16)
    return (h % (period * 1000)) / 1000


def send(r, endpoint, retries=5, base=0.2, cap=5.0, poster=post, sleep=time.sleep, log=None):
    """Send one reading, retrying 429s, 5xx and network errors with exponential backoff and full jitter.

    Returns (final status, attempts). A 400 is never retried: the reading itself is bad.
    log, if given, gets one (time, status) pair per attempt.
    """
    for attempt in range(retries + 1):
        status = poster(endpoint, r)
        if log is not None:
            log.append((time.perf_counter(), status))
        if status == 200 or not (status == 429 or status >= 500 or status == 0) or attempt == retries:
            return status, attempt + 1
        sleep(backoff(attempt, base, cap))


def run(endpoint, readings, retries=5, rate=None, log=None):
    """Send readings x 3 sensors to endpoint and return a summary dict."""
    t0, gap, start = int(time.time()) - readings * 300, (1 / rate if rate else 0), time.perf_counter()
    stats = {"sent": 0, "delivered": 0, "lost": 0, "attempts": 0}
    for i in range(readings):
        for s in SENSORS:
            due = start + stats["sent"] * gap
            if gap and time.perf_counter() < due:
                time.sleep(due - time.perf_counter())
            status, n = send(reading(s, t0 + i * 300), endpoint, retries, log=log)  # one reading per 5 minutes
            stats["sent"] += 1
            stats["attempts"] += n
            stats["delivered" if status == 200 else "lost"] += 1
    stats["seconds"] = round(time.perf_counter() - start, 2)
    return stats


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--readings", type=int, default=100)
    ap.add_argument("--endpoint"); ap.add_argument("--sleep", type=float, default=0)
    ap.add_argument("--retries", type=int, default=5, help="retries per reading after a 429 or 5xx")
    ap.add_argument("--rate", type=float, help="max requests a second (the deployed API allows 5)")
    a = ap.parse_args()
    if a.endpoint:
        st = run(a.endpoint, a.readings, a.retries, a.rate)
        print(f"sent {st['sent']}, delivered {st['delivered']}, lost {st['lost']}, "
              f"{st['attempts']} requests in {st['seconds']} s")
        return
    db = sqlite3.connect("farm.db")
    db.execute("CREATE TABLE IF NOT EXISTS readings (sensor_id TEXT, ts INTEGER, temp_c REAL, humidity REAL, soil_moisture REAL)")
    t0 = int(time.time()) - a.readings * 300
    for i in range(a.readings):
        for s in SENSORS:
            db.execute("INSERT INTO readings VALUES (:sensor_id,:ts,:temp_c,:humidity,:soil_moisture)", reading(s, t0 + i * 300))
        time.sleep(a.sleep)
    db.commit(); print(f"wrote {a.readings * 3} readings")


if __name__ == "__main__":
    main()
