"""Halaman-halaman UI Streamlit: Dashboard, Data & Wilayah, Simulasi, dan Metodologi."""

from __future__ import annotations

import logging
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from src.config import (
    CRS_WGS84,
    CUSTOMER_COUNT_RANGE,
    DEFAULT_MIN_SEPARATION_M,
    DEFAULT_SEARCH_RADIUS_KM,
    DETOUR_RATIO_RANGE,
    EDGE_OVERLAP_RANGE,
    K_CANDIDATES_RANGE,
    MAX_ALTERNATIVES_RANGE,
    MIN_SEPARATION_RANGE_M,
    SEARCH_RADIUS_RANGE_KM,
    SNAP_DISTANCE_RANGE_M,
)
from src.map_visualization import (
    MapLayerConfig,
    extract_validated_map_click,
    render_delivery_map,
)
from src.metrics import (
    OVERLAP_DEFINITION_NOTE,
    SNAP_SEPARATION_NOTE,
    build_distance_chart_dataframe,
    build_metrics_dataframe,
    build_tradeoff_chart_dataframe,
    compute_route_metrics,
    generate_neutral_summary,
)
from src.osm_service import OSMServiceError
from src.simulation import (
    CustomerPoint,
    Restaurant,
    create_delivery_order,
    generate_random_customers,
    validate_and_snap_customer,
)
from src.ui_state import (
    add_manual_restaurant,
    build_route_comparison_table,
    get_active_customer,
    get_selected_restaurant,
    import_manual_restaurants_csv,
    invalidate_route_results,
    load_osm_area,
    load_osm_area_from_bbox,
    reset_simulation_state,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 1. Halaman Dashboard
# ---------------------------------------------------------------------------

def render_dashboard_page() -> None:
    st.subheader("Ringkasan Sistem & Status Wilayah Aktif")
    st.caption(
        "Simulasi penentuan rute pengantaran utama (Dijkstra) dan rute alternatif "
        "(Yen's K-Shortest Loopless Paths) pada jaringan jalan nyata OpenStreetMap."
    )

    graph_status = st.session_state["graph_status"]
    restaurants = st.session_state["restaurants"]
    customers = st.session_state["customer_points"]
    routes = st.session_state["route_results"]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Wilayah Aktif", st.session_state["active_area_name"] or "Belum Dimuat")
    c2.metric("Node / Edge Graf", f"{graph_status['node_count']:,} / {graph_status['edge_count']:,}")
    c3.metric("Restoran Tersedia", f"{len(restaurants):,}")
    c4.metric("Rute Terhitung", f"{len(routes)}")

    if st.session_state.get("area_warning"):
        st.warning(st.session_state["area_warning"])

    st.divider()

    col_left, col_right = st.columns([1.2, 1])
    with col_left:
        st.markdown("#### Alur Kerja Simulasi")
        st.markdown(
            """
            1. **Data dan Wilayah:** Muat batas administratif, graf jaringan jalan berarah (terproyeksi ke UTM metrik), dan POI restoran dari OpenStreetMap.
            2. **Simulasi Pengantaran:** Pilih restoran, tentukan lokasi pelanggan (klik peta atau generator acak), lalu hitung rute utama & alternatif berbasis *edge snapping*.
            3. **Analisis & Visualisasi:** Bandingkan jarak tempuh, *detour*, *edge overlap*, serta inspeksi tiap rute secara interaktif di peta.
            4. **Metodologi:** Lihat penjelasan algoritma, model graf berarah, dan formulasi metrik evaluasi.
            """
        )

    with col_right:
        st.markdown("#### Status Sesi Saat Ini")
        if graph_status["loaded"]:
            g_sum = st.session_state.get("graph_summary") or {}
            fetched_at = st.session_state.get("active_area_fetched_at") or "-"
            raw_src_type = st.session_state.get("active_area_source_type")
            if raw_src_type == "bbox":
                src_type = "Bounding Box Manual"
            elif raw_src_type == "radius":
                src_type = "Radius Sekitar Lokasi"
            else:
                src_type = "Poligon Administratif OSM"
            st.success(graph_status["message"])
            st.write(
                f"- **Luas wilayah:** {st.session_state['active_area_km2']:.2f} km² ({src_type})\n"
                f"- **Waktu pengambilan data:** {fetched_at}\n"
                f"- **Tipe jaringan:** `{st.session_state['network_type']}` | **CRS Metrik:** `{st.session_state['graph_crs']}`\n"
                f"- **Konektivitas graf:** WCC = {g_sum.get('weakly_connected_components', '-')} | "
                f"SCC = {g_sum.get('strongly_connected_components', '-')} | "
                f"Edge satu arah = {g_sum.get('oneway_edge_count', '-')}\n"
                f"- **Pelanggan tersimpan:** {len(customers)} titik | "
                f"**Status rute:** {'Tersedia' if routes else 'Belum dihitung'}"
            )
        else:
            st.info(
                "Belum ada data wilayah yang dimuat. Buka halaman **Data dan Wilayah** "
                "di sidebar untuk memuat jaringan jalan OpenStreetMap."
            )

    if routes:
        st.markdown("#### Ringkasan Hasil Rute Terakhir")
        active_order = st.session_state.get("active_order") or {}
        meta = active_order.get("metadata", {}) if isinstance(active_order, dict) else {}
        dash_metrics = compute_route_metrics(
            route_results=routes,
            origin_snap_distance_m=float(meta.get("restaurant_snap_distance_m") or 0.0),
            destination_snap_distance_m=float(meta.get("customer_snap_distance_m") or 0.0),
        )
        primary_m = dash_metrics[0]
        alts_m = [m for m in dash_metrics if m.route_type == "alternatif"]
        dk1, dk2, dk3 = st.columns(3)
        dk1.metric("Jarak Rute Utama", f"{primary_m.network_distance_km:.3f} km")
        if alts_m:
            best_alt = min(alts_m, key=lambda m: m.network_distance_m)
            dk2.metric("Alternatif Terpendek", f"{best_alt.network_distance_km:.3f} km")
            dk3.metric("Detour Terkecil", f"+{best_alt.detour_percentage:.2f}%")
        else:
            dk2.metric("Alternatif Terpendek", "-")
            dk3.metric("Detour Terkecil", "-")

        st.dataframe(
            build_metrics_dataframe(dash_metrics),
            use_container_width=True,
            hide_index=True,
        )
        st.info(generate_neutral_summary(dash_metrics))


# ---------------------------------------------------------------------------
# 2. Halaman Data dan Wilayah
# ---------------------------------------------------------------------------

def render_data_area_page() -> None:
    st.subheader("Data Spasial & Wilayah Operasional")

    col_form, col_info = st.columns([1.25, 1])

    with col_form:
        input_mode = st.radio(
            "Metode Pemilihan Wilayah",
            options=["Pencarian Lokasi Bebas (OSM + Radius)", "Bounding Box Manual (Koordinat WGS84)"],
            horizontal=True,
            key="area_input_mode_radio",
        )

        if input_mode == "Pencarian Lokasi Bebas (OSM + Radius)":
            with st.form("load_area_form", clear_on_submit=False):
                st.markdown("##### Cari Lokasi dari OpenStreetMap")
                place_input = st.text_input(
                    "Nama Lokasi (Kawasan, Kampus, Jalan, Kecamatan, atau Kota)",
                    value=st.session_state["active_area_name"] or "Malioboro, Yogyakarta",
                    placeholder="Contoh: Malioboro Yogyakarta, Kampus UGM, Alun-Alun Bandung, Gondokusuman",
                )
                radius_km = st.slider(
                    "Radius Area Operasional (km)",
                    min_value=float(SEARCH_RADIUS_RANGE_KM[0]),
                    max_value=float(SEARCH_RADIUS_RANGE_KM[1]),
                    value=float(st.session_state.get("search_radius_km", DEFAULT_SEARCH_RADIUS_KM)),
                    step=0.25,
                    help=(
                        "Otomatis dipakai jika lokasi berupa titik/tempat/jalan atau poligon kota terlalu luas (> 50 km²). "
                        "Centang opsi di bawah jika ingin selalu memakai radius."
                    ),
                )
                force_radius = st.checkbox(
                    "Selalu gunakan radius sekitar titik pusat (abaikan batas poligon administratif)",
                    value=bool(st.session_state.get("force_radius", False)),
                )
                c_net, c_cafe = st.columns([1, 1])
                with c_net:
                    net_type = st.selectbox(
                        "Tipe Jaringan Jalan",
                        options=["drive", "drive_service", "all"],
                        index=["drive", "drive_service", "all"].index(st.session_state["network_type"])
                        if st.session_state["network_type"] in ("drive", "drive_service", "all")
                        else 0,
                    )
                with c_cafe:
                    st.write("")
                    st.write("")
                    include_cafes = st.checkbox(
                        "Sertakan kafe (amenity=cafe)",
                        value=bool(st.session_state.get("include_cafes", False)),
                    )

                submit_load = st.form_submit_button("Muat Wilayah & Jaringan Jalan", type="primary")

            if submit_load:
                if not place_input.strip():
                    st.error("Nama lokasi tidak boleh kosong.")
                else:
                    with st.spinner(f"Mengunduh graf jaringan jalan & POI restoran untuk '{place_input}'..."):
                        try:
                            load_osm_area(
                                place_name=place_input,
                                network_type=net_type,
                                include_cafes=include_cafes,
                                radius_km=float(radius_km),
                                force_radius=bool(force_radius),
                            )
                            st.success(st.session_state["graph_status"]["message"])
                            if st.session_state.get("area_warning"):
                                st.info(st.session_state["area_warning"])
                        except OSMServiceError as exc:
                            logger.warning("OSMServiceError saat memuat wilayah '%s': %s", place_input, exc)
                            st.error(str(exc))
                        except Exception:
                            logger.exception("Kesalahan tidak terduga saat memuat wilayah '%s'.", place_input)
                            st.error(
                                "Terjadi kendala saat memuat data wilayah dari OpenStreetMap. "
                                "Periksa koneksi internet atau coba lokasi lain."
                            )
        else:
            existing_bounds = st.session_state.get("active_area_bounds") or (110.365, -7.790, 110.385, -7.775)
            with st.form("load_bbox_form", clear_on_submit=False):
                st.markdown("##### Muat Wilayah dari Bounding Box Manual (EPSG:4326)")
                bbox_label = st.text_input(
                    "Label Wilayah (Opsional)",
                    value="",
                    placeholder="Contoh: Area Uji Pusat Kota",
                )
                b_c1, b_c2 = st.columns(2)
                min_lat = b_c1.number_input("Latitude Selatan (Min Lat)", value=float(existing_bounds[1]), format="%.6f")
                max_lat = b_c2.number_input("Latitude Utara (Max Lat)", value=float(existing_bounds[3]), format="%.6f")
                min_lon = b_c1.number_input("Longitude Barat (Min Lon)", value=float(existing_bounds[0]), format="%.6f")
                max_lon = b_c2.number_input("Longitude Timur (Max Lon)", value=float(existing_bounds[2]), format="%.6f")

                bc_net, bc_cafe = st.columns([1, 1])
                with bc_net:
                    bbox_net_type = st.selectbox(
                        "Tipe Jaringan Jalan",
                        options=["drive", "drive_service", "all"],
                        index=["drive", "drive_service", "all"].index(st.session_state["network_type"])
                        if st.session_state["network_type"] in ("drive", "drive_service", "all")
                        else 0,
                        key="bbox_net_type_select",
                    )
                with bc_cafe:
                    st.write("")
                    st.write("")
                    bbox_include_cafes = st.checkbox(
                        "Sertakan kafe (amenity=cafe)",
                        value=bool(st.session_state.get("include_cafes", False)),
                        key="bbox_include_cafes_cb",
                    )

                submit_bbox = st.form_submit_button("Muat Wilayah dari Bounding Box", type="primary")

            if submit_bbox:
                with st.spinner("Mengunduh graf jaringan jalan & POI restoran pada bounding box..."):
                    try:
                        load_osm_area_from_bbox(
                            min_lat=float(min_lat),
                            max_lat=float(max_lat),
                            min_lon=float(min_lon),
                            max_lon=float(max_lon),
                            area_label=bbox_label,
                            network_type=bbox_net_type,
                            include_cafes=bbox_include_cafes,
                        )
                        st.success(st.session_state["graph_status"]["message"])
                        if st.session_state.get("area_warning"):
                            st.warning(st.session_state["area_warning"])
                    except OSMServiceError as exc:
                        logger.warning("OSMServiceError saat memuat bounding box: %s", exc)
                        st.error(str(exc))
                    except Exception:
                        logger.exception("Kesalahan tidak terduga saat memuat bounding box.")
                        st.error(
                            "Terjadi kendala saat memuat data wilayah dari bounding box. "
                            "Pastikan koordinat valid dan koneksi internet tersedia."
                        )

    with col_info:
        st.markdown("##### Statistik Graf & Metadata Wilayah")
        status = st.session_state["graph_status"]
        g_sum = st.session_state.get("graph_summary") or {}
        m1, m2 = st.columns(2)
        m1.metric("Jumlah Node", f"{status['node_count']:,}")
        m2.metric("Jumlah Edge", f"{status['edge_count']:,}")

        m3, m4 = st.columns(2)
        m3.metric("Luas Wilayah", f"{st.session_state['active_area_km2']:.2f} km²")
        m4.metric("Restoran Terdeteksi", f"{len(st.session_state['restaurants']):,}")

        if status["loaded"]:
            m5, m6 = st.columns(2)
            m5.metric("Weakly Connected (WCC)", f"{g_sum.get('weakly_connected_components', '-')}")
            m6.metric("Strongly Connected (SCC)", f"{g_sum.get('strongly_connected_components', '-')}")

            bounds = st.session_state.get("active_area_bounds")
            bounds_str = (
                f"S={bounds[1]:.5f}, W={bounds[0]:.5f}, N={bounds[3]:.5f}, E={bounds[2]:.5f}"
                if bounds
                else "-"
            )
            st.caption(
                f"Waktu pengambilan data: {st.session_state.get('active_area_fetched_at') or '-'} | "
                f"CRS Metrik: `{st.session_state['graph_crs']}`\n\n"
                f"BBox (WGS84): `{bounds_str}` | Edge satu arah: {g_sum.get('oneway_edge_count', '-')}\n\n"
                f"Wilayah: {st.session_state['active_area_display_name'] or st.session_state['active_area_name']}"
            )
            if st.button("Hapus Data Wilayah Aktif", use_container_width=True):
                reset_simulation_state(keep_area=False)
                st.rerun()

    st.divider()

    # Tambah Restoran Manual (Fallback)
    st.markdown("#### Manajemen Restoran (OSM & Input Manual)")
    if not st.session_state["graph_status"]["loaded"]:
        st.info("Muat wilayah terlebih dahulu untuk melihat daftar restoran atau menambahkan restoran manual.")
        return

    with st.expander("Tambah Restoran Manual atau Impor CSV (di dalam batas wilayah)", expanded=len(st.session_state["restaurants"]) == 0):
        tab_single, tab_csv = st.tabs(["Input Satu Restoran", "Impor Daftar CSV"])

        with tab_single:
            poly = st.session_state["active_polygon"]
            centroid = poly.centroid
            with st.form("add_manual_rest_form", clear_on_submit=True):
                r_name = st.text_input("Nama Restoran", placeholder="Contoh: Warung Simulasi A")
                c_lat, c_lon = st.columns(2)
                r_lat = c_lat.number_input("Latitude", value=float(round(centroid.y, 6)), format="%.6f")
                r_lon = c_lon.number_input("Longitude", value=float(round(centroid.x, 6)), format="%.6f")
                add_btn = st.form_submit_button("Tambah Restoran")

            if add_btn:
                ok, msg, _ = add_manual_restaurant(name=r_name, lon=float(r_lon), lat=float(r_lat))
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        with tab_csv:
            st.caption(
                "Unggah file CSV dengan kolom wajib: `name` (atau `nama`), `latitude` (atau `lat`), "
                "`longitude` (atau `lon`), serta kolom opsional `amenity`. Seluruh data CSV diberi label `MANUAL`."
            )
            uploaded_csv = st.file_uploader(
                "Pilih File CSV Restoran",
                type=["csv"],
                key="manual_rest_csv_uploader",
            )
            if uploaded_csv is not None and st.button("Impor Restoran dari CSV", key="import_csv_btn"):
                added_count, csv_warnings = import_manual_restaurants_csv(uploaded_csv.getvalue())
                if added_count > 0:
                    st.success(f"Berhasil mengimpor {added_count} restoran manual dari CSV.")
                else:
                    st.error("Tidak ada restoran yang berhasil diimpor dari file CSV.")
                for w in csv_warnings[:10]:
                    st.warning(w)
                if len(csv_warnings) > 10:
                    st.warning(f"...dan {len(csv_warnings) - 10} peringatan lainnya.")
                if added_count > 0:
                    st.rerun()

    restaurants = st.session_state["restaurants"]
    if restaurants:
        df_rest = pd.DataFrame(
            [
                {
                    "ID": r["restaurant_id"],
                    "Nama Restoran": r["name"],
                    "Kategori": r.get("amenity", "restaurant"),
                    "Sumber": str(r.get("source", "manual")).upper(),
                    "Latitude": round(float(r["y"]), 6),
                    "Longitude": round(float(r["x"]), 6),
                    "Jarak Snap (m)": (
                        round(float(r["snap_distance_m"]), 1)
                        if r.get("snap_distance_m") is not None
                        else None
                    ),
                }
                for r in restaurants
            ]
        )
        st.dataframe(df_rest, use_container_width=True, hide_index=True)
    else:
        st.warning("Tidak ada POI restoran OSM di wilayah ini. Tambahkan restoran secara manual di atas.")

    st.markdown("#### Pratinjau Peta Wilayah & Sebaran Restoran")
    render_delivery_map(
        polygon=st.session_state["active_polygon"],
        graph=st.session_state["road_graph"],
        restaurants=restaurants,
        selected_restaurant=get_selected_restaurant(),
        source_crs=CRS_WGS84,
        graph_crs=st.session_state["graph_crs"],
        layer_config=MapLayerConfig(
            show_area=True,
            show_road_network=False,
            show_snapping=False,
            show_alternatives=False,
            show_legend=True,
        ),
        enable_click_input=False,
        map_key="area_preview_map",
        height=460,
    )


# ---------------------------------------------------------------------------
# 3. Halaman Simulasi Pengantaran
# ---------------------------------------------------------------------------

def render_simulation_page() -> None:
    st.subheader("Simulasi Pengantaran & Rute Alternatif")

    if not st.session_state["graph_status"]["loaded"]:
        st.warning("Wilayah dan jaringan jalan belum dimuat. Silakan muat data di halaman **Data dan Wilayah**.")
        return

    restaurants = st.session_state["restaurants"]
    if not restaurants:
        st.warning("Belum ada data restoran. Tambahkan restoran di halaman **Data dan Wilayah**.")
        return

    polygon = st.session_state["active_polygon"]
    graph = st.session_state["road_graph"]
    graph_crs = st.session_state["graph_crs"]
    params = st.session_state["simulation_params"]
    layers = st.session_state["map_layers"]

    col_ctrl, col_map = st.columns([1, 2.3], gap="large")

    # === PANEL KIRI: KONTROL ===
    with col_ctrl:
        st.markdown("#### 1. Restoran Asal")
        rest_map = {f"{r['name']} ({r['restaurant_id']})": r["restaurant_id"] for r in restaurants}
        rest_labels = list(rest_map.keys())
        current_rest_id = st.session_state["selected_restaurant_id"]
        default_idx = next(
            (i for i, lbl in enumerate(rest_labels) if rest_map[lbl] == current_rest_id),
            0,
        )
        chosen_label = st.selectbox("Pilih Restoran", options=rest_labels, index=default_idx)
        st.session_state["selected_restaurant_id"] = rest_map[chosen_label]
        selected_rest = get_selected_restaurant()

        if selected_rest and selected_rest.get("snap_distance_m") is not None:
            st.caption(
                f"Sumber: {str(selected_rest.get('source', 'manual')).upper()} | "
                f"Jarak snap jalan: {float(selected_rest['snap_distance_m']):.1f} m"
            )

        st.divider()
        st.markdown("#### 2. Lokasi Pelanggan")
        cust_mode = st.radio(
            "Metode Penentuan Pelanggan",
            options=["Klik Peta (Manual)", "Generate Acak (Terkontrol)"],
            horizontal=False,
        )

        if cust_mode == "Klik Peta (Manual)":
            st.caption("Klik titik mana pun di dalam polygon peta sebelah kanan untuk menetapkan lokasi pelanggan.")
        else:
            c_cnt, c_seed = st.columns(2)
            params["customer_count"] = c_cnt.number_input(
                "Jumlah Titik",
                min_value=CUSTOMER_COUNT_RANGE[0],
                max_value=CUSTOMER_COUNT_RANGE[1],
                value=int(params["customer_count"]),
                step=1,
            )
            params["random_seed"] = c_seed.number_input(
                "Seed Acak",
                min_value=0,
                max_value=99999,
                value=int(params["random_seed"]),
                step=1,
            )
            if st.button("Generate Pelanggan Acak", use_container_width=True):
                res = generate_random_customers(
                    polygon=polygon,
                    graph=graph,
                    count=int(params["customer_count"]),
                    seed=int(params["random_seed"]),
                    max_snap_distance_m=float(params["max_snap_distance_m"]),
                    source_crs=CRS_WGS84,
                    restaurant=selected_rest,
                    min_separation_m=float(params.get("min_separation_m", DEFAULT_MIN_SEPARATION_M)),
                )
                generated = [c.to_dict() for c in res["customers"]]
                st.session_state["customer_points"] = generated
                st.session_state["active_customer_id"] = (
                    generated[0]["customer_id"] if generated else None
                )
                invalidate_route_results()
                if generated:
                    st.success(
                        f"Berhasil membuat {len(generated)} titik pelanggan valid "
                        f"(dari {res['attempts']} percobaan)."
                    )
                else:
                    st.error(
                        "Gagal menemukan titik pelanggan valid dalam batas jarak snap dan jarak minimum restoran saat ini."
                    )
                st.rerun()

        customer_list = st.session_state["customer_points"]
        if customer_list:
            cust_options = {
                f"{c['customer_id']} (snap {float(c['snap_distance_m'] or 0.0):.1f} m)": c["customer_id"]
                for c in customer_list
            }
            cust_labels = list(cust_options.keys())
            active_cid = st.session_state["active_customer_id"]
            c_idx = next(
                (i for i, lbl in enumerate(cust_labels) if cust_options[lbl] == active_cid),
                0,
            )
            selected_clabel = st.selectbox("Pelanggan Aktif", options=cust_labels, index=c_idx)
            st.session_state["active_customer_id"] = cust_options[selected_clabel]

        active_customer = get_active_customer()

        st.divider()
        st.markdown("#### 3. Parameter Routing")
        params["max_alternatives"] = st.slider(
            "Maks. Rute Alternatif",
            min_value=MAX_ALTERNATIVES_RANGE[0],
            max_value=MAX_ALTERNATIVES_RANGE[1],
            value=int(params["max_alternatives"]),
        )
        params["k_candidates"] = st.slider(
            "Jumlah Kandidat Yen (K)",
            min_value=K_CANDIDATES_RANGE[0],
            max_value=K_CANDIDATES_RANGE[1],
            value=int(params["k_candidates"]),
        )
        params["max_detour_ratio"] = st.slider(
            "Batas Maks. Detour Ratio",
            min_value=float(DETOUR_RATIO_RANGE[0]),
            max_value=float(DETOUR_RATIO_RANGE[1]),
            value=float(params["max_detour_ratio"]),
            step=0.05,
        )
        params["max_overlap_ratio"] = st.slider(
            "Batas Maks. Edge Overlap",
            min_value=float(EDGE_OVERLAP_RANGE[0]),
            max_value=float(EDGE_OVERLAP_RANGE[1]),
            value=float(params["max_overlap_ratio"]),
            step=0.05,
        )
        params["max_snap_distance_m"] = st.slider(
            "Batas Maks. Jarak Snap (m)",
            min_value=float(SNAP_DISTANCE_RANGE_M[0]),
            max_value=float(SNAP_DISTANCE_RANGE_M[1]),
            value=float(params["max_snap_distance_m"]),
            step=10.0,
        )
        params["min_separation_m"] = st.slider(
            "Jarak Min. Pelanggan-Restoran (m)",
            min_value=float(MIN_SEPARATION_RANGE_M[0]),
            max_value=float(MIN_SEPARATION_RANGE_M[1]),
            value=float(params.get("min_separation_m", DEFAULT_MIN_SEPARATION_M)),
            step=10.0,
            help="Menolak titik pelanggan yang identik atau terlalu dekat dari restoran (0 untuk menonaktifkan batas jarak, titik identik tetap ditolak).",
        )

        # Deteksi jika pasangan restoran/pelanggan atau parameter berbeda dari rute terakhir -> bersihkan rute basi
        current_signature = (
            selected_rest["restaurant_id"] if selected_rest else None,
            active_customer["customer_id"] if active_customer else None,
            int(params["max_alternatives"]),
            int(params["k_candidates"]),
            round(float(params["max_detour_ratio"]), 3),
            round(float(params["max_overlap_ratio"]), 3),
            round(float(params["max_snap_distance_m"]), 1),
        )
        if (
            st.session_state["last_route_signature"] is not None
            and st.session_state["last_route_signature"] != current_signature
        ):
            invalidate_route_results()

        st.divider()
        st.markdown("#### 4. Layer Peta")
        layers["show_area"] = st.checkbox("Tampilkan Batas Wilayah", value=layers["show_area"])
        layers["show_road_network"] = st.checkbox("Tampilkan Jaringan Jalan", value=layers["show_road_network"])
        layers["show_snapping"] = st.checkbox("Tampilkan Titik & Garis Snap", value=layers["show_snapping"])
        layers["show_alternatives"] = st.checkbox("Tampilkan Rute Alternatif", value=layers["show_alternatives"])

        st.divider()
        b_calc, b_reset = st.columns([1.4, 1])
        calc_clicked = b_calc.button(
            "Hitung Rute",
            type="primary",
            use_container_width=True,
            disabled=(selected_rest is None or active_customer is None),
        )
        reset_clicked = b_reset.button("Reset", use_container_width=True)

        if reset_clicked:
            reset_simulation_state(keep_area=True)
            st.rerun()

        if calc_clicked and selected_rest and active_customer:
            with st.spinner("Menghitung rute utama (Dijkstra) & alternatif (Yen) berbasis edge snapping..."):
                try:
                    rest_obj = Restaurant.from_dict(selected_rest)
                    cust_obj = CustomerPoint.from_dict(active_customer)
                    order = create_delivery_order(
                        graph=graph,
                        restaurant=rest_obj,
                        customer=cust_obj,
                        max_alternatives=int(params["max_alternatives"]),
                        k_candidates=int(params["k_candidates"]),
                        max_overlap_ratio=float(params["max_overlap_ratio"]),
                        max_detour_ratio=float(params["max_detour_ratio"]),
                        max_snap_distance_m=float(params["max_snap_distance_m"]),
                        source_crs=CRS_WGS84,
                    )

                    if order.status == "success" and order.primary_route:
                        order_dict = order.to_dict()
                        all_routes: List[Dict[str, Any]] = [
                            order.primary_route,
                            *order.alternative_routes,
                        ]
                        st.session_state["active_order"] = order_dict
                        st.session_state["route_results"] = all_routes
                        st.session_state["focused_route_id"] = "ALL"
                        st.session_state["last_route_signature"] = current_signature
                        st.success(
                            f"Berhasil: 1 rute utama dan {len(order.alternative_routes)} rute alternatif."
                        )
                    else:
                        invalidate_route_results()
                        st.error(order.error_message or "Rute tidak dapat ditemukan.")
                except Exception:
                    logger.exception("Kesalahan tidak terduga saat menghitung rute pengantaran.")
                    invalidate_route_results()
                    st.error(
                        "Terjadi kendala internal saat menghitung rute. "
                        "Silakan coba pilih pelanggan atau restoran lain, atau periksa log aplikasi."
                    )

    # === PANEL KANAN: PETA & HASIL ===
    with col_map:
        route_results = st.session_state["route_results"]
        if route_results:
            focus_options: Dict[str, str] = {"Tampilkan Semua Rute": "ALL"}
            for idx, r in enumerate(route_results):
                rid = str(r.get("route_id") or (f"route_primary" if idx == 0 else f"route_alt_{idx}"))
                rname = str(r.get("route_name") or ("Rute Utama" if idx == 0 else f"Alternatif #{idx}"))
                dist_km = float(r.get("total_distance_km", float(r.get("total_distance_m", 0.0)) / 1000.0))
                focus_options[f"{rname} — {dist_km:.2f} km"] = rid

            focus_labels = list(focus_options.keys())
            cur_focus = st.session_state.get("focused_route_id", "ALL")
            f_idx = next(
                (i for i, lbl in enumerate(focus_labels) if focus_options[lbl] == cur_focus),
                0,
            )
            chosen_focus = st.selectbox(
                "Sorot / Fokus Rute di Peta (tanpa menghitung ulang)",
                options=focus_labels,
                index=f_idx,
            )
            st.session_state["focused_route_id"] = focus_options[chosen_focus]

        map_output = render_delivery_map(
            polygon=polygon,
            graph=graph,
            restaurants=restaurants,
            selected_restaurant=selected_rest,
            customer=active_customer,
            order=st.session_state["active_order"],
            source_crs=CRS_WGS84,
            graph_crs=graph_crs,
            layer_config=MapLayerConfig(
                show_area=layers["show_area"],
                show_road_network=layers["show_road_network"],
                show_snapping=layers["show_snapping"],
                show_alternatives=layers["show_alternatives"],
                show_legend=True,
            ),
            enable_click_input=(cust_mode == "Klik Peta (Manual)"),
            map_key="simulation_main_map",
            height=580,
            focused_route_id=st.session_state.get("focused_route_id", "ALL"),
        )

        # Penanganan klik peta untuk input pelanggan manual
        if cust_mode == "Klik Peta (Manual)":
            click_info = extract_validated_map_click(
                map_output=map_output,
                polygon=polygon,
                source_crs=CRS_WGS84,
                last_processed_click=st.session_state["last_processed_click"],
            )
            if click_info["has_new_click"]:
                st.session_state["last_processed_click"] = click_info["coords_xy"]
                if not click_info["is_valid"]:
                    st.warning(click_info["reason"])
                else:
                    cust = validate_and_snap_customer(
                        coords=click_info["coords_xy"],
                        polygon=polygon,
                        graph=graph,
                        max_snap_distance_m=float(params["max_snap_distance_m"]),
                        customer_id="CUST-MANUAL",
                        source_crs=CRS_WGS84,
                        restaurant=selected_rest,
                        min_separation_m=float(params.get("min_separation_m", DEFAULT_MIN_SEPARATION_M)),
                    )
                    if cust.is_valid:
                        st.session_state["customer_points"] = [cust.to_dict()]
                        st.session_state["active_customer_id"] = cust.customer_id
                        invalidate_route_results()
                        st.rerun()
                    else:
                        st.warning(cust.rejection_reason or "Titik klik terlalu jauh dari jaringan jalan.")

        # Ringkasan Metrik, Visualisasi Ringkas, & Interpretasi Hasil (Prompt 10)
        if route_results:
            st.markdown("#### Perbandingan Metrik & Analisis Efisiensi Rute")
            active_order = st.session_state["active_order"] or {}
            meta = active_order.get("metadata", {}) if isinstance(active_order, dict) else {}
            origin_snap_m = float(meta.get("restaurant_snap_distance_m") or 0.0)
            dest_snap_m = float(meta.get("customer_snap_distance_m") or 0.0)

            metrics_list = compute_route_metrics(
                route_results=route_results,
                origin_snap_distance_m=origin_snap_m,
                destination_snap_distance_m=dest_snap_m,
            )
            primary_m = metrics_list[0]
            alts_m = [m for m in metrics_list if m.route_type == "alternatif"]

            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Jarak Rute Utama", f"{primary_m.network_distance_km:.3f} km")
            k2.metric("Rute Alternatif Valid", f"{len(alts_m)}")
            k3.metric("Snap Restoran (Terpisah)", f"{primary_m.origin_snap_distance_m:.1f} m")
            k4.metric("Snap Pelanggan (Terpisah)", f"{primary_m.destination_snap_distance_m:.1f} m")

            df_routes = build_metrics_dataframe(metrics_list)
            st.dataframe(df_routes, use_container_width=True, hide_index=True)

            st.caption(f"{SNAP_SEPARATION_NOTE}  \n{OVERLAP_DEFINITION_NOTE}")

            # Visualisasi ringkas perbandingan jarak dan trade-off alternatif
            ch1, ch2 = st.columns(2)
            with ch1:
                st.markdown("##### Perbandingan Jarak Jaringan (km)")
                st.bar_chart(build_distance_chart_dataframe(metrics_list))
            with ch2:
                st.markdown("##### Detour (%) vs Edge Overlap (%) Alternatif")
                if alts_m:
                    st.bar_chart(build_tradeoff_chart_dataframe(metrics_list))
                else:
                    st.info("Belum ada rute alternatif untuk dibandingkan.")

            # Kesimpulan interpretasi netral
            st.markdown("##### Interpretasi Hasil")
            st.info(generate_neutral_summary(metrics_list))

            if not alts_m:
                st.caption(
                    "Tip: Naikkan Batas Maks. Detour Ratio, Batas Maks. Edge Overlap, "
                    "atau Jumlah Kandidat Yen (K) bila ingin mengeksplorasi alternatif tambahan."
                )


# ---------------------------------------------------------------------------
# 4. Halaman Metodologi
# ---------------------------------------------------------------------------

def render_methodology_page() -> None:
    st.subheader("Metodologi & Landasan Algoritma")
    st.markdown(
        """
        Sistem ini memodelkan pengiriman makanan sebagai persoalan pencarian lintasan pada
        **graf berarah berbobot** yang diekstrak langsung dari data spasial OpenStreetMap (OSM)
        dan diproyeksikan ke sistem koordinat metrik lokal (UTM) untuk menjamin akurasi jarak.
        """
    )

    col1, col2 = st.columns(2)

    with col1:
        st.markdown("#### 1. Model Graf Berarah Berbobot")
        st.markdown(
            """
            - Jaringan jalan direpresentasikan sebagai `MultiDiGraph` berarah $G = (V, E)$.
            - Setiap node $v \\in V$ merepresentasikan persimpangan jalan, dan edge $(u, v, k) \\in E$ merepresentasikan segmen jalan sesuai arah lalu lintas (*one-way* maupun dua arah).
            - Bobot utama setiap segmen adalah panjang jalan aktual $w(u, v, k) = \\text{length}$ dalam satuan **meter** pada proyeksi UTM lokal.
            """
        )

        st.markdown("#### 2. Edge Snapping & Virtual Split Node")
        st.markdown(
            """
            - Koordinat restoran dan pelanggan (dalam WGS84) ditransformasikan ke CRS metrik graf lalu diproyeksikan secara ortogonal ke **segmen jalan (`LineString`) terdekat** menggunakan indeks spasial `STRtree`.
            - Saat routing dijalankan, sistem menyisipkan **virtual split node** pada segmen jalan terkait (termasuk membelah edge arah sebaliknya untuk jalan dua arah), sehingga rute dimulai dan berakhir tepat di pinggir jalan terdekat tanpa melompat ke persimpangan.
            - Garis putus-putus penghubung dari titik bangunan ke titik proyeksi jalan **tidak dijumlahkan** ke dalam total jarak jaringan jalan.
            """
        )

    with col2:
        st.markdown("#### 3. Rute Utama (Algoritma Dijkstra)")
        st.markdown(
            """
            - Rute utama ditentukan dengan algoritma **Dijkstra** untuk memperoleh lintasan berarah dengan total jarak minimum:
            $$d(P^*) = \\min_{P \\in \\mathcal{P}(s, t)} \\sum_{e \\in P} w(e)$$
            - Sistem menolak fallback garis lurus: jika graf terputus atau terhalang aturan satu arah, sistem melaporkan status rute tidak ditemukan.
            """
        )

        st.markdown("#### 4. Rute Alternatif (Yen's K-Shortest Loopless Paths)")
        st.markdown(
            """
            - Kandidat rute alternatif dibangkitkan secara berurutan tanpa siklus (*loopless*) melalui `DiGraph` turunan yang tetap memetakan `original_key` edge asli `MultiDiGraph`.
            - Kandidat disaring berdasarkan dua kriteria kualitas:
              1. **Detour Ratio:** $d(P_{\\text{alt}}) \\le \\alpha \\cdot d(P^*)$
              2. **Edge Overlap Ratio (berbobot panjang):**
                 $$\\text{Overlap}(P_{\\text{alt}}, P^*) = \\frac{\\sum_{e \\in P_{\\text{alt}} \\cap P^*} w(e)}{\\sum_{e \\in P_{\\text{alt}}} w(e)} \\le \\beta$$
            """
        )

    st.divider()
    st.markdown("#### 5. Batasan Sistem & Kejujuran Model (MVP)")
    st.markdown(
        """
        - **Bukan navigasi komersial real-time:** Aplikasi ini adalah simulasi pemodelan rute berbasis jaringan jalan OpenStreetMap, bukan layanan navigasi langsung di lapangan.
        - **Tidak menggunakan data lalu lintas real-time:** Sistem tidak mengklaim kondisi kemacetan, penutupan jalan sementara, cuaca, maupun estimasi waktu tempuh (ETA) aktual.
        - **Fokus optimasi jarak jaringan jalan:** Biaya rute dihitung semata-mata berdasarkan panjang ruas jalan (`length` dalam meter) pada graf berarah.
        - **Keterbatasan data OpenStreetMap:** Kelengkapan atribut OSM (seperti arah satu arah, kategori jalan, dan POI restoran) bergantung pada kontributor dan dapat berubah sewaktu-waktu.
        - **Aturan lalu lintas kompleks belum sepenuhnya dimodelkan:** Pembatasan belok (*turn restriction*) kompleks, akses jalan privat/terbatas, dan kondisi fisik jalan di lapangan belum tentu seluruhnya terwakili pada model MVP.
        - **Kepatuhan layanan & atribusi OSM:** Aplikasi menerapkan caching lokal, identifikasi `User-Agent`, tidak melakukan *bulk tile download*, serta mencantumkan atribusi `© OpenStreetMap contributors`.
        """
    )

    st.divider()
    st.caption(
        "Sumber data peta dan jaringan jalan: © OpenStreetMap contributors. "
        "Jarak rute hanya merepresentasikan jarak jaringan jalan aktual (di luar jarak akses snapping)."
    )