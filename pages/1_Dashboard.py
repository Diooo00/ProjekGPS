"""Halaman Dashboard ringkasan wilayah, graf jalan, dan data restoran."""

from __future__ import annotations

import streamlit as st

from src.config import APP_SHORT_TITLE

st.set_page_config(page_title=f"Dashboard | {APP_SHORT_TITLE}", page_icon="📊", layout="wide")

st.title("Dashboard Ringkasan Operasional")
st.info(
    "Halaman ini akan menampilkan ringkasan KPI wilayah operasional, statistik graf "
    "jaringan jalan OpenStreetMap, dan distribusi restoran setelah modul akuisisi data "
    "diimplementasikan pada fase berikutnya."
)