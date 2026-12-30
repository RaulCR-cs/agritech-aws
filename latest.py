"""the newest reading for a sensor. kept out of dashboard.py so it can be tested without streamlit."""

def soil_moisture(db, sensor):
    """by the reading's own time, since held readings can arrive late. None if there aren't any"""
    row = db.execute("SELECT soil_moisture FROM readings WHERE sensor_id = ? ORDER BY ts DESC, rowid DESC LIMIT 1",
                     (sensor,)).fetchone()
    return None if row is None else row[0]
