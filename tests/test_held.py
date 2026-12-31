"""checks on the saved queue: who gets a saved reading, what a 400 means, and crossing off twice"""
import contextlib, io, json, pathlib, sqlite3, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import sensor_sim

tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # windows keeps open sqlite files locked
folder = pathlib.Path(tmp.name)
now = [1000.0]


def sleep(s):
    now[0] += max(s, 0)


def live(endpoint, answer, held, rounds=1):
    """run_live on the fake clock, returns the stats and every batch that was posted"""
    posted = []

    def poster(url, batch):
        posted.append(batch)
        return answer(batch)

    st = sensor_sim.run_live(endpoint, rounds, retries=0, poster=poster, clock=lambda: now[0], sleep=sleep, held=held)
    now[0] += 300
    return st, posted


# the name a queue is saved under never holds the password or the query string
assert sensor_sim.destination("https://me:secret@Farm.example:8443/ingest?key=abc#x") == "https://farm.example:8443/ingest"
assert sensor_sim.destination("http://a.example") != sensor_sim.destination("http://b.example")

# readings saved for one endpoint never go to another, and the first one still gets them later
path = str(folder / "two.db")
st, _ = live("http://a.example/ingest", lambda b: 503, sensor_sim.Held(path))
assert st["held"] == 3, st
st, posted = live("http://b.example/ingest", lambda b: 200, sensor_sim.Held(path))
assert (st["carried"], st["delivered"], sum(map(len, posted))) == (0, 3, 3), (st, posted)
st, _ = live("http://a.example/ingest", lambda b: 200, sensor_sim.Held(path))
assert (st["carried"], st["delivered"], st["held"]) == (3, 6, 0), st

# a file from before queues had a destination isn't sent anywhere until someone says where
path = str(folder / "old.db")
db = sqlite3.connect(path)
with db:
    db.execute("CREATE TABLE held (id INTEGER PRIMARY KEY, sensor_id TEXT, reading TEXT)")
    for s in sensor_sim.SENSORS:
        db.execute("INSERT INTO held (sensor_id, reading) VALUES (?, ?)", (s, json.dumps(sensor_sim.reading(s, 600))))
db.close()
assert sensor_sim.Held(path).unassigned() == 3
st, _ = live("http://a.example", lambda b: 200, sensor_sim.Held(path))
assert (st["carried"], st["delivered"]) == (0, 3) and sensor_sim.Held(path).unassigned() == 3, st
argv, err = sys.argv, io.StringIO()
sys.argv = ["sensor_sim.py", "--live", "1", "--endpoint", "http://127.0.0.1:9", "--held", path]
try:
    with contextlib.redirect_stderr(err):
        sensor_sim.main()
except SystemExit as e:
    assert e.code == 2, e.code
else:
    raise AssertionError("ran with an unlabelled backlog and no --claim-held")
finally:
    sys.argv = argv
assert "--claim-held" in err.getvalue(), err.getvalue()
claimed = sensor_sim.Held(path)
claimed.claim("http://a.example")
st, _ = live("http://a.example", lambda b: 200, sensor_sim.Held(path))
assert (st["carried"], st["delivered"]) == (3, 6) and sensor_sim.Held(path).unassigned() == 0, st

# a 400 that doesn't say what was wrong keeps the batch aside: not lost, not sent again, nothing stuck behind it
held = sensor_sim.Held(str(folder / "bare.db"))
st, posted = live("http://a.example", lambda b: 400, held)
assert (st["lost"], st["set_aside"], st["held"], len(posted)) == (0, 3, 0, 3), (st, posted)
st, posted = live("http://a.example", lambda b: 200, held)
assert (st["delivered"], sum(map(len, posted)), st["set_aside"]) == (3, 3, 3), (st, posted)

# the pile set aside is capped, and what falls off the end counts as lost
st = sensor_sim.run_live("http://a.example", 5, retries=0, poster=lambda u, b: 400, clock=lambda: now[0],
                         sleep=sleep, hold_max=2)
assert (st["sent"], st["set_aside"], st["lost"], st["held"]) == (15, 6, 9, 0), st


