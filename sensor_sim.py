"""fake farm sensors. phase 1 writes readings to a local SQLite db (free, no cloud).
phase 2: point --endpoint at the API (local_api.py or the AWS URL) to send the same JSON there.

  python sensor_sim.py --readings 200
  python sensor_sim.py --readings 100 --endpoint http://127.0.0.1:8600/readings --rate 4.5
  python sensor_sim.py --live 12 --endpoint http://127.0.0.1:8600/readings

--readings back-fills history, so it sends as fast as it can unless you set --rate. --live acts
like real sensors: each one sends a reading every 5 minutes, on its own second, and keeps any the
API refuses, or gives an unclear answer for, to send with the next one. what it's holding is saved
in held.db, so stopping the script doesn't lose it, and each one only goes to the endpoint it was
saved for. the deployed API is set to 5 requests a second,
so a 429 gets retried with a growing random wait.
"""
import argparse, hashlib, http.client, json, math, random, sqlite3, time, urllib.error, urllib.parse, urllib.request

STATE = {}
SENSORS = ("greenhouse-1", "greenhouse-2", "field-A")
BATCH = 25       # most readings in one request, the Lambda's limit
HOLD_MAX = 288   # a day of readings per sensor


def reading(sensor_id, t):
    """daily temp cycle plus slow drift, humidity goes opposite to temp, soil dries out until 'watered'"""
    s = STATE.setdefault(sensor_id, {"soil": random.uniform(30, 40), "drift": 0.0})
    hour = (t / 3600) % 24
    s["drift"] += random.gauss(0, 0.05)
    temp = 22 + 6 * math.sin((hour - 9) / 24 * 2 * math.pi) + s["drift"] + random.gauss(0, 0.3)
    hum = max(30, min(95, 70 - 2.5 * (temp - 22) + random.gauss(0, 1.5)))
    s["soil"] -= random.uniform(0.02, 0.08)
    if s["soil"] < 18: s["soil"] = random.uniform(38, 42)  # irrigation kicks in
    return {"sensor_id": sensor_id, "ts": t, "temp_c": round(temp, 2), "humidity": round(hum, 1), "soil_moisture": round(s["soil"], 1)}


