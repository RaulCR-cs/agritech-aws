"""restart test: kill the sensor script while it's holding readings, start it again, count what's left.

the sensors run as their own process on a fast clock, sending over real HTTP to the real Lambda.
the parent kills that process and starts a new one, once with held readings kept in memory and
once with them saved to a file.

  outage  6 hours, the farm's internet is down from hour 1 to hour 4, restarts just after 2:00,
          3:30 and 5:00
  kills   500 kills at random moments while the link drops in and out, then a clean run to finish.
          run in memory, to a file with SQLite's default journal, and to a file the way the
          simulator writes it now

  python -m experiments.restart_experiment
  python chart_restart.py
"""
import json, pathlib, random, sqlite3, statistics, subprocess, sys, tempfile, threading, time

import local_api  # puts lambda/ on the path, so this import has to come first
import lambda_function as lf
import sensor_sim

PERIOD = 300
T0 = 1_700_000_100            # a round starts exactly here
HOUR = 3600
END = T0 + 6 * HOUR
DOWN = (T0 + HOUR, T0 + 4 * HOUR)
RESTARTS = [T0 + 2 * HOUR, T0 + 3.5 * HOUR, T0 + 5 * HOUR]
BOOT = 30                     # seconds before the sensors are back after a restart
SPEED = 3000                  # outage run: a 5 minute round takes 0.1 s
KILLS, KILL_SPEED, SEED = 500, 30_000, 7
ROOT = pathlib.Path(__file__).resolve().parent.parent


# ---- the sensor process ----

def say(*words):
    print(*words, flush=True)


class Told(sensor_sim.Held):
    """Held that tells the parent what it's doing, so the parent can count without asking"""
    def __init__(self, path, journal, clock):
        super().__init__(path)
        if journal == "default":
            self.db.execute("PRAGMA journal_mode=DELETE")
        self.clock = clock

    def waiting(self):
        say("wait", round(self.clock()), sum(self.count(s) for s in sensor_sim.SENSORS))

    def add(self, r):
        say("take", r["sensor_id"], r["ts"])    # said first, so a kill during the write still counts
        super().add(r)
        say("saved", r["sensor_id"], r["ts"])
        self.waiting()

    def remove(self, sensor_id, n):
        super().remove(sensor_id, n)
        self.waiting()


class Finished(Exception):
    pass


