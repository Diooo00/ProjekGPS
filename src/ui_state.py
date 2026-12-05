"""Manajemen session_state Streamlit, integrasi osm_service, dan utilitas tabel hasil."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

from src.config import (
    CRS_WGS84,
    DEFAULT_CUSTOMER_COUNT,
    DEFAULT_K_CANDIDATES,
    DEFAULT_MAX_ALTERNATIVES,
    DEFAULT_MAX_AREA_KM2,
    DEFAULT_MAX_DETOUR_RATIO,
    DEFAULT_MAX_EDGE_OVERLAP_RATIO,
    DEFAULT_MAX_SNAP_DISTANCE_M,
    DEFAULT_MIN_SEPARATION_M,
    DEFAULT_NETWORK_TYPE,
    DEFAULT_RANDOM_SEED,
)
from src.osm_service import (
    AreaData,
    load_operational_area,
    load_operational_area_from_bbox,
    parse_manual_restaurants_csv,
)
from src.simulation import Restaurant, is_point_inside_polygon, snap_restaurant_to_graph

DEFAULT_SIMULATION_PARAMS: Dict[str, Any] = {
    "k_candidates": DEFAULT_K_CANDIDATES,
    "max_alternatives": DEFAULT_MAX_ALTERNATIVES,
    "max_detour_ratio": DEFAULT_MAX_DETOUR_RATIO,
    "max_overlap_ratio": DEFAULT_MAX_EDGE_OVERLAP_RATIO,
    "max_snap_distance_m": DEFAULT_MAX_SNAP_DISTANCE_M,
    "min_separation_m": DEFAULT_MIN_SEPARATION_M,
    "customer_count": DEFAULT_CUSTOMER_COUNT,
    "random_seed": DEFAULT_RANDOM_SEED,
}


def init_session_state() -> None:
    """Inisialisasi seluruh kunci session_state secara idempoten (tidak mereset saat pindah halaman)."""
    defaults: Dict[str, Any] = {
        "current_page": "Dashboard",
        "active_area_name": "",
        "active_area_display_name": "",
        "active_area_km2": 0.0,
        "active_area_fetched_at": "",
        "active_area_bounds": None,
        "active_area_source_type": "",
        "area_warning": None,
        "active_polygon": None,
        "active_polygon_projected": None,
        "road_graph": None,
        "graph_crs": None,
        "graph_summary": {},
        "network_type": DEFAULT_NETWORK_TYPE,
        "include_cafes": False,
        "graph_status": {
            "loaded": False,
            "node_count": 0,
            "edge_count": 0,
            "message": "Belum ada wilayah dimuat.",
        },
        "restaurants": [],
        "selected_restaurant_id": None,
        "customer_points": [],
        "active_customer_id": None,
        "active_order": None,
        "route_results": [],
        "focused_route_id": "ALL",
        "last_route_signature": None,
        "last_processed_click": None,
        "simulation_params": dict(DEFAULT_SIMULATION_PARAMS),
        "map_layers": {
            "show_area": True,
            "show_road_network": False,
            "show_snapping": True,
            "show_alternatives": True,
            "show_legend": True,
        },
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def invalidate_route_results() -> None:
    """Bersihkan hasil rute agar UI tidak menampilkan rute basi saat input/parameter berubah."""
    st.session_state["active_order"] = None
    st.session_state["route_results"] = []
    st.session_state["focused_route_id"] = "ALL"
    st.session_state["last_route_signature"] = None


def reset_simulation_state(keep_area: bool = True) -> None:
    """Reset pelanggan, order, dan hasil rute (opsional mempertahankan wilayah & graf)."""
    st.session_state["customer_points"] = []
    st.session_state["active_customer_id"] = None
    st.session_state["last_processed_click"] = None
    invalidate_route_results()

    if not keep_area:
        st.session_state["active_area_name"] = ""
        st.session_state["active_area_display_name"] = ""
        st.session_state["active_area_km2"] = 0.0
        st.session_state["active_area_fetched_at"] = ""
        st.session_state["active_area_bounds"] = None
        st.session_state["active_area_source_type"] = ""
        st.session_state["area_warning"] = None
        st.session_state["active_polygon"] = None
        st.session_state["active_polygon_projected"] = None
        st.session_state["road_graph"] = None
        st.session_state["graph_crs"] = None
        st.session_state["graph_summary"] = {}
        st.session_state["restaurants"] = []
        st.session_state["selected_restaurant_id"] = None
        st.session_state["graph_status"] = {
            "loaded": False,
            "node_count": 0,
            "edge_count": 0,
            "message": "Belum ada wilayah dimuat.",
        }


@st.cache_resource(show_spinner=False)
def _cached_load_area(
    place_name: str,
    network_type: str,
    include_cafes: bool,
    max_area_km2: float,
) -> AreaData:
    """Cache hasil pemuatan area OSM agar tidak mengunduh ulang pada area & parameter sama."""
    return load_operational_area(
        place_name=place_name,
        network_type=network_type,
        max_area_km2=max_area_km2,
        include_cafes=include_cafes,
        use_cache=True,
    )


@st.cache_resource(show_spinner=False)
def _cached_load_area_from_bbox(
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
    area_label: str,
    network_type: str,
    include_cafes: bool,
    max_area_km2: float,
) -> AreaData:
    """Cache hasil pemuatan area OSM dari bounding box manual."""
    return load_operational_area_from_bbox(
        min_lat=min_lat,
        max_lat=max_lat,
        min_lon=min_lon,
        max_lon=max_lon,
        area_label=area_label,
        network_type=network_type,
        max_area_km2=max_area_km2,
        include_cafes=include_cafes,
        use_cache=True,
    )


def _apply_area_data_to_state(area_data: AreaData, include_cafes: bool) -> AreaData:
    """Simpan bundel AreaData beserta metadata dan hasil snapping restoran ke session_state."""
    max_snap_m = float(st.session_state["simulation_params"]["max_snap_distance_m"])
    snapped_restaurants: List[Dict[str, Any]] = []

    for row in area_data.restaurants_df.to_dict(orient="records"):
        rest_obj = snap_restaurant_to_graph(
            row,
            graph=area_data.graph,
            max_snap_distance_m=None,  # Semua restoran OSM tetap dimuat; batas snap divalidasi saat routing
            source_crs=CRS_WGS84,
        )
        rest_dict = rest_obj.to_dict()
        rest_dict["within_default_snap"] = (
            rest_obj.snap_distance_m is not None and rest_obj.snap_distance_m <= max_snap_m
        )
        snapped_restaurants.append(rest_dict)

    st.session_state["active_area_name"] = area_data.place_name
    st.session_state["active_area_display_name"] = area_data.display_name
    st.session_state["active_area_km2"] = area_data.area_km2
    st.session_state["active_area_fetched_at"] = area_data.fetched_at
    st.session_state["active_area_bounds"] = area_data.bounds_wgs84
    st.session_state["active_area_source_type"] = area_data.source_type
    st.session_state["area_warning"] = area_data.area_warning
    st.session_state["active_polygon"] = area_data.polygon
    st.session_state["active_polygon_projected"] = area_data.polygon_projected
    st.session_state["road_graph"] = area_data.graph
    st.session_state["graph_crs"] = area_data.crs_metric
    st.session_state["graph_summary"] = dict(area_data.graph_summary or {})
    st.session_state["network_type"] = area_data.network_type
    st.session_state["include_cafes"] = include_cafes
    st.session_state["restaurants"] = snapped_restaurants
    st.session_state["selected_restaurant_id"] = (
        snapped_restaurants[0]["restaurant_id"] if snapped_restaurants else None
    )
    st.session_state["graph_status"] = {
        "loaded": True,
        "node_count": area_data.node_count,
        "edge_count": area_data.edge_count,
        "message": (
            f"Wilayah '{area_data.place_name}' berhasil dimuat "
            f"({area_data.area_km2:.2f} km², {area_data.node_count:,} node, {area_data.edge_count:,} edge)."
        ),
    }

    reset_simulation_state(keep_area=True)
    return area_data


def load_osm_area(
    place_name: str,
    network_type: str = DEFAULT_NETWORK_TYPE,
    include_cafes: bool = False,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
) -> AreaData:
    """Muat wilayah operasional via geocoding nama wilayah dan simpan ke state."""
    area_data = _cached_load_area(
        place_name=place_name.strip(),
        network_type=network_type,
        include_cafes=include_cafes,
        max_area_km2=max_area_km2,
    )
    return _apply_area_data_to_state(area_data, include_cafes=include_cafes)


def load_osm_area_from_bbox(
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
    area_label: str = "",
    network_type: str = DEFAULT_NETWORK_TYPE,
    include_cafes: bool = False,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
) -> AreaData:
    """Muat wilayah operasional via koordinat bounding box manual dan simpan ke state."""
    area_data = _cached_load_area_from_bbox(
        min_lat=round(float(min_lat), 6),
        max_lat=round(float(max_lat), 6),
        min_lon=round(float(min_lon), 6),
        max_lon=round(float(max_lon), 6),
        area_label=area_label.strip(),
        network_type=network_type,
        include_cafes=include_cafes,
        max_area_km2=max_area_km2,
    )
    return _apply_area_data_to_state(area_data, include_cafes=include_cafes)


def import_manual_restaurants_csv(csv_bytes: bytes) -> Tuple[int, List[str]]:
    """Impor daftar restoran manual dari file CSV, validasi poligon, dan lakukan edge snapping."""
    polygon = st.session_state.get("active_polygon")
    graph = st.session_state.get("road_graph")

    if polygon is None or graph is None:
        return 0, ["Muat wilayah operasional terlebih dahulu sebelum mengimpor CSV."]

    valid_rows, warnings = parse_manual_restaurants_csv(csv_bytes, polygon)
    if not valid_rows:
        return 0, warnings

    existing = st.session_state["restaurants"]
    existing_keys = {
        (str(r.get("name", "")).strip().lower(), round(float(r["x"]), 5), round(float(r["y"]), 5))
        for r in existing
    }
    added_count = 0

    for item in valid_rows:
        dedup_key = (item["name"].lower(), round(float(item["lon"]), 5), round(float(item["lat"]), 5))
        if dedup_key in existing_keys:
            warnings.append(f"'{item['name']}' dilewati: sudah ada pada daftar restoran aktif.")
            continue

        new_id = f"MAN_{len(existing) + 1:04d}"
        rest = Restaurant(
            restaurant_id=new_id,
            name=item["name"],
            x=float(item["lon"]),
            y=float(item["lat"]),
            source="manual",
            amenity=item.get("amenity", "restaurant"),
        )
        snapped = snap_restaurant_to_graph(rest, graph=graph, source_crs=CRS_WGS84)
        rest_dict = snapped.to_dict()
        existing.append(rest_dict)
        existing_keys.add(dedup_key)
        added_count += 1

        if st.session_state["selected_restaurant_id"] is None:
            st.session_state["selected_restaurant_id"] = rest_dict["restaurant_id"]

    return added_count, warnings


def add_manual_restaurant(
    name: str,
    lon: float,
    lat: float,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Validasi terhadap polygon aktif, lakukan edge snapping, dan tambahkan restoran manual."""
    polygon = st.session_state.get("active_polygon")
    graph = st.session_state.get("road_graph")

    if polygon is None or graph is None:
        return False, "Muat wilayah operasional terlebih dahulu.", None

    cleaned_name = name.strip()
    if not cleaned_name:
        return False, "Nama restoran wajib diisi.", None

    if not is_point_inside_polygon((lon, lat), polygon):
        return (
            False,
            "Koordinat restoran berada di luar batas polygon wilayah operasional aktif.",
            None,
        )

    existing_count = len(st.session_state["restaurants"])
    new_id = f"MAN_{existing_count + 1:04d}"
    rest = Restaurant(
        restaurant_id=new_id,
        name=cleaned_name,
        x=float(lon),
        y=float(lat),
        source="manual",
        amenity="restaurant",
    )
    snapped = snap_restaurant_to_graph(rest, graph=graph, source_crs=CRS_WGS84)
    rest_dict = snapped.to_dict()

    st.session_state["restaurants"].append(rest_dict)
    if st.session_state["selected_restaurant_id"] is None:
        st.session_state["selected_restaurant_id"] = rest_dict["restaurant_id"]

    return (
        True,
        f"Restoran '{cleaned_name}' berhasil ditambahkan (jarak snap: {snapped.snap_distance_m:.1f} m).",
        rest_dict,
    )