class Held:
    """readings a sensor has taken that the API hasn't confirmed yet. give it a file and they're
    still there after a restart.

    a reading is written here before it's sent and only removed once the API says it's stored. if
    the script stops in between, the reading goes out again and the API overwrites the same sensor
    and time.

    the file uses a write ahead log with a sync on every commit. that's still safe if the power
    goes, and each write is quicker than with SQLite's default journal.

    each reading is saved with the endpoint it was meant for, and only goes there. row ids are never
    reused, so crossing a row off twice can't take a newer one.
    """
    # rows for the endpoint we're bound to, or every row before bind
    MINE = "(:dest IS NULL OR destination = :dest)"

    def __init__(self, path=":memory:"):
        self.dest = None
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")   # one sender at a time moves an old file over
            columns = [c[1] for c in self.db.execute("PRAGMA table_info(held)")]
            old = bool(columns) and "destination" not in columns
            if old:
                self.db.execute("ALTER TABLE held RENAME TO held_old")
            self.db.execute("CREATE TABLE IF NOT EXISTS held (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                            " destination TEXT, sensor_id TEXT, reading TEXT, aside INTEGER NOT NULL DEFAULT 0)")
            if old:
                self.db.execute("INSERT INTO held (id, sensor_id, reading) SELECT id, sensor_id, reading FROM held_old")
                self.db.execute("DROP TABLE held_old")

    def bind(self, endpoint):
        self.dest = destination(endpoint)

    def unassigned(self):
        """how many saved readings don't say where they were going"""
        return self.db.execute("SELECT COUNT(*) FROM held WHERE destination IS NULL").fetchone()[0]

    def elsewhere(self, endpoint):
        """(readings waiting for another destination, how many of those only lack the query part of this one)"""
        dest = destination(endpoint)
        other, old = self.db.execute("SELECT COUNT(*), TOTAL(destination = ?) FROM held "
                                     "WHERE aside = 0 AND destination != ?", (dest.split("#")[0], dest)).fetchone()
        return other, int(old)

    def claim(self, endpoint):
        """send the unassigned ones to this endpoint"""
        with self.db:
            self.db.execute("UPDATE held SET destination = ? WHERE destination IS NULL", (destination(endpoint),))

    def add(self, r):
        with self.db:
            self.db.execute("INSERT INTO held (destination, sensor_id, reading) VALUES (?, ?, ?)",
                            (self.dest, r["sensor_id"], json.dumps(r)))

    def rows(self, sensor_id, n):
        """the oldest n still to send, as (row id, reading)"""
        found = self.db.execute(f"SELECT id, reading FROM held WHERE sensor_id = :sensor AND aside = 0 AND {self.MINE}"
                                " ORDER BY id LIMIT :n", {"sensor": sensor_id, "n": n, "dest": self.dest})
        return [(i, json.loads(body)) for i, body in found]

    def oldest(self, sensor_id, n):
        return [r for _, r in self.rows(sensor_id, n)]

    def remove(self, ids):
        """cross off exactly these rows"""
        with self.db:
            self.db.executemany("DELETE FROM held WHERE id = ?", [(i,) for i in ids])

    def set_aside(self, ids):
        """keep these rows in the file but stop sending them"""
        with self.db:
            self.db.executemany("UPDATE held SET aside = 1 WHERE id = ?", [(i,) for i in ids])

    def trim_aside(self, sensor_id, keep):
        """drop the oldest set aside rows past keep, and say how many went"""
        with self.db:
            return self.db.execute(
                "DELETE FROM held WHERE id IN (SELECT id FROM held WHERE sensor_id = :sensor AND aside = 1"
                f" AND {self.MINE} ORDER BY id DESC LIMIT -1 OFFSET :keep)",
                {"sensor": sensor_id, "keep": keep, "dest": self.dest}).rowcount

    def count(self, sensor_id, aside=False):
        return self.db.execute(f"SELECT COUNT(*) FROM held WHERE sensor_id = :sensor AND aside = :aside AND {self.MINE}",
                               {"sensor": sensor_id, "aside": int(aside), "dest": self.dest}).fetchone()[0]


SECRET_PARAMS = {"key", "api_key", "apikey", "token", "access_token", "secret", "password", "sig", "signature"}


def destination(endpoint):
    """the name a saved reading goes under: scheme, host, port and path, plus a short hash of the query string.

    passwords and keys are left out, so changing one doesn't strand what was saved.
    """
    u = urllib.parse.urlsplit(endpoint)
    host = u.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    if u.port is not None:
        host += f":{u.port}"
    name = f"{u.scheme}://{host}{u.path}"
    query = sorted((k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True)
                   if k.lower() not in SECRET_PARAMS)
    if query:
        name += "#" + hashlib.sha256(urllib.parse.urlencode(query).encode()).hexdigest()[:12]
    return name


class Reply(int):
    """an HTTP status that remembers how many readings in the batch were turned down"""
    rejected = 0

def turned_down(body, sent):
    """how many readings a 200 reply says it refused, or None if the reply doesn't add up"""
    try:
        out = json.loads(body)
        if out["ok"] is not True:
            return None
        if not isinstance(sent, list):
            return 0
        bad = out["rejected"]
        if not isinstance(bad, list):
            return None
        at = {x["index"] for x in bad}
        if len(at) != len(bad) or not all(type(i) is int and 0 <= i < len(sent) for i in at):
            return None
        took, rows = out["accepted"], out["stored"]
        if type(took) is not int or type(rows) is not int or took != len(sent) - len(bad) or took < 1:
            return None
        # one row per sensor and time, so fewer rows than that means something didn't get stored
        if rows != len({(r["sensor_id"], r["ts"]) for i, r in enumerate(sent) if i not in at}):
            return None
        return len(bad)
    except (ValueError, TypeError, KeyError):
        return None

