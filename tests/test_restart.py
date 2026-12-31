"""held readings have to survive the script stopping at any point (no network, no AWS).

every write, send and cross off is a step. the script is stopped at step 1, then in a fresh run at
step 2, and so on until a run gets to the end, and each time it's started again on the same file.

run: python tests/test_restart.py
"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sensor_sim

sensor_sim.SENSORS = ("a", "b")
sensor_sim.report_offset = lambda s, period=300: {"a": 10, "b": 20}[s]


class Stop(BaseException):
    """the process dying. not an Exception, so nothing in the sender can catch it"""


def play(path, stop_at):
    """8 rounds with the link down for rounds 2 to 5, stopping at step stop_at, then 2 more rounds.

    returns (readings that finished being saved, what the API ended up with, the second run's stats,
    whether the first run actually got stopped, repeats sent to the API)
    """
    now, steps, saved, cloud, repeats = [0.0], [0], {}, {}, [0]

    def step():
        steps[0] += 1
        if steps[0] == stop_at:
            raise Stop

    class Watched(sensor_sim.Held):
        def add(self, r):
            step()
            super().add(r)
            saved[r["sensor_id"], r["ts"]] = r
            step()

        def remove(self, ids):
            step()
            super().remove(ids)
            step()

    def post(endpoint, batch):
        step()                                   # stopped before the API got it
        if 300 <= now[0] < 1500:
            return 0
        for r in batch:
            key = r["sensor_id"], r["ts"]
            repeats[0] += key in cloud
            cloud[key] = r
        step()                                   # stored, but stopped before hearing back
        return 200

    def clock(): return now[0]
    def nap(s): now[0] += s
    live = dict(endpoint="x", retries=1, poster=post, clock=clock, sleep=nap)

    first, stopped = Watched(path), False
    try:
        sensor_sim.run_live(rounds=8, held=first, **live)
    except Stop:
        stopped = True
    stop_at = 0                                  # only the first run gets stopped
    now[0] += 30                                 # reboot
    now[0] = max(now[0], 1500)                   # the link is back for the second run
    second = Watched(path)
    st = sensor_sim.run_live(rounds=2, held=second, **live)
    first.db.close(); second.db.close()
    return saved, cloud, st, stopped, repeats[0]


def every_stop(folder, in_memory=False):
    """try each step in turn. returns (steps tried, stops that lost a saved reading, stops that resent)"""
    lossy, resent, k = 0, 0, 0
    while True:
        k += 1
        path = ":memory:" if in_memory else os.path.join(folder, f"held{k}.db")
        saved, cloud, st, stopped, repeats = play(path, k)
        if not stopped:
            return k - 1, lossy, resent
        missing = [key for key in saved if key not in cloud]
        lossy += bool(missing)
        resent += bool(repeats)
        if not in_memory:
            assert not missing, (k, missing)
            assert st["held"] == 0 and st["lost"] == 0, (k, st)
            assert all(cloud[key] == r for key, r in saved.items()), k    # sent exactly as it was taken
            assert st["sent"] + st["carried"] == st["delivered"], (k, st)


with tempfile.TemporaryDirectory() as tmp:
    steps, lossy, resent = every_stop(tmp)
    assert steps > 50 and lossy == 0, (steps, lossy)
    assert resent > 0                            # stopping between "stored" and "crossed off" sends it again
    print(f"restart test passed: stopped at each of {steps} steps, nothing saved was lost "
          f"({resent} stops meant sending a stored reading again)")

    # the same run with the pile in memory does lose readings, so the check above can fail
    steps, lossy, _ = every_stop(tmp, in_memory=True)
    assert lossy > 0, lossy
    print(f"restart test passed: kept in memory, {lossy} of those {steps} stops lost readings")

    # what's left over is picked up by the next run, oldest first, and counted
    path = os.path.join(tmp, "left.db")
    held = sensor_sim.Held(path)
    assert held.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert held.db.execute("PRAGMA synchronous").fetchone()[0] == 2            # 2 is FULL
    for ts in (5, 1, 9):
        held.add({"sensor_id": "a", "ts": ts})
    held.db.close()
    again = sensor_sim.Held(path)
    assert [r["ts"] for r in again.oldest("a", 2)] == [5, 1]                   # arrival order, like a queue
    again.remove([i for i, _ in again.rows("a", 2)])
    assert [r["ts"] for r in again.oldest("a", 9)] == [9] and again.count("b") == 0
    again.db.close()
    print("restart test passed: 4 file checks")