def get_selected_restaurant() -> Optional[Dict[str, Any]]:
    sel_id = st.session_state.get("selected_restaurant_id")
    for r in st.session_state.get("restaurants", []):
        if r["restaurant_id"] == sel_id:
            return r
    return None


def get_active_customer() -> Optional[Dict[str, Any]]:
    cid = st.session_state.get("active_customer_id")
    for c in st.session_state.get("customer_points", []):
        if c["customer_id"] == cid:
            return c
    return None


def build_route_comparison_table(route_results: List[Dict[str, Any]]) -> pd.DataFrame:
    """Susun DataFrame perbandingan metrik rute utama vs rute alternatif."""
    rows = []
    for idx, route in enumerate(route_results):
        is_primary = route.get("route_type") == "utama"
        dist_m = float(route.get("total_distance_m", 0.0))
        dist_km = float(route.get("total_distance_km", dist_m / 1000.0))
        detour_m = float(route.get("detour_distance_m", 0.0))
        detour_pct = float(route.get("detour_percentage", 0.0))
        overlap_ratio = float(route.get("edge_overlap_ratio", 1.0 if is_primary else 0.0))

        default_name = "Rute Utama (Dijkstra)" if is_primary else f"Alternatif #{idx}"
        rows.append(
            {
                "ID Rute": route.get("route_id", f"route_{idx}"),
                "Nama Rute": route.get("route_name") or default_name,
                "Jenis": "Utama" if is_primary else "Alternatif",
                "Jarak (m)": round(dist_m, 1),
                "Jarak (km)": round(dist_km, 3),
                "Detour (m)": round(detour_m, 1),
                "Detour (%)": round(detour_pct, 2),
                "Overlap (%)": round(overlap_ratio * 100.0, 1),
                "Jumlah Edge": int(route.get("edge_count", len(route.get("edge_path", [])))),
                "Jumlah Node": int(route.get("node_count", len(route.get("node_path", [])))),
                "Status": str(route.get("validation_status", "valid")).upper(),
            }
        )
    return pd.DataFrame(rows)