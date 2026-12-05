from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from src.map_visualization import (
    MapLayerConfig,
    extract_validated_map_click,
    render_delivery_map,
)
from src.simulation import (
    Restaurant,
    create_delivery_order,
    generate_random_customers,
    validate_customer_point,
)
from src.ui_state import (
    DEFAULT_AREAS,
    add_manual_restaurant,
    build_route_comparison_df,
    collect_route_options,
    load_area_into_state,
)

logger = logging.getLogger("delivery_routing_app")


def _fmt_distance(meters: Optional[float]) -> str:
    if meters is None:
        return "-"
    if meters >= 1000.0:
        return f"{meters / 1000.0:.2f} km"
    return f"{meters:.0f} m"


# ===========================================================================
# HALAMAN A: DASHBOARD
# ===========================================================================

def render_dashboard_page() -> None:
    st.subheader("Ringkasan Sistem & Status Operasional")
    st.write(
        "Aplikasi ini mensimulasikan penentuan rute pengantaran makanan pada jaringan jalan "
        "nyata OpenStreetMap menggunakan **edge snapping**, algoritma **Dijkstra** untuk rute terpendek, "
        "dan **Yen's K-Shortest Loopless Paths** untuk rute alternatif."
    )

    graph_status = st.session_state["graph_status"]
    restaurants = st.session_state["restaurants"]
    active_area = st.session_state["active_area_name"]

    # Baris KPI Utama
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Wilayah Aktif", active_area.split(",")[0] if active_area else "Belum dimuat")
    col2.metric("Jumlah Node Jaringan", f"{graph_status['node_count']:,}")
    col3.metric("Jumlah Edge Jaringan", f"{graph_status['edge_count']:,}")
    col4.metric("Restoran Tersedia", f"{len(restaurants)}")

    st.divider()

    left_col, right_col = st.columns([1.2, 1.0])

    with left_col:
        st.markdown("#### Status Jaringan dan Data")
        status_rows = [
            {"Komponen": "Status Jaringan Jalan", "Nilai": "Siap digunakan" if graph_status["loaded"] else "Belum dimuat"},
            {"Komponen": "Wilayah Lengkap", "Nilai": active_area or "-"},
            {"Komponen": "Sumber Jaringan", "Nilai": graph_status["source"]},
            {"Komponen": "Sistem Koordinat (CRS)", "Nilai": graph_status["crs"]},
            {"Komponen": "Sumber Data Restoran", "Nilai": st.session_state["restaurant_source_status"]},
            {"Komponen": "Waktu Pembaruan", "Nilai": graph_status["loaded_at"] or "-"},
        ]
        st.table(pd.DataFrame(status_rows))

        if not graph_status["loaded"]:
            st.info(
                "Jaringan jalan belum dimuat. Buka halaman **Data dan Wilayah** di sidebar "
                "untuk memuat wilayah operasional dari OpenStreetMap."
            )

    with right_col:
        st.markdown("#### Ringkasan Simulasi Terakhir")
        summary = st.session_state.get("last_simulation_summary")
        if summary is None:
            st.info(
                "Belum ada simulasi pengantaran yang dijalankan pada sesi ini. "
                "Setelah data wilayah dimuat, buka halaman **Simulasi Pengantaran**."
            )
        else:
            st.metric("Jarak Rute Utama", _fmt_distance(summary.get("primary_distance_m")))
            st.markdown(
                f"- **Restoran:** {summary.get('restaurant_name', '-')}\n"
                f"- **ID Pelanggan:** `{summary.get('customer_id', '-')}`\n"
                f"- **Rute Alternatif Ditemukan:** {summary.get('alternative_count', 0)} rute\n"
                f"- **Jarak Snap Pelanggan:** {_fmt_distance(summary.get('customer_snap_m'))}\n"
                f"- **Waktu Simulasi:** {summary.get('timestamp', '-')}"
            )


# ===========================================================================
# HALAMAN B: DATA DAN WILAYAH
# ===========================================================================

