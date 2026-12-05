from __future__ import annotations

import streamlit as st

from src.config import APP_SHORT_TITLE, APP_VERSION, ensure_directories
from src.ui_pages import (
    render_dashboard_page,
    render_data_area_page,
    render_methodology_page,
    render_simulation_page,
)
from src.ui_state import init_session_state

ensure_directories()

st.set_page_config(
    page_title=f"{APP_SHORT_TITLE} ({APP_VERSION})",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Gaya CSS ringan bertema akademis dan kontras tinggi
st.markdown(
    """
    <style>
        .block-container {
            padding-top: 1.5rem;
            padding-bottom: 2rem;
        }
        .app-header {
            background: #FFFFFF;
            border: 1px solid #CBD5E1;
            border-left: 5px solid #1D4ED8;
            border-radius: 8px;
            padding: 1rem 1.25rem;
            margin-bottom: 1.25rem;
        }
        .app-header-title {
            font-size: 1.35rem;
            font-weight: 700;
            color: #0F172A;
            margin: 0;
        }
        .app-header-sub {
            font-size: 0.9rem;
            color: #475569;
            margin: 0.25rem 0 0 0;
        }
        .status-pill {
            display: inline-block;
            padding: 0.2rem 0.65rem;
            border-radius: 999px;
            font-size: 0.8rem;
            font-weight: 600;
            margin-top: 0.45rem;
        }
        .status-ready {
            background: #DBEAFE;
            color: #1E40AF;
        }
        .status-idle {
            background: #F1F5F9;
            color: #475569;
        }
    </style>
    """,
    unsafe_allow_html=True,
)

init_session_state()

PAGES = (
    "Dashboard",
    "Data dan Wilayah",
    "Simulasi Pengantaran",
    "Metodologi",
)

# ---------------------------------------------------------------------------
# Sidebar: Navigasi & Ringkasan Status Global
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### Navigasi Aplikasi")
    selected_page = st.radio(
        "Pilih Halaman",
        options=PAGES,
        index=PAGES.index(st.session_state["current_page"]),
        key="sidebar_nav_radio",
        label_visibility="collapsed",
    )
    st.session_state["current_page"] = selected_page

    st.divider()
    st.markdown("### Status Sesi")
    g_status = st.session_state["graph_status"]
    if g_status["loaded"]:
        st.success(f"Wilayah aktif:\n{st.session_state['active_area_name']}")
        st.caption(
            f"Luas: {st.session_state['active_area_km2']:.2f} km²\n"
            f"Node: {g_status['node_count']:,} | Edge: {g_status['edge_count']:,}\n"
            f"Restoran: {len(st.session_state['restaurants']):,}"
        )
    else:
        st.info("Belum ada wilayah dimuat.")

# ---------------------------------------------------------------------------
# Header Utama dengan Status
# ---------------------------------------------------------------------------
area_label = st.session_state["active_area_name"] or "Belum ada wilayah aktif"
is_loaded = st.session_state["graph_status"]["loaded"]
pill_class = "status-ready" if is_loaded else "status-idle"
pill_text = f"Jaringan Siap — {area_label}" if is_loaded else "Menunggu Pemuatan Data OSM"

st.markdown(
    f"""
    <div class="app-header">
        <p class="app-header-title">Sistem Simulasi Rute Pengantaran & Rute Alternatif</p>
        <p class="app-header-sub">
            Analisis jaringan jalan OpenStreetMap dengan Edge Snapping, Dijkstra, dan Yen's K-Shortest Paths
        </p>
        <span class="status-pill {pill_class}">{pill_text}</span>
    </div>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Perutean Halaman (tanpa mereset session_state)
# ---------------------------------------------------------------------------
if selected_page == "Dashboard":
    render_dashboard_page()
elif selected_page == "Data dan Wilayah":
    render_data_area_page()
elif selected_page == "Simulasi Pengantaran":
    render_simulation_page()
elif selected_page == "Metodologi":
    render_methodology_page()