# a 400 that names every reading in the batch is a real refusal, so those count as lost
class Refuses(BaseHTTPRequestHandler):
    def do_POST(self):
        sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        named = range(len(sent)) if self.path == "/all" else range(len(sent) - 1)
        body = json.dumps({"error": "no good readings", "rejected": [{"index": i, "error": "bad"} for i in named]})
        self.send_response(400)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), Refuses)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}"
for route, lost, aside in (("/all", 3, 0), ("/some", 0, 3)):
    st = sensor_sim.run_live(url + route, 1, retries=0, clock=lambda: now[0], sleep=sleep)
    assert (st["lost"], st["set_aside"], st["held"]) == (lost, aside, 0), (route, st)
server.shutdown()

# crossing the same readings off twice leaves newer ones alone, even when the newest row was the one removed
held = sensor_sim.Held(str(folder / "twice.db"))
for ts in (1, 2):
    held.add({"sensor_id": "a", "ts": ts})
ids = [i for i, _ in held.rows("a", 2)]
held.remove(ids)
held.add({"sensor_id": "a", "ts": 3})
held.remove(ids)
assert [r["ts"] for r in held.oldest("a", 5)] == [3], held.oldest("a", 5)

# a full pile is only trimmed after the send has been tried, so a link that comes back loses nothing
answers = iter([503] * 9 + [200] * 3)
st = sensor_sim.run_live("http://a.example", 4, retries=0, poster=lambda u, b: next(answers), clock=lambda: now[0],
                         sleep=sleep, hold_max=3, held=sensor_sim.Held(str(folder / "full.db")))
assert (st["sent"], st["delivered"], st["lost"], st["held"]) == (12, 12, 0, 0), st

# the query string says which place it is: farm a's readings don't go to farm b. a new key is the same place
path = str(folder / "farms.db")
st, _ = live("http://a.example/ingest?farm=a&key=old", lambda b: 503, sensor_sim.Held(path))
st, posted = live("http://a.example/ingest?farm=b&key=old", lambda b: 200, sensor_sim.Held(path))
assert (st["carried"], st["delivered"], sum(map(len, posted))) == (0, 3, 3), (st, posted)
st, _ = live("http://a.example/ingest?key=new&farm=a", lambda b: 200, sensor_sim.Held(path))
assert (st["carried"], st["delivered"], st["held"]) == (3, 6, 0), st
assert "farm" not in sensor_sim.destination("http://a.example/ingest?farm=a")

print("ok")

# readings waiting for a different address get mentioned, so they aren't forgotten
path = str(folder / "other.db")
other = sensor_sim.Held(path)
other.bind("http://a.example/ingest?key=secret123")
other.add(sensor_sim.reading(sensor_sim.SENSORS[0], 600))
argv, out, real = sys.argv, io.StringIO(), sensor_sim.run_live
sys.argv = ["sensor_sim.py", "--live", "1", "--endpoint", "http://b.example/ingest", "--held", path]
sensor_sim.run_live = lambda *a, **k: {"sent": 0, "delivered": 0, "lost": 0, "attempts": 0, "seconds": 0}
try:
    with contextlib.redirect_stdout(out):
        sensor_sim.main()
finally:
    sys.argv, sensor_sim.run_live = argv, real
assert "1 saved reading in" in out.getvalue() and "different --endpoint" in out.getvalue(), out.getvalue()
assert "secret123" not in out.getvalue() and "a.example" not in out.getvalue(), out.getvalue()

# ones saved under the old name, without the query string, get their own hint, and set aside ones don't count
path = str(folder / "oldname.db")
old = sensor_sim.Held(path)
old.bind("http://a.example/ingest")
for s in sensor_sim.SENSORS:
    old.add(sensor_sim.reading(s, 600))
old.set_aside([old.rows(sensor_sim.SENSORS[0], 1)[0][0]])
assert sensor_sim.Held(path).elsewhere("http://a.example/ingest?farm=1") == (2, 2)
assert sensor_sim.Held(path).elsewhere("http://b.example/ingest") == (2, 0)
assert sensor_sim.Held(path).elsewhere("http://a.example/ingest") == (0, 0)