def link_down(mode, t):
    """is the farm's internet down at time t"""
    if mode == "outage":
        return DOWN[0] <= t < DOWN[1]
    if mode == "flaky":                              # half of all rounds, the same ones every run
        return random.Random(SEED * 1_000_003 + int(t // PERIOD)).random() < 0.5
    return False


def child(url, path, journal, mode, start, end, speed):
    now = [start]

    def sleep(s):
        if now[0] + s >= end:
            raise Finished
        time.sleep(s / speed)
        now[0] += s

    def post(endpoint, batch):
        return 0 if link_down(mode, now[0]) else sensor_sim.post(endpoint, batch)

    held = Told(path, journal, lambda: now[0])
    held.waiting()
    try:
        sensor_sim.run_live(url, int((end - start) // PERIOD) + 2, poster=post,
                            clock=lambda: now[0], sleep=sleep, held=held)
    except Finished:
        pass


# ---- the parent, which does the killing ----

class Cloud:
    """local_api.py in a thread, counting every write so repeats show up"""
    def __init__(self):
        self.srv = local_api.make_server(0, ":memory:")
        self.srv.handle_error = lambda *a: None     # a killed sensor hangs up mid request, that's expected
        self.table, self.writes = lf._table, 0
        insert = self.table._insert

        def counted(Item):
            self.writes += 1
            insert(Item)

        self.table._insert = counted
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/readings"

    def keys(self):
        return {(s, int(t)) for s, t in self.table.db.execute("SELECT sensor_id, ts FROM readings")}

    def close(self):
        self.srv.shutdown(); self.srv.server_close()


class Log:
    def __init__(self):
        self.taken, self.saved, self.timeline, self.now = set(), set(), [], T0

    def read(self, line):
        kind, a, b = line.split()
        if kind == "take":
            self.taken.add((a, int(b)))
            self.now = max(self.now, int(b))      # a restart never goes back to a slot that already happened
        elif kind == "saved":
            self.saved.add((a, int(b)))
        else:
            self.now = max(self.now, int(a))
            self.timeline.append((int(a), int(b)))


def sensors(url, path, mode, start, end, speed, log, kill_after, kill_from=None, journal="wal"):
    """run one sensor process and maybe kill it, kill_after real seconds from its first line,
    or from sim time kill_from if that's given. None for kill_after lets it finish.

    the delay is random, so the kill doesn't line up with anything the sensors are doing.
    returns True if it got killed.
    """
    cmd = [sys.executable, "-m", "experiments.restart_experiment", "--child",
           url, str(path), journal, mode, str(start), str(end), str(speed)]
    p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, text=True)
    timer = None
    for line in p.stdout:
        if not line.endswith("\n"):
            continue                       # half a line, cut off by the kill
        log.read(line)
        if kill_after is not None and timer is None and (kill_from is None or log.now >= kill_from):
            timer = threading.Timer(kill_after, p.kill)
            timer.start()
    code = p.wait()
    if timer:
        timer.cancel()
    elif code:
        raise RuntimeError(f"sensor process failed with {code}")
    return code != 0


def tally(log, cloud, path):
    """what became of every reading the sensors took"""
    stored = cloud.keys()
    on_disk = set()
    if path != ":memory:":
        db = sqlite3.connect(path)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        held = [json.loads(body) for body, in db.execute("SELECT reading FROM held")]
        on_disk = {(r["sensor_id"], r["ts"]) for r in held}
        db.close()
    lost = log.taken - stored - on_disk
    return {"taken": len(log.taken), "stored": len(log.taken & stored), "still_held": len(log.taken & on_disk),
            "lost": len(lost), "lost_before_saved": len(lost - log.saved),
            "written_twice": cloud.writes - len(stored)}


def outage(path):
    cloud, log, rng, start, restarts = Cloud(), Log(), random.Random(SEED), T0, []
    for mark in RESTARTS:
        assert sensors(cloud.url, path, "outage", start, END, SPEED, log,
                       kill_after=rng.uniform(0, PERIOD / SPEED), kill_from=mark)
        restarts.append(log.now)
        start = log.now + BOOT
    sensors(cloud.url, path, "outage", start, END, SPEED, log, kill_after=None)
    out = tally(log, cloud, path)
    cloud.close()
    hours = lambda t: round((t - T0) / HOUR, 4)
    out["restart_hours"] = [hours(t) for t in restarts]
    out["timeline"] = [[hours(t), n] for t, n in log.timeline]
    return out


def kills(path, journal="wal", n=KILLS):
    cloud, log, rng, start, landed = Cloud(), Log(), random.Random(SEED), T0, 0
    for _ in range(n):
        far = start + 1000 * PERIOD          # the kill always comes long before this
        landed += sensors(cloud.url, path, "flaky", start, far, KILL_SPEED, log,
                          kill_after=rng.uniform(0, 0.2), journal=journal)
        start = log.now + BOOT
    sensors(cloud.url, path, "up", start, start + 3 * PERIOD, KILL_SPEED, log,   # link up, send what's left
            kill_after=None, journal=journal)
    out = tally(log, cloud, path)
    cloud.close()
    out["kills"] = landed
    return out


def write_ms(path, journal, n=200):
    """median time to save one reading, on a fresh file on this computer"""
    held = sensor_sim.Held(path)
    if journal == "default":
        held.db.execute("PRAGMA journal_mode=DELETE")
    times = []
    for i in range(n):
        reading = {"sensor_id": sensor_sim.SENSORS[0], "ts": T0 + i * PERIOD, "soil_moisture": 30.0}
        t = time.perf_counter()
        held.add(reading)
        times.append(time.perf_counter() - t)
    held.db.close()
    return round(statistics.median(times) * 1000, 2)


def main():
    out = {"date": time.strftime("%Y-%m-%d"), "sensors": len(sensor_sim.SENSORS), "period_s": PERIOD,
           "hours": (END - T0) // HOUR, "down_hours": [(t - T0) / HOUR for t in DOWN], "boot_s": BOOT,
           "seed": SEED, "write_ms": {}, "outage": {}, "kills": {}}
    with tempfile.TemporaryDirectory() as tmp:
        for name, path in (("memory", ":memory:"), ("disk", str(pathlib.Path(tmp) / "outage.db"))):
            out["outage"][name] = outage(path)
            print("outage", name, {k: v for k, v in out["outage"][name].items() if k != "timeline"})
        for name, path, journal in (("memory", ":memory:", "wal"),
                                    ("default", str(pathlib.Path(tmp) / "default.db"), "default"),
                                    ("disk", str(pathlib.Path(tmp) / "kills.db"), "wal")):
            out["kills"][name] = kills(path, journal)
            print("kills ", name, out["kills"][name])
        for name, journal in (("default", "default"), ("disk", "wal")):
            out["write_ms"][name] = write_ms(str(pathlib.Path(tmp) / f"time_{name}.db"), journal)
        print("write ms", out["write_ms"])
    folder = ROOT / "results"; folder.mkdir(exist_ok=True)
    (folder / "restart.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print("saved results/restart.json")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        url, path, journal, mode, start, end, speed = sys.argv[2:]
        child(url, path, journal, mode, int(float(start)), int(float(end)), float(speed))
    else:
        main()