def render_data_area_page() -> None:
    st.subheader("Pengelolaan Wilayah Operasional dan Data Restoran")

    # 1. Input pencarian wilayah & tombol muat OSM
    with st.container(border=True):
        col_preset, col_input, col_btn = st.columns([1.3, 2.0, 0.9])
        preset = col_preset.selectbox(
            "Contoh Wilayah Cepat",
            options=["Kustom"] + list(DEFAULT_AREAS),
            key="area_preset_select",
        )
        default_text = (
            st.session_state["active_area_name"] or DEFAULT_AREAS[0]
            if preset == "Kustom"
            else preset
        )
        place_query = col_input.text_input(
            "Nama Wilayah (format Nominatim / OSM)",
            value=default_text,
            key="area_query_input",
            placeholder="Contoh: Gondokusuman, Yogyakarta, Indonesia",
        )
        col_btn.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        load_clicked = col_btn.button(
            "Muat Data OSM",
            type="primary",
            use_container_width=True,
            key="btn_load_osm_area",
        )

    if load_clicked:
        with st.status("Memuat data wilayah dan jaringan jalan dari OpenStreetMap...", expanded=True) as status_box:
            st.write("Mengambil batas polygon wilayah dan graf jalan berarah...")
            ok, message = load_area_into_state(place_query)
            if ok:
                status_box.update(label="Data wilayah berhasil dimuat.", state="complete", expanded=False)
                st.success(message)
            else:
                status_box.update(label="Gagal memuat data wilayah.", state="error", expanded=False)
                st.error(message)

    graph_status = st.session_state["graph_status"]
    if not graph_status["loaded"]:
        st.info("Klik **Muat Data OSM** untuk mengambil batas wilayah, jaringan jalan, dan daftar restoran.")
        return

    # KPI Ringkas Wilayah
    restaurants = st.session_state["restaurants"]
    n_osm = sum(1 for r in restaurants if r.get("source") == "OSM")
    n_manual = sum(1 for r in restaurants if r.get("source") == "Manual")

    kpi1, kpi2, kpi3, kpi4 = st.columns(4)
    kpi1.metric("Node Jaringan", f"{graph_status['node_count']:,}")
    kpi2.metric("Edge Jaringan", f"{graph_status['edge_count']:,}")
    kpi3.metric("Restoran OSM", f"{n_osm}")
    kpi4.metric("Restoran Manual", f"{n_manual}")

    # 2. Peta Polygon & Jaringan Jalan
    st.markdown("#### Peta Wilayah dan Sebaran Restoran")
    c_opt1, c_opt2 = st.columns(2)
    show_area_net = c_opt1.checkbox(
        "Tampilkan Jaringan Jalan (OSM)",
        value=False,
        key="data_page_show_roads",
        help="Menampilkan sebagian besar edge jalan. Nonaktifkan jika peta terasa padat.",
    )
    show_area_poly = c_opt2.checkbox(
        "Tampilkan Batas Polygon Wilayah",
        value=True,
        key="data_page_show_poly",
    )

    render_delivery_map(
        polygon=st.session_state["area_polygon"],
        graph=st.session_state["road_graph"],
        restaurants=restaurants,
        source_crs=graph_status["crs"],
        layer_config=MapLayerConfig(
            show_area=show_area_poly,
            show_road_network=show_area_net,
            show_snapping=False,
            show_alternatives=False,
            show_legend=True,
        ),
        enable_click_input=False,
        map_key="data_area_overview_map",
        height=520,
    )

    st.divider()

    # 3. Daftar Restoran & Input Manual
    col_table, col_form = st.columns([1.6, 1.0])

    with col_table:
        st.markdown("#### Daftar Restoran Terdaftar")
        st.caption(f"Status sumber data: **{st.session_state['restaurant_source_status']}**")
        if restaurants:
            df_rest = pd.DataFrame(
                [
                    {
                        "ID": r["restaurant_id"],
                        "Nama Restoran": r["name"],
                        "Latitude": round(float(r["y"]), 6),
                        "Longitude": round(float(r["x"]), 6),
                        "Sumber Data": r.get("source", "Manual"),
                    }
                    for r in restaurants
                ]
            )
            st.dataframe(df_rest, use_container_width=True, hide_index=True)
        else:
            st.warning(
                "Tidak ditemukan POI restoran dari OpenStreetMap di wilayah ini. "
                "Silakan tambahkan restoran secara manual pada formulir di samping."
            )

    with col_form:
        st.markdown("#### Tambah Restoran Manual")
        centroid = st.session_state["area_polygon"].centroid
        with st.form("form_add_manual_restaurant", clear_on_submit=True):
            manual_name = st.text_input(
                "Nama Restoran",
                placeholder="Contoh: Warung Makan Kampus",
                key="manual_rest_name",
            )
            manual_lat = st.number_input(
                "Latitude (EPSG:4326)",
                value=round(float(centroid.y), 6),
                format="%.6f",
                key="manual_rest_lat",
            )
            manual_lon = st.number_input(
                "Longitude (EPSG:4326)",
                value=round(float(centroid.x), 6),
                format="%.6f",
                key="manual_rest_lon",
            )
            submitted = st.form_submit_button("Simpan Restoran Manual", use_container_width=True)

        if submitted:
            ok, msg = add_manual_restaurant(manual_name, manual_lat, manual_lon)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.warning(msg)


