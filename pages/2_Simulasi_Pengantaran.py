import streamlit as st
from shapely.geometry import Polygon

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

st.set_page_config(page_title="Simulasi Rute Pengiriman", layout="wide")


# ---------------------------------------------------------------------------
# 1. Cache Graf & Wilayah (tidak diunduh ulang saat rerun Streamlit)
# ---------------------------------------------------------------------------

@st.cache_resource(show_spinner="Memuat jaringan jalan OpenStreetMap...")
def load_operational_graph(place_name: str):
    import osmnx as ox

    gdf_area = ox.geocode_to_gdf(place_name)
    polygon = gdf_area.geometry.iloc[0]
    graph = ox.graph_from_polygon(polygon, network_type="drive", simplify=True)
    return graph, polygon


@st.cache_data(show_spinner=False)
def load_sample_restaurants() -> list[dict]:
    return [
        {"restaurant_id": "rest_01", "name": "Gudeg Yu Djum", "x": 110.3671, "y": -7.7829, "source": "manual"},
        {"restaurant_id": "rest_02", "name": "Bakmi Jawa Mbah Mo", "x": 110.3745, "y": -7.7912, "source": "manual"},
    ]


# ---------------------------------------------------------------------------
# 2. Inisialisasi Session State (hanya data ringan, tanpa objek geometri berat)
# ---------------------------------------------------------------------------

st.session_state.setdefault("active_order", None)
st.session_state.setdefault("active_customer", None)
st.session_state.setdefault("last_processed_click", None)
st.session_state.setdefault("pending_click_xy", None)

graph, area_polygon = load_operational_graph("Gondokusuman, Yogyakarta, Indonesia")
restaurants = [Restaurant(**r) for r in load_sample_restaurants()]

# ---------------------------------------------------------------------------
# 3. Sidebar: Kontrol Simulasi & Toggle Layer Peta
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("Kontrol Simulasi")

    selected_rest = st.selectbox(
        "Pilih Restoran",
        options=restaurants,
        format_func=lambda r: r.name,
    )
    seed = st.number_input("Random Seed", min_value=0, value=42, step=1)
    max_snap_m = st.slider("Batas Jarak Snap (m)", 30, 300, 150)

    if st.button("Bangkitkan Pelanggan Acak & Hitung Rute", type="primary", use_container_width=True):
        gen = generate_random_customers(
            polygon=area_polygon,
            graph=graph,
            n_customers=1,
            seed=int(seed),
            max_snap_distance_m=float(max_snap_m),
            restaurant=selected_rest,
            min_separation_m=50.0,
            coordinate_mode="geographic",
        )
        if not gen.customers:
            st.warning("Tidak ditemukan pelanggan valid dalam batas percobaan.")
        else:
            cust = gen.customers[0]
            order = create_delivery_order(
                graph=graph,
                restaurant=selected_rest,
                customer=cust,
                max_snap_distance_m=float(max_snap_m),
                coordinate_mode="geographic",
                route_kwargs={"max_alternatives": 2, "max_overlap_ratio": 0.7, "max_detour_ratio": 1.5},
            )
            st.session_state["active_customer"] = cust.to_dict()
            st.session_state["active_order"] = order.to_dict()

    st.divider()
    st.subheader("Layer Peta")
    show_area = st.checkbox("Tampilkan Batas Wilayah", value=True)
    show_roads = st.checkbox("Tampilkan Jaringan Jalan", value=False)
    show_snapping = st.checkbox("Tampilkan Titik & Garis Snap", value=True)
    show_alternatives = st.checkbox("Tampilkan Rute Alternatif", value=True)
    enable_click_pick = st.checkbox("Pilih Lokasi Pelanggan via Klik Peta", value=False)

# ---------------------------------------------------------------------------
# 4. Area Utama: Peta Interaktif + Konfirmasi Klik Terkontrol
# ---------------------------------------------------------------------------

st.title("Simulasi Pengiriman & Rute Alternatif")

layer_cfg = MapLayerConfig(
    show_area=show_area,
    show_road_network=show_roads,
    show_snapping=show_snapping,
    show_alternatives=show_alternatives,
    show_legend=True,
)

map_output = render_delivery_map(
    polygon=area_polygon,
    graph=graph,
    restaurants=restaurants,
    selected_restaurant=selected_rest,
    customer=st.session_state["active_customer"],
    order=st.session_state["active_order"],
    source_crs="EPSG:4326",
    layer_config=layer_cfg,
    enable_click_input=enable_click_pick,
    map_key="main_delivery_map",
    height=640,
)

# Validasi klik peta secara terkontrol (tidak langsung menimpa order tanpa validasi)
if enable_click_pick:
    click_info = extract_validated_map_click(
        map_output=map_output,
        polygon=area_polygon,
        source_crs="EPSG:4326",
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
        col_info, col_btn = st.columns([3, 1])
        col_info.info(f"Koordinat terpilih (valid di dalam wilayah): lat={lat:.5f}, lon={lon:.5f}")
        if col_btn.button("Gunakan Titik Ini", use_container_width=True):
            cust = validate_customer_point(
                point_coords=(lon, lat),
                polygon=area_polygon,
                graph=graph,
                customer_id="cust_manual_click",
                max_snap_distance_m=float(max_snap_m),
                restaurant=selected_rest,
                min_separation_m=50.0,
                coordinate_mode="geographic",
            )
            if not cust.is_valid:
                st.error(f"Titik ditolak: {cust.reason}")
            else:
                order = create_delivery_order(
                    graph=graph,
                    restaurant=selected_rest,
                    customer=cust,
                    max_snap_distance_m=float(max_snap_m),
                    coordinate_mode="geographic",
                    route_kwargs={"max_alternatives": 2, "max_overlap_ratio": 0.7, "max_detour_ratio": 1.5},
                )
                st.session_state["active_customer"] = cust.to_dict()
                st.session_state["active_order"] = order.to_dict()
                st.session_state["pending_click_xy"] = None
                st.rerun()