"""Halaman pengelolaan wilayah operasional, ekstraksi graf OSM, dan data restoran."""

from __future__ import annotations

import folium
import geopandas as gpd
import networkx as nx
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from src.config import (
    APP_SHORT_TITLE,
    DEFAULT_MAX_AREA_KM2,
    DEFAULT_NETWORK_TYPE,
    MAP_DEFAULT_ZOOM,
    OSM_ATTRIBUTION,
    ROUTE_COLORS,
    SimulationConfig,
    ensure_directories,
)
from src.osm_service import (
    AreaMetadata,
    AreaTooLargeError,
    BoundaryArea,
    EmptyRoadNetworkError,
    GeocodingError,
    InvalidBoundaryError,
    OSMServiceError,
    OverpassTimeoutError,
    create_bbox_boundary,
    create_manual_restaurant,
    empty_restaurants_gdf,
    fetch_restaurant_pois,
    fetch_road_graph,
    geocode_area,
    merge_restaurant_sources,
)

st.set_page_config(
    page_title=f"Data & Wilayah | {APP_SHORT_TITLE}",
    page_icon="📍",
    layout="wide",
)


# === Wrapper Cache Streamlit (Menghindari Request Berulang Saat Widget Berubah) ===
@st.cache_data(show_spinner=False)
def cached_geocode_area(place_query: str, max_area_km2: float) -> BoundaryArea:
    return geocode_area(place_query=place_query, max_area_km2=max_area_km2)


@st.cache_data(show_spinner=False)
def cached_bbox_boundary(
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
    label: str,
    max_area_km2: float,
) -> BoundaryArea:
    return create_bbox_boundary(
        min_lat=min_lat,
        max_lat=max_lat,
        min_lon=min_lon,
        max_lon=max_lon,
        label=label,
        max_area_km2=max_area_km2,
    )


@st.cache_resource(show_spinner=False)
def cached_fetch_road_graph(boundary_wkt: str, network_type: str) -> nx.MultiDiGraph:
    from shapely import wkt

    polygon = wkt.loads(boundary_wkt)
    return fetch_road_graph(polygon, network_type=network_type)


@st.cache_data(show_spinner=False)
def cached_fetch_restaurant_pois(boundary_wkt: str, include_cafes: bool) -> gpd.GeoDataFrame:
    from shapely import wkt

    polygon = wkt.loads(boundary_wkt)
    return fetch_restaurant_pois(polygon, include_cafes=include_cafes)


def _init_page_state() -> None:
    """Memastikan seluruh state yang dibutuhkan halaman tersedia."""
    ensure_directories()
    defaults = {
        "sim_config": SimulationConfig(),
        "boundary_area": None,
        "raw_road_graph": None,
        "osm_restaurants_gdf": empty_restaurants_gdf(),
        "manual_restaurants": [],
        "restaurants_df": empty_restaurants_gdf(),
        "area_metadata": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _build_area_map(
    boundary: BoundaryArea,
    restaurants_gdf: gpd.GeoDataFrame,
) -> folium.Map:
    """Membangun peta Folium untuk batas wilayah dan sebaran restoran (EPSG:4326)."""
    min_lon, min_lat, max_lon, max_lat = boundary.bounds_wgs84
    center_lat = (min_lat + max_lat) / 2.0
    center_lon = (min_lon + max_lon) / 2.0

    m = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=MAP_DEFAULT_ZOOM,
        tiles=None,
        control_scale=True,
    )
    folium.TileLayer(
        tiles="OpenStreetMap",
        name="OpenStreetMap",
        attr=OSM_ATTRIBUTION,
    ).add_to(m)

    # Layer batas wilayah
    folium.GeoJson(
        data=boundary.geometry_wgs84.__geo_interface__,
        name="Batas Wilayah Operasional",
        style_function=lambda _feat: {
            "color": ROUTE_COLORS["boundary"],
            "weight": 2.5,
            "fillColor": "#3B82F6",
            "fillOpacity": 0.08,
        },
        tooltip=folium.Tooltip(f"Wilayah: {boundary.display_name} ({boundary.area_km2:.2f} km²)"),
    ).add_to(m)

    # Layer POI restoran (dibedakan antara OSM dan manual)
    if restaurants_gdf is not None and not restaurants_gdf.empty:
        osm_group = folium.FeatureGroup(name="Restoran OpenStreetMap", show=True)
        manual_group = folium.FeatureGroup(name="Restoran Input Manual", show=True)

        for _, row in restaurants_gdf.iterrows():
            is_manual = row["source"] == "manual"
            popup_html = (
                f"<b>{row['name']}</b><br>"
                f"Kategori: {row['amenity']}<br>"
                f"Sumber: <code>{row['source']}</code><br>"
                f"Koordinat: {row['lat']:.5f}, {row['lon']:.5f}"
            )
            if row.get("cuisine"):
                popup_html += f"<br>Masakan: {row['cuisine']}"

            marker = folium.CircleMarker(
                location=[float(row["lat"]), float(row["lon"])],
                radius=6 if not is_manual else 8,
                color="#DC2626" if not is_manual else "#7C3AED",
                fill=True,
                fill_color="#EF4444" if not is_manual else "#8B5CF6",
                fill_opacity=0.85,
                popup=folium.Popup(popup_html, max_width=260),
                tooltip=f"{row['name']} ({row['source']})",
            )
            if is_manual:
                marker.add_to(manual_group)
            else:
                marker.add_to(osm_group)

        osm_group.add_to(m)
        manual_group.add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)
    m.fit_bounds([[min_lat, min_lon], [max_lat, max_lon]])
    return m