# ===========================================================================
# HALAMAN C: SIMULASI PENGANTARAN
# ===========================================================================

def render_simulation_page() -> None:
    st.subheader("Simulasi Pengantaran dan Analisis Rute Alternatif")

    graph_status = st.session_state["graph_status"]
    if not graph_status["loaded"]:
        st.warning(
            "Wilayah operasional belum dimuat. Silakan buka halaman **Data dan Wilayah** "
            "terlebih dahulu untuk memuat jaringan jalan OpenStreetMap."
        )
        return

    restaurants: List[Dict[str, Any]] = st.session_state["restaurants"]
    if not restaurants:
        st.warning(
            "Belum ada restoran yang tersedia. Tambahkan minimal satu restoran di halaman **Data dan Wilayah**."
        )
        return

    graph = st.session_state["road_graph"]
    polygon = st.session_state["area_polygon"]
    source_crs = graph_status["crs"]

    # -----------------------------------------------------------------------
    # Panel Pengaturan Simulasi (di atas peta agar peta tetap dominan)
    # -----------------------------------------------------------------------
    with st.container(border=True):
        c1, c2, c3, c4 = st.columns([1.8, 0.9, 0.9, 1.1])

        rest_ids = [r["restaurant_id"] for r in restaurants]
        rest_lookup = {r["restaurant_id"]: r for r in restaurants}
        default_rest_idx = (
            rest_ids.index(st.session_state["selected_restaurant_id"])
            if st.session_state["selected_restaurant_id"] in rest_ids
            else 0
        )
        chosen_rest_id = c1.selectbox(
            "Pilih Restoran Asal",
            options=rest_ids,
            index=default_rest_idx,
            format_func=lambda rid: f"{rest_lookup[rid]['name']} ({rest_lookup[rid]['source']})",
            key="sim_restaurant_select",
        )
        st.session_state["selected_restaurant_id"] = chosen_rest_id
        selected_rest_dict = rest_lookup[chosen_rest_id]
        selected_rest_obj = Restaurant(
            restaurant_id=selected_rest_dict["restaurant_id"],
            name=selected_rest_dict["name"],
            x=float(selected_rest_dict["x"]),
            y=float(selected_rest_dict["y"]),
            source=selected_rest_dict.get("source", "Manual"),
        )

        n_customers = c2.number_input(
            "Jumlah Pelanggan",
            min_value=1,
            max_value=10,
            value=3,
            step=1,
            key="sim_num_customers",
        )
        seed_val = c3.number_input(
            "Random Seed",
            min_value=0,
            max_value=99999,
            value=42,
            step=1,
            key="sim_random_seed",
        )
        c4.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        btn_generate = c4.button(
            "Bangkitkan Pelanggan",
            use_container_width=True,
            key="btn_generate_customers",
        )

        with st.expander("Parameter Snapping dan Pencarian Rute Alternatif", expanded=False):
            p1, p2, p3, p4 = st.columns(4)
            max_snap_m = p1.slider("Batas Jarak Snap (m)", 30, 300, 150, key="sim_max_snap_m")
            max_alternatives = p2.slider("Maks. Rute Alternatif", 1, 4, 2, key="sim_max_alt")
            max_detour_ratio = p3.slider("Maks. Rasio Detour", 1.1, 2.0, 1.5, 0.05, key="sim_max_detour")
            max_overlap_ratio = p4.slider("Maks. Rasio Overlap", 0.2, 0.95, 0.75, 0.05, key="sim_max_overlap")

    # Aksi: Generate Pelanggan
    if btn_generate:
        with st.spinner("Membangkitkan titik pelanggan acak di dalam wilayah operasional..."):
            try:
                gen_result = generate_random_customers(
                    polygon=polygon,
                    graph=graph,
                    n_customers=int(n_customers),
                    seed=int(seed_val),
                    max_snap_distance_m=float(max_snap_m),
                    restaurant=selected_rest_obj,
                    min_separation_m=50.0,
                    coordinate_mode="geographic",
                )
                valid_customers = [c.to_dict() for c in gen_result.customers]
                if not valid_customers:
                    st.warning(
                        "Tidak ditemukan titik pelanggan yang memenuhi batas jarak snapping. "
                        "Coba perbesar batas jarak snap atau ubah nilai seed."
                    )
                else:
                    st.session_state["generated_customers"] = valid_customers
                    st.session_state["selected_customer_id"] = valid_customers[0]["customer_id"]
                    st.success(f"Berhasil membangkitkan {len(valid_customers)} titik pelanggan valid.")
            except Exception as exc:
                logger.exception("Gagal membangkitkan pelanggan acak: %s", exc)
                st.error("Terjadi kendala saat membangkitkan titik pelanggan. Silakan coba kembali.")

    # Pemilihan Pelanggan & Koordinat Terpilih + Tombol Hitung Rute
    customers_list: List[Dict[str, Any]] = st.session_state["generated_customers"]
    active_customer: Optional[Dict[str, Any]] = None

    ctrl_left, ctrl_mid, ctrl_right = st.columns([1.5, 1.8, 1.1])
    if customers_list:
        cust_ids = [c["customer_id"] for c in customers_list]
        cust_lookup = {c["customer_id"]: c for c in customers_list}
        default_cust_idx = (
            cust_ids.index(st.session_state["selected_customer_id"])
            if st.session_state["selected_customer_id"] in cust_ids
            else 0
        )
        chosen_cust_id = ctrl_left.selectbox(
            "Pilih Pelanggan Aktif",
            options=cust_ids,
            index=default_cust_idx,
            key="sim_customer_select",
        )
        st.session_state["selected_customer_id"] = chosen_cust_id
        active_customer = cust_lookup[chosen_cust_id]

        orig = active_customer.get("original_coords") or (0.0, 0.0)
        snap_m = active_customer.get("snap_distance_m")
        ctrl_mid.info(
            f"**Koordinat Pelanggan Terpilih:** Lat `{orig[1]:.6f}`, Lon `{orig[0]:.6f}` "
            f"| Jarak Snap: `{_fmt_distance(snap_m)}`"
        )
    else:
        ctrl_left.info("Belum ada pelanggan. Klik **Bangkitkan Pelanggan** atau aktifkan klik peta.")

    ctrl_right.markdown("<div style='height:4px'></div>", unsafe_allow_html=True)
    btn_compute = ctrl_right.button(
        "Hitung Rute",
        type="primary",
        use_container_width=True,
        disabled=(active_customer is None),
        key="btn_compute_routes",
    )

    # Aksi: Hitung Rute (Dijkstra + Yen K-Shortest Paths)
    if btn_compute and active_customer is not None:
        with st.spinner("Menghitung rute utama (Dijkstra) dan rute alternatif (Yen K-Shortest Paths)..."):
            try:
                order_obj = create_delivery_order(
                    graph=graph,
                    restaurant=selected_rest_obj,
                    customer=active_customer,
                    max_snap_distance_m=float(max_snap_m),
                    coordinate_mode="geographic",
                    route_kwargs={
                        "max_alternatives": int(max_alternatives),
                        "max_overlap_ratio": float(max_overlap_ratio),
                        "max_detour_ratio": float(max_detour_ratio),
                    },
                )
                order_dict = order_obj.to_dict() if hasattr(order_obj, "to_dict") else dict(order_obj)
                primary = order_dict.get("primary_route")
                alternatives = order_dict.get("alternative_routes") or []

                if not primary:
                    st.warning(
                        "Tidak ditemukan jalur yang menghubungkan restoran ke pelanggan pada graf berarah ini. "
                        "Pilih titik pelanggan lain atau restoran lain."
                    )
                else:
                    st.session_state["active_order"] = order_dict
                    st.session_state["route_results"] = {
                        "primary_route": primary,
                        "alternative_routes": alternatives,
                    }
                    st.session_state["selected_route_view"] = "ALL"
                    st.session_state["last_simulation_summary"] = {
                        "restaurant_name": selected_rest_dict["name"],
                        "customer_id": active_customer["customer_id"],
                        "primary_distance_m": primary.get("total_distance_m"),
                        "alternative_count": len(alternatives),
                        "customer_snap_m": active_customer.get("snap_distance_m"),
                        "timestamp": pd.Timestamp.now().strftime("%d %b %Y, %H:%M WIB"),
                    }
                    st.success(
                        f"Perhitungan selesai: 1 rute utama dan {len(alternatives)} rute alternatif ditemukan."
                    )
            except Exception as exc:
                logger.exception("Gagal menghitung rute pengantaran: %s", exc)
                st.error(
                    "Perhitungan rute tidak dapat diselesaikan untuk pasangan titik ini. "
                    "Silakan periksa posisi titik atau coba pelanggan lain."
                )

    # -----------------------------------------------------------------------
    # Kontrol Tampilan Rute (mengubah tampilan tanpa menghitung ulang)
    # -----------------------------------------------------------------------
    route_results = st.session_state.get("route_results")
    route_options = collect_route_options(route_results)

    view_col1, view_col2 = st.columns([1.4, 2.0])
    if route_options:
        option_ids = ["ALL"] + [r["route_id"] for r in route_options]
        option_labels = {"ALL": "Semua Rute (Utama + Alternatif)"}
        for r in route_options:
            option_labels[r["route_id"]] = f"{r['display_name']} — {_fmt_distance(r.get('total_distance_m'))}"

        current_view = st.session_state.get("selected_route_view", "ALL")
        if current_view not in option_ids:
            current_view = "ALL"

        selected_view = view_col1.selectbox(
            "Rute yang Sedang Dilihat (tanpa hitung ulang)",
            options=option_ids,
            index=option_ids.index(current_view),
            format_func=lambda oid: option_labels[oid],
            key="sim_route_view_select",
        )
        st.session_state["selected_route_view"] = selected_view
    else:
        selected_view = "ALL"
        view_col1.caption("Hitung rute untuk mengaktifkan pemilih tampilan rute.")

    with view_col2:
        t1, t2, t3, t4 = st.columns(4)
        st.session_state["map_show_roads"] = t1.checkbox(
            "Jaringan Jalan",
            value=st.session_state["map_show_roads"],
            key="sim_toggle_roads",
        )
        st.session_state["map_show_snapping"] = t2.checkbox(
            "Titik & Garis Snap",
            value=st.session_state["map_show_snapping"],
            key="sim_toggle_snap",
        )
        st.session_state["map_show_alternatives"] = t3.checkbox(
            "Rute Alternatif",
            value=st.session_state["map_show_alternatives"],
            key="sim_toggle_alts",
        )
        enable_click_pick = t4.checkbox(
            "Klik Peta = Pelanggan",
            value=False,
            key="sim_toggle_click_pick",
        )

    # -----------------------------------------------------------------------
    # KPI Kartu Metrik di Atas Peta (berdasarkan rute yang sedang dilihat)
    # -----------------------------------------------------------------------
    if route_options:
        primary_item = route_options[0]
        focused_item = next(
            (r for r in route_options if r["route_id"] == selected_view),
            primary_item,
        )
        p_dist = float(primary_item.get("total_distance_m") or 0.0)
        f_dist = float(focused_item.get("total_distance_m") or 0.0)
        detour_m = max(0.0, f_dist - p_dist)
        detour_pct = (detour_m / p_dist * 100.0) if p_dist > 0 else 0.0

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Jarak Rute Utama", _fmt_distance(p_dist))
        m2.metric("Rute Ditampilkan", focused_item["category"], _fmt_distance(f_dist))
        m3.metric("Selisih Detour", f"+{detour_m:.0f} m", f"+{detour_pct:.1f}%")
        m4.metric("Jumlah Rute Alternatif", f"{len(route_options) - 1} rute")

    # -----------------------------------------------------------------------
    # Area Utama: Peta Interaktif Besar
    # -----------------------------------------------------------------------
    map_output = render_delivery_map(
        polygon=polygon,
        graph=graph,
        restaurants=restaurants,
        selected_restaurant=selected_rest_dict,
        customer=active_customer,
        order=st.session_state.get("active_order"),
        source_crs=source_crs,
        layer_config=MapLayerConfig(
            show_area=st.session_state["map_show_area"],
            show_road_network=st.session_state["map_show_roads"],
            show_snapping=st.session_state["map_show_snapping"],
            show_alternatives=st.session_state["map_show_alternatives"],
            show_legend=True,
        ),
        enable_click_input=enable_click_pick,
        map_key="simulation_delivery_map",
        height=600,
        focused_route_id=selected_view,
    )

    # Validasi klik peta terkontrol untuk memilih pelanggan manual
    if enable_click_pick:
        click_info = extract_validated_map_click(
            map_output=map_output,
            polygon=polygon,
            source_crs=source_crs,
            last_processed_click=st.session_state["last_processed_click"],
        )
        if click_info["has_new_click"]:
            st.session_state["last_processed_click"] = click_info["coords_xy"]
            if click_info["is_valid"]:
                st.session_state["pending_click_xy"] = click_info["coords_xy"]
            else:
                st.session_state["pending_click_xy"] = None
                st.warning(click_info["reason"])

        if st.session_state["pending_click_xy"] is not None:
            lon, lat = st.session_state["pending_click_xy"]
            ci, cb = st.columns([3.2, 1.0])
            ci.info(f"Titik klik valid di dalam wilayah: Lat `{lat:.6f}`, Lon `{lon:.6f}`.")
            if cb.button("Jadikan Pelanggan Aktif", use_container_width=True, key="btn_apply_clicked_cust"):
                try:
                    cust_obj = validate_customer_point(
                        point_coords=(lon, lat),
                        polygon=polygon,
                        graph=graph,
                        customer_id="cust_klik_peta",
                        max_snap_distance_m=float(max_snap_m),
                        restaurant=selected_rest_obj,
                        min_separation_m=50.0,
                        coordinate_mode="geographic",
                    )
                    if not cust_obj.is_valid:
                        st.warning(f"Titik ditolak: {cust_obj.reason}")
                    else:
                        cust_dict = cust_obj.to_dict()
                        updated = [c for c in customers_list if c["customer_id"] != "cust_klik_peta"]
                        updated.insert(0, cust_dict)
                        st.session_state["generated_customers"] = updated
                        st.session_state["selected_customer_id"] = cust_dict["customer_id"]
                        st.session_state["pending_click_xy"] = None
                        st.rerun()
                except Exception as exc:
                    logger.exception("Gagal memvalidasi titik klik peta: %s", exc)
                    st.error("Gagal memvalidasi koordinat yang dipilih pada peta.")

    # -----------------------------------------------------------------------
    # Tabel Perbandingan Rute di Bawah Peta
    # -----------------------------------------------------------------------
    st.divider()
    st.markdown("#### Tabel Perbandingan Rute Utama dan Alternatif")
    df_compare = build_route_comparison_df(route_results)
    if df_compare.empty:
        st.info("Belum ada hasil rute untuk dibandingkan. Jalankan tombol **Hitung Rute** terlebih dahulu.")
    else:
        st.dataframe(df_compare, use_container_width=True, hide_index=True)
        st.caption(
            "Catatan: Jarak pada tabel hanya menghitung panjang lintasan pada jaringan jalan "
            "(tidak mencampurkan panjang garis snapping titik asal/tujuan)."
        )


