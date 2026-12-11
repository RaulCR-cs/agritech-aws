"""Streamlit dashboard for the sensor readings.  Run: streamlit run dashboard.py"""
import sqlite3
import pandas as pd
import streamlit as st
st.title("Farm sensors")
df = pd.read_sql("SELECT * FROM readings", sqlite3.connect("farm.db"))
df["time"] = pd.to_datetime(df.ts, unit="s")
sensor = st.selectbox("Sensor", sorted(df.sensor_id.unique()))
d = df[df.sensor_id == sensor].set_index("time")
st.line_chart(d[["temp_c", "humidity", "soil_moisture"]])
st.metric("Latest soil moisture", f"{d.soil_moisture.iloc[-1]}%")