def _refresh_combined_restaurants_and_metadata() -> None:
    """Memperbarui gabungan data restoran dan jumlah POI manual pada metadata."""
    boundary: BoundaryArea | None = st.session_state["boundary_area"]
    if boundary is None:
        return

    combined = merge_restaurant_sources(
        osm_gdf=st.session_state["osm_restaurants_gdf"],
        manual_records=st.session_state["manual_restaurants"],
        boundary_polygon_wgs84=boundary.geometry_wgs84,
    )
    st.session_state["restaurants_df"] = combined

    meta: AreaMetadata | None = st.session_state["area_metadata"]
    if meta is not None:
        meta.manual_poi_count = int((combined["source"] == "manual").sum()) if not combined.empty else 0


def _load_area_pipeline(
    boundary: BoundaryArea,
    network_type: str,
    include_cafes: bool,
) -> None:
    """Menjalankan alur pengunduhan graf jalan dan POI restoran untuk wilayah terpilih."""
    boundary_wkt = boundary.geometry_wgs84.wkt

    with st.spinner("Mengunduh jaringan jalan dari OpenStreetMap (menggunakan cache jika tersedia)..."):
        road_graph = cached_fetch_road_graph(boundary_wkt, network_type=network_type)

    with st.spinner("Mengambil titik POI restoran dari OpenStreetMap..."):
        osm_pois = cached_fetch_restaurant_pois(boundary_wkt, include_cafes=include_cafes)

    notes: list[str] = []
    if boundary.warning_message:
        notes.append(boundary.warning_message)
    if osm_pois.empty:
        notes.append(
            "Tidak ditemukan POI restoran/fast_food pada data OpenStreetMap di wilayah ini. "
            "Sistem tidak membuat data fiktif; tambahkan titik restoran melalui form Input Manual di bawah."
        )

    st.session_state["boundary_area"] = boundary
    st.session_state["raw_road_graph"] = road_graph
    st.session_state["osm_restaurants_gdf"] = osm_pois
    # Reset manual restaurants saat wilayah operasional berganti
    st.session_state["manual_restaurants"] = []
    st.session_state["restaurants_df"] = osm_pois.copy()

    st.session_state["area_metadata"] = AreaMetadata(
        area_name=boundary.display_name,
        source_type=boundary.source_type,
        bounds_wgs84=boundary.bounds_wgs84,
        area_km2=boundary.area_km2,
        crs_wgs84=boundary.crs_wgs84,
        crs_metric=boundary.crs_metric,
        fetched_at=boundary.fetched_at,
        network_type=network_type,
        node_count=road_graph.number_of_nodes(),
        edge_count=road_graph.number_of_edges(),
        osm_poi_count=len(osm_pois),
        manual_poi_count=0,
        download_status="Berhasil",
        notes=notes,
    )