# ===========================================================================
# HALAMAN D: METODOLOGI
# ===========================================================================

def render_methodology_page() -> None:
    st.subheader("Metodologi Pemodelan Jaringan Jalan dan Perutean")

    st.markdown("#### 1. OpenStreetMap dan OSMnx")
    st.write(
        "Data spasial diperoleh dari **OpenStreetMap (OSM)** melalui pustaka **OSMnx**. "
        "OSMnx mengunduh batas poligon administratif serta topologi jalan kendaraan (`network_type='drive'`) "
        "dan menyederhanakannya menjadi graf NetworkX yang menyimpan geometri kurva jalan asli pada setiap edge."
    )

    st.markdown("#### 2. Graf Berarah dan Berbobot")
    st.write(
        "Jaringan jalan dimodelkan sebagai graf berarah berbobot $G = (V, E, w)$, di mana himpunan simpul "
        "$V$ merepresentasikan persimpangan atau ujung jalan, himpunan sisi berarah $E$ merepresentasikan "
        "segmen jalan (mempertimbangkan jalan satu arah), dan bobot $w(u, v) > 0$ menyatakan panjang fisik "
        "segmen jalan dalam meter."
    )

    st.markdown("#### 3. Konsep Edge Snapping")
    st.write(
        "Koordinat restoran maupun pelanggan umumnya berada di dalam bangunan atau persil, bukan tepat di "
        "garis tengah jalan. **Edge snapping** memproyeksikan titik asli ke segmen jalan terdekat dalam "
        "batas toleransi jarak maksimum. Garis hubung titik asli ke titik snapped ditampilkan terpisah "
        "pada peta dan **tidak dicampurkan** ke dalam perhitungan panjang rute jaringan jalan."
    )

    st.markdown("#### 4. Algoritma Dijkstra untuk Rute Terpendek")
    st.write(
        "Rute utama ditentukan menggunakan **Algoritma Dijkstra** karena seluruh bobot panjang jalan "
        "bernilai non-negatif ($w(e) \\ge 0$). Algoritma ini mengeksplorasi simpul berdasarkan jarak "
        "kumulatif terkecil hingga mencapai simpul tujuan, sehingga menjamin ditemukannya lintasan "
        "terpendek global $P^*$ pada graf berarah."
    )

    st.markdown("#### 5. Yen's K-Shortest Loopless Paths untuk Rute Alternatif")
    st.write(
        "Untuk menghasilkan rute alternatif yang realistis tanpa perulangan simpul (*loopless*), sistem "
        "menerapkan **Algoritma Yen**. Dari lintasan terpendek $P_1$, algoritma membentuk kandidat lintasan "
        "cabang (*spur path*) pada setiap simpul sepanjang lintasan sebelumnya dengan menonaktifkan sementara "
        "sisi yang telah digunakan. Kandidat selanjutnya disaring berdasarkan batas **rasio detour** dan "
        "**rasio tumpang tindih (overlap)** terhadap rute yang sudah terpilih."
    )

    st.markdown("#### 6. Rumus Perhitungan Jarak, Detour, dan Overlap")
    st.latex(r"D(P) = \sum_{e \in P} w(e)")
    st.latex(r"\Delta D(P_k) = D(P_k) - D(P_1)")
    st.latex(r"\text{Detour}(\%) = \frac{D(P_k) - D(P_1)}{D(P_1)} \times 100\%")
    st.latex(r"\text{Overlap}(P_k, P_1) = \frac{\sum_{e \in P_k \cap P_1} w(e)}{D(P_k)}")
    st.caption(
        "Keterangan: $P_1$ adalah rute utama (terpendek), $P_k$ adalah rute alternatif ke-$k$, "
        "dan $w(e)$ adalah panjang segmen jalan $e$ dalam meter."
    )

    st.markdown("#### 7. Batasan Sistem")
    st.markdown(
        "- **Bobot Statis Berbasis Jarak:** Perhitungan hanya menggunakan panjang fisik jalan, belum "
        "mempertimbangkan kemacetan lalu lintas real-time, durasi lampu lalu lintas, atau batas kecepatan dinamis.\n"
        "- **Ketergantungan Kualitas Data OSM:** Kelengkapan jalan satu arah, gang kecil, serta lokasi POI "
        "restoran bergantung pada kontribusi terbaru di OpenStreetMap.\n"
        "- **Ruang Lingkup MVP Akademis:** Sistem ini berfokus pada analisis rute berbasis graf dan tidak "
        "mencakup manajemen akun, basis data transaksional, pembayaran, maupun pelacakan kurir real-time."
    )