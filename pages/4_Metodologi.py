"""Halaman dokumentasi metodologi, sumber data, dan batasan sistem."""

from __future__ import annotations

import streamlit as st

from src.config import APP_SHORT_TITLE

st.set_page_config(page_title=f"Metodologi | {APP_SHORT_TITLE}", page_icon="📘", layout="wide")

st.title("Metodologi & Batasan Sistem")
st.info(
    "Halaman ini akan menjelaskan arsitektur pemodelan graf berarah OSMnx, "
    "mekanisme edge snapping & virtual node, algoritma Dijkstra, Yen's K-Shortest Loopless Paths, "
    "metrik evaluasi rute, atribusi OpenStreetMap, serta batasan model simulasi."
)