def main() -> None:
    _init_page_state()

    st.title("Pengelolaan Wilayah Operasional & Data Restoran")
    st.markdown(
        "Tentukan wilayah operasional menggunakan pencarian nama wilayah OpenStreetMap (Nominatim) "
        "atau koordinat **Bounding Box** manual. Data jaringan jalan dan POI restoran akan diunduh "
        "dengan caching agar tidak membebani server OSM."
    )

    # === Sidebar Parameter Akuisisi ===
    with st.sidebar:
        st.header("Pengaturan Akuisisi OSM")
        network_type = st.selectbox(
            "Tipe Jaringan Jalan",
            options=["drive", "drive_service", "bike", "walk"],
            index=0,
            help="Default 'drive' untuk simulasi kurir kendaraan bermotor.",
        )
        include_cafes = st.checkbox(
            "Sertakan kategori amenity=cafe",
            value=False,
            help="Secara default hanya mengambil amenity=restaurant dan amenity=fast_food.",
        )
        max_area_km2 = st.slider(
            "Batas Maksimum Luas Wilayah (km²)",
            min_value=5.0,
            max_value=80.0,
            value=float(DEFAULT_MAX_AREA_KM2),
            step=5.0,
            help="Membatasi luas wilayah agar Overpass API tidak mengalami timeout.",
        )

    # === Bagian 1: Input Wilayah Operasional ===
    tab_place, tab_bbox = st.tabs(["Cari Nama Wilayah (Geocoding)", "Input Bounding Box Manual"])

    with tab_place:
        with st.form("form_geocode_area"):
            place_query = st.text_input(
                "Nama Wilayah / Kecamatan / Kelurahan",
                placeholder="Contoh: Gondokusuman, Yogyakarta, Indonesia",
                help="Masukkan nama wilayah administratif yang spesifik agar hasil berupa poligon.",
            )
            submit_place = st.form_submit_button("Muat Wilayah & Data OSM", type="primary")

        if submit_place:
            try:
                with st.spinner(f"Mencari batas wilayah '{place_query}' via Nominatim..."):
                    boundary = cached_geocode_area(place_query, max_area_km2=max_area_km2)
                _load_area_pipeline(boundary, network_type=network_type, include_cafes=include_cafes)
                st.success(f"Wilayah '{boundary.display_name}' berhasil dimuat.")
            except (
                GeocodingError,
                InvalidBoundaryError,
                AreaTooLargeError,
                OverpassTimeoutError,
                EmptyRoadNetworkError,
                OSMServiceError,
            ) as exc:
                st.error(str(exc))

    with tab_bbox:
        with st.form("form_bbox_area"):
            bbox_label = st.text_input("Label Wilayah", value="Area Operasional Kustom")
            c1, c2 = st.columns(2)
            with c1:
                min_lat = st.number_input("Latitude Minimum (Selatan)", value=-7.7950, format="%.6f")
                min_lon = st.number_input("Longitude Minimum (Barat)", value=110.3600, format="%.6f")
            with c2:
                max_lat = st.number_input("Latitude Maksimum (Utara)", value=-7.7750, format="%.6f")
                max_lon = st.number_input("Longitude Maksimum (Timur)", value=110.3850, format="%.6f")
            submit_bbox = st.form_submit_button("Muat Wilayah Bounding Box", type="primary")

        if submit_bbox:
            try:
                boundary = cached_bbox_boundary(
                    min_lat=min_lat,
                    max_lat=max_lat,
                    min_lon=min_lon,
                    max_lon=max_lon,
                    label=bbox_label,
                    max_area_km2=max_area_km2,
                )
                _load_area_pipeline(boundary, network_type=network_type, include_cafes=include_cafes)
                st.success(f"Wilayah Bounding Box ({boundary.area_km2:.2f} km²) berhasil dimuat.")
            except (
                InvalidBoundaryError,
                AreaTooLargeError,
                OverpassTimeoutError,
                EmptyRoadNetworkError,
                OSMServiceError,
            ) as exc:
                st.error(str(exc))

    # === Bagian 2: Tampilan Metadata, Peta, dan Daftar Restoran ===
    boundary: BoundaryArea | None = st.session_state["boundary_area"]
    meta: AreaMetadata | None = st.session_state["area_metadata"]
    restaurants_gdf: gpd.GeoDataFrame = st.session_state["restaurants_df"]

    if boundary is None or meta is None:
        st.info("Belum ada wilayah operasional yang dimuat. Silakan cari nama wilayah atau masukkan Bounding Box di atas.")
        return

    st.divider()
    st.subheader("Metadata Wilayah & Jaringan Jalan")

    for note in meta.notes:
        st.warning(note)

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Luas Wilayah", f"{meta.area_km2:.2f} km²")
    k2.metric("Simpul (Nodes)", f"{meta.node_count:,}")
    k3.metric("Ruas Berarah (Edges)", f"{meta.edge_count:,}")
    k4.metric("Restoran OSM", f"{meta.osm_poi_count:,}")
    k5.metric("Restoran Manual", f"{meta.manual_poi_count:,}")

    min_lon, min_lat, max_lon, max_lat = meta.bounds_wgs84
    with st.expander("Detail Metadata Wilayah & Status Unduhan", expanded=False):
        meta_table = pd.DataFrame(
            [
                {"Atribut": "Nama Wilayah", "Nilai": meta.area_name},
                {"Atribut": "Mode Input", "Nilai": meta.source_type},
                {
                    "Atribut": "Bounding Box (min_lat, min_lon, max_lat, max_lon)",
                    "Nilai": f"{min_lat:.5f}, {min_lon:.5f}, {max_lat:.5f}, {max_lon:.5f}",
                },
                {"Atribut": "CRS Peta / Geografis", "Nilai": meta.crs_wgs84},
                {"Atribut": "CRS Proyeksi Metrik Lokal", "Nilai": meta.crs_metric},
                {"Atribut": "Tipe Jaringan OSMnx", "Nilai": meta.network_type},
                {"Atribut": "Waktu Pengambilan Data", "Nilai": meta.fetched_at},
                {"Atribut": "Status Unduhan", "Nilai": meta.download_status},
            ]
        )
        st.table(meta_table)

    # Peta batas wilayah & sebaran restoran
    st.subheader("Peta Batas Wilayah & Sebaran Restoran")
    area_map = _build_area_map(boundary, restaurants_gdf)
    st_folium(area_map, width=None, height=480, returned_objects=[])
    st.caption("Sumber data peta & POI: OpenStreetMap contributors. Titik merah = POI OSM, titik ungu = input manual.")

    st.divider()

    # === Bagian 3: Input Restoran Manual ===
    st.subheader("Tambah Restoran Manual (Fallback / Kustom)")
    st.caption(
        "Restoran yang ditambahkan di sini diberi label `source=\"manual\"` dan harus berada di dalam "
        "poligon wilayah operasional aktif."
    )

    center_lat = (min_lat + max_lat) / 2.0
    center_lon = (min_lon + max_lon) / 2.0

    with st.form("form_manual_restaurant", clear_on_submit=True):
        m1, m2, m3 = st.columns([2, 1, 1])
        with m1:
            man_name = st.text_input("Nama Restoran", placeholder="Contoh: Warung Makan Nusantara")
        with m2:
            man_lat = st.number_input("Latitude", value=round(center_lat, 6), format="%.6f")
        with m3:
            man_lon = st.number_input("Longitude", value=round(center_lon, 6), format="%.6f")

        m4, m5 = st.columns(2)
        with m4:
            man_amenity = st.selectbox("Kategori", options=["restaurant", "fast_food", "cafe", "manual"])
        with m5:
            man_cuisine = st.text_input("Jenis Masakan (Opsional)", placeholder="Contoh: indonesian, chicken")

        add_manual = st.form_submit_button("Tambahkan Restoran Manual")

    if add_manual:
        try:
            record = create_manual_restaurant(
                name=man_name,
                lat=man_lat,
                lon=man_lon,
                boundary_polygon_wgs84=boundary.geometry_wgs84,
                amenity=man_amenity,
                cuisine=man_cuisine,
                existing_count=len(st.session_state["manual_restaurants"]),
            )
            st.session_state["manual_restaurants"].append(record)
            _refresh_combined_restaurants_and_metadata()
            st.success(f"Restoran manual '{record['name']}' berhasil ditambahkan.")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))

    if st.session_state["manual_restaurants"]:
        if st.button("Hapus Semua Restoran Manual"):
            st.session_state["manual_restaurants"] = []
            _refresh_combined_restaurants_and_metadata()
            st.rerun()

    # === Bagian 4: Tabel Data Restoran ===
    st.subheader("Daftar Restoran dalam Wilayah Operasional")
    if restaurants_gdf.empty:
        st.warning(
            "Belum ada data restoran yang tersedia pada wilayah ini. "
            "Tambahkan minimal satu restoran melalui form Input Manual di atas untuk menjalankan simulasi."
        )
    else:
        filter_col1, filter_col2 = st.columns(2)
        with filter_col1:
            selected_sources = st.multiselect(
                "Filter Sumber Data",
                options=sorted(restaurants_gdf["source"].unique().tolist()),
                default=sorted(restaurants_gdf["source"].unique().tolist()),
            )
        with filter_col2:
            selected_amenities = st.multiselect(
                "Filter Kategori",
                options=sorted(restaurants_gdf["amenity"].unique().tolist()),
                default=sorted(restaurants_gdf["amenity"].unique().tolist()),
            )

        filtered = restaurants_gdf[
            restaurants_gdf["source"].isin(selected_sources)
            & restaurants_gdf["amenity"].isin(selected_amenities)
        ]

        display_cols = [
            "restaurant_id",
            "name",
            "amenity",
            "source",
            "lat",
            "lon",
            "cuisine",
            "addr_street",
        ]
        st.dataframe(
            filtered[display_cols],
            use_container_width=True,
            hide_index=True,
        )


if __name__ == "__main__":
    main()