def names_them_all(body, sent):
    """does a 400 reply name every reading in the batch as refused, each one once?"""
    try:
        at = [x["index"] for x in json.loads(body)["rejected"]]
        n = len(sent) if isinstance(sent, list) else 1
        return all(type(i) is int for i in at) and sorted(at) == list(range(n))
    except (ValueError, TypeError, KeyError):
        return False

def reply_from(status, body, sent):
    """the reply as a status. a 200 only counts if it says clearly what got stored, otherwise it's 0"""
    out = Reply(status)
    if status == 200:
        refused = turned_down(body, sent)
        if refused is None:
            return Reply(0)  # nobody knows, so send it again (the same sensor and time just overwrites)
        out.rejected = refused
    elif status == 400 and names_them_all(body, sent):
        out.rejected = len(sent) if isinstance(sent, list) else 1
    return out

def post(endpoint, r):
    """POST a reading, or a list of them, and return the HTTP status (0 means we can't tell what happened)"""
    req = urllib.request.Request(endpoint, data=json.dumps(r).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return reply_from(res.status, res.read(), r)
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except (OSError, http.client.HTTPException):
            body = b""
        return reply_from(e.code, body, r)
    except (OSError, http.client.HTTPException):  # no reply, or one that broke off part way
        return 0


def backoff(attempt, base=0.2, cap=5.0, rng=random):
    """how long to wait before the next retry: random, up to a cap that doubles each time"""
    return rng.uniform(0, min(cap, base * 2 ** attempt))


def report_offset(sensor_id, period=300):
    """which second of each period this sensor sends on, from a hash of its id.

    spreads the fleet out so they don't all hit the API at :00, and each sensor keeps its slot.
    """
    h = int(hashlib.sha256(sensor_id.encode()).hexdigest(), 16)
    return (h % (period * 1000)) / 1000


def send(r, endpoint, retries=5, base=0.2, cap=5.0, poster=post, sleep=time.sleep, log=None):
    """send one request, retrying 429s, 5xx, network errors and unclear replies with a growing random wait.

    returns (final status, attempts). a 400 never gets retried since the reading itself is bad.
    log, if given, gets one (time, status) pair per attempt.
    """
    for attempt in range(retries + 1):
        status = poster(endpoint, r)
        if log is not None:
            log.append((time.perf_counter(), status))
        if status == 200 or not (status == 429 or status >= 500 or status == 0) or attempt == retries:
            return status, attempt + 1
        sleep(backoff(attempt, base, cap))


def paced(poster, rate, clock=time.perf_counter, sleep=time.sleep):
    """wrap poster so requests go out at most `rate` a second, retries included"""
    due = [clock()]

    def wait_then_post(endpoint, r):
        if clock() < due[0]:
            sleep(due[0] - clock())
        due[0] = max(due[0], clock()) + 1 / rate
        return poster(endpoint, r)

    return wait_then_post


def count(stats, status, attempts):
    stats["sent"] += 1
    stats["attempts"] += attempts
    stats["delivered" if status == 200 else "lost"] += 1


def run(endpoint, readings, retries=5, rate=None, log=None, poster=post, clock=time.perf_counter, sleep=time.sleep):
    """send readings x 3 sensors to endpoint, return a summary dict"""
    t0, start = int(time.time()) - readings * 300, clock()
    if rate:
        poster = paced(poster, rate, clock, sleep)
    stats = {"sent": 0, "delivered": 0, "lost": 0, "attempts": 0}
    for i in range(readings):
        for s in SENSORS:
            r = reading(s, t0 + i * 300)  # one reading per 5 minutes
            count(stats, *send(r, endpoint, retries, poster=poster, sleep=sleep, log=log))
    stats["seconds"] = round(clock() - start, 2)
    return stats


def run_live(endpoint, rounds, retries=5, period=300, poster=post, clock=time.time, sleep=time.sleep,
             hold_max=HOLD_MAX, rate=None, held=None):
    """send like real sensors: one reading each per period, on the second report_offset gives them.

    a sensor keeps what the API refuses and sends it next time, oldest first, up to BATCH a request.
    held is where they wait. the default is in memory, so pass Held(a file) to survive a restart.

    a 400 that names every reading in the batch counts them as lost. any other 400 sets the batch
    aside: it stays in held but isn't sent again, and at most hold_max of those are kept a sensor.
    """
    held = held or Held()
    held.bind(endpoint)
    start = clock()
    if rate:
        poster = paced(poster, rate, clock, sleep)
    stats = {"sent": 0, "delivered": 0, "lost": 0, "held": 0, "set_aside": 0, "attempts": 0,
             "carried": sum(held.count(s) for s in SENSORS)}  # left over from an earlier run
    slots = []
    for s in SENSORS:
        first = start - start % period + report_offset(s, period)
        if first < start:
            first += period
        slots += [(first + k * period, s) for k in range(rounds)]
    for due, s in sorted(slots):
        sleep(max(0, due - clock()))
        held.add(reading(s, int(due)))
        stats["sent"] += 1
        while batch := held.rows(s, BATCH):
            ids = [i for i, _ in batch]
            status, attempts = send([r for _, r in batch], endpoint, retries, poster=poster, sleep=sleep)
            stats["attempts"] += attempts
            if status not in (200, 400):   # still refused, try again next round
                break
            refused = getattr(status, "rejected", 0)
            if status == 400 and refused != len(batch):   # a no that doesn't say why
                held.set_aside(ids)
                stats["lost"] += held.trim_aside(s, hold_max)
                continue
            stats["delivered"] += len(batch) - refused
            stats["lost"] += refused
            held.remove(ids)
        while held.count(s) > hold_max:   # only what the send above couldn't shift
            held.remove([i for i, _ in held.rows(s, 1)])
            stats["lost"] += 1
    stats["held"] = sum(held.count(s) for s in SENSORS)
    stats["set_aside"] = sum(held.count(s, aside=True) for s in SENSORS)
    stats["seconds"] = round(clock() - start, 2)
    return stats


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--readings", type=int, default=100)
    ap.add_argument("--endpoint"); ap.add_argument("--sleep", type=float, default=0)
    ap.add_argument("--retries", type=int, default=5, help="retries per reading after a 429 or 5xx")
    ap.add_argument("--rate", type=float, help="max requests a second (the deployed API is set to 5)")
    ap.add_argument("--live", type=int, metavar="ROUNDS", help="act like real sensors for this many 5 minute rounds")
    ap.add_argument("--held", default="held.db", metavar="FILE",
                    help="where --live saves readings the API hasn't confirmed, so a restart keeps them")
    ap.add_argument("--claim-held", action="store_true",
                    help="send saved readings that don't say where they were going to this --endpoint")
    a = ap.parse_args()
    if a.live and not a.endpoint:
        ap.error("--live needs --endpoint")
    if a.endpoint:
        if a.live:
            held = Held(a.held)
            if a.claim_held:
                held.claim(a.endpoint)
            elif n := held.unassigned():
                ap.error(f"{n} readings in {a.held} don't say where they were going. add --claim-held to send"
                         " them to this endpoint, or use another file with --held")
            st = run_live(a.endpoint, a.live, a.retries, rate=a.rate, held=held)
        else:
            st = run(a.endpoint, a.readings, a.retries, a.rate)
        if st.get("carried"):
            print(f"found {st['carried']} readings saved in {a.held} from an earlier run")
        holding = f"still holding {st['held']}, " if st.get("held") else ""
        print(f"sent {st['sent']}, delivered {st['delivered']}, lost {st['lost']}, {holding}"
              f"{st['attempts']} requests in {st['seconds']} s")
        if a.live:
            other, old = held.elsewhere(a.endpoint)
            if other:
                print(f"{other} saved reading{'s' if other > 1 else ''} in {a.held} still waiting for a different "
                      f"--endpoint. run with that one to send {'them' if other > 1 else 'it'}")
            if old:
                print(f"{old} of them saved by an older version, which left the query string out. "
                      "this --endpoint without its query string sends them")
        if st.get("set_aside"):
            print(f"{st['set_aside']} readings got a 400 that didn't say why. they're kept in {a.held}"
                  " and won't be sent again")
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
