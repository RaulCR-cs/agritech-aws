"""streamlit dashboard for the sensor readings. run: streamlit run dashboard.py"""
import sqlite3
import pandas as pd
import streamlit as st
import latest
st.title("Farm sensors")
db = sqlite3.connect("farm.db")
try:
    df = pd.read_sql("SELECT * FROM readings", db)
except pd.errors.DatabaseError:  # no table yet
    df = pd.DataFrame()
if df.empty:
    st.info("No readings yet. Run python sensor_sim.py first.")
    st.stop()
df["time"] = pd.to_datetime(df.ts, unit="s")
sensor = st.selectbox("Sensor", sorted(df.sensor_id.unique()))
d = df[df.sensor_id == sensor].set_index("time")
st.line_chart(d[["temp_c", "humidity", "soil_moisture"]])
st.metric("Latest soil moisture", f"{latest.soil_moisture(db, sensor)}%")
