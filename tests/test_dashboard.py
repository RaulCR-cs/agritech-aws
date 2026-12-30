"""the dashboard's latest reading (no streamlit, no AWS). run: python tests/test_dashboard.py"""
import os, sqlite3, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import latest

def farm(rows):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE readings (sensor_id TEXT, ts INTEGER, soil_moisture REAL)")
    db.executemany("INSERT INTO readings VALUES (?, ?, ?)", rows)
    return db

new, old = ("field-A", 200, 75.0), ("field-A", 100, 25.0)
other = ("greenhouse-1", 300, 10.0)
for rows in ([new, old, other], [old, new, other]):
    assert latest.soil_moisture(farm(rows), "field-A") == 75, rows
assert latest.soil_moisture(farm([other]), "field-A") is None
assert latest.soil_moisture(farm([]), "field-A") is None
print("dashboard tests passed: 4 checks")
