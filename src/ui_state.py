from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st
from shapely import wkt as shapely_wkt
from shapely.geometry import Point

logger = logging.getLogger("delivery_routing_app")
if not logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


DEFAULT_AREAS: Tuple[str, ...] = (
    "Gondokusuman, Yogyakarta, Indonesia",
    "Jetis, Yogyakarta, Indonesia",
    "Danurejan, Yogyakarta, Indonesia",
    "Umbulharjo, Yogyakarta, Indonesia",
)


def init_session_state() -> None:
    """Inisialisasi seluruh kunci session_state secara aman tanpa menimpa data aktif."""
    defaults: Dict[str, Any] = {
        "current_page": "Dashboard",
        # Status wilayah & graf
        "active_area_name": None,
        "area_polygon": None,
        "road_graph": None,
        "graph_status": {
            "loaded": False,
            "node_count": 0,
            "edge_count": 0,
            "crs": "EPSG:4326",
            "loaded_at": None,
            "source": "Belum dimuat",
        },
        # Daftar restoran (list of dict agar aman dari mutasi cache)
        "restaurants": [],
        "restaurant_source_status": "Belum dimuat",
        # State simulasi pengantaran
        "selected_restaurant_id": None,
        "generated_customers": [],
        "selected_customer_id": None,
        "active_order": None,
        "route_results": None,
        "selected_route_view": "ALL",
        "last_simulation_summary": None,
        # Kontrol interaksi klik peta
        "last_processed_click": None,
        "pending_click_xy": None,
        # Preferensi layer peta
        "map_show_area": True,
        "map_show_roads": False,
        "map_show_snapping": True,
        "map_show_alternatives": True,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


# ---------------------------------------------------------------------------
# Pemuatan Data OSM dengan Caching Aman (tanpa mutasi objek cache)
# ---------------------------------------------------------------------------

@st.cache_resource(show_spinner=False)
def _load_osm_graph_and_polygon_cached(place_name: str, network_type: str = "drive") -> Tuple[Any, Any]:
    """
    Unduh polygon batas wilayah dan graf jalan berarah dari OpenStreetMap via OSMnx.
    Di-cache sebagai resource read-only; jangan memutasi graf ini secara langsung.
    """
    import osmnx as ox

    gdf_area = ox.geocode_to_gdf(place_name)
    if gdf_area.empty:
        raise ValueError("Wilayah tidak ditemukan di OpenStreetMap.")

    polygon = gdf_area.geometry.iloc[0]
    graph = ox.graph_from_polygon(polygon, network_type=network_type, simplify=True)
    if graph.number_of_nodes() == 0 or graph.number_of_edges() == 0:
        raise ValueError("Jaringan jalan tidak tersedia untuk wilayah ini.")

    return graph, polygon


@st.cache_data(show_spinner=False)
def _fetch_osm_restaurants_cached(polygon_wkt: str, max_items: int = 40) -> List[Dict[str, Any]]:
    """
    Ambil POI restoran dari OpenStreetMap di dalam polygon (parameter berupa WKT string agar hashable).
    Mengembalikan salinan data dict baru untuk dipakai di session_state.
    """
    import osmnx as ox

    polygon = shapely_wkt.loads(polygon_wkt)
    tags = {"amenity": ["restaurant", "cafe", "fast_food"]}
    try:
        gdf_pois = ox.features_from_polygon(polygon, tags=tags)
    except Exception as exc:
        logger.warning("Tidak ada POI restoran OSM yang ditemukan atau gagal mengambil POI: %s", exc)
        return []

    if gdf_pois is None or gdf_pois.empty:
        return []

    records: List[Dict[str, Any]] = []
    seen_coords = set()

    for idx, row in gdf_pois.iterrows():
        geom = row.get("geometry")
        if geom is None or geom.is_empty:
            continue
        pt = geom if isinstance(geom, Point) else geom.centroid
        lon, lat = round(float(pt.x), 6), round(float(pt.y), 6)
        if (lon, lat) in seen_coords:
            continue
        seen_coords.add((lon, lat))

        raw_name = row.get("name")
        name = str(raw_name).strip() if pd.notna(raw_name) and str(raw_name).strip() else f"Restoran OSM #{len(records) + 1}"
        records.append(
            {
                "restaurant_id": f"osm_rest_{len(records) + 1:03d}",
                "name": name,
                "x": lon,
                "y": lat,
                "source": "OSM",
            }
        )
        if len(records) >= max_items:
            break

    return records


def load_area_into_state(place_name: str, network_type: str = "drive") -> Tuple[bool, str]:
    """
    Muat wilayah OSM, graf jaringan jalan, dan restoran OSM ke st.session_state.
    Menangkap exception teknis ke log dan mengembalikan pesan ramah pengguna.
    """
    cleaned_name = place_name.strip()
    if not cleaned_name:
        return False, "Nama wilayah tidak boleh kosong."

    try:
        graph, polygon = _load_osm_graph_and_polygon_cached(cleaned_name, network_type=network_type)
    except Exception as exc:
        logger.exception("Gagal memuat graf OSM untuk wilayah '%s': %s", cleaned_name, exc)
        return (
            False,
            "Gagal memuat data OpenStreetMap untuk wilayah tersebut. "
            "Periksa ejaan nama wilayah atau koneksi internet Anda, lalu coba kembali.",
        )

    osm_restaurants = [dict(item) for item in _fetch_osm_restaurants_cached(polygon.wkt)]

    # Pertahankan restoran manual yang masih berada di dalam polygon baru
    existing_manual = [
        dict(r)
        for r in st.session_state.get("restaurants", [])
        if r.get("source") == "Manual" and polygon.contains(Point(float(r["x"]), float(r["y"])))
    ]
    combined_restaurants = osm_restaurants + existing_manual

    st.session_state["active_area_name"] = cleaned_name
    st.session_state["area_polygon"] = polygon
    st.session_state["road_graph"] = graph
    st.session_state["graph_status"] = {
        "loaded": True,
        "node_count": int(graph.number_of_nodes()),
        "edge_count": int(graph.number_of_edges()),
        "crs": str(graph.graph.get("crs", "EPSG:4326")),
        "loaded_at": datetime.now().strftime("%d %b %Y, %H:%M WIB"),
        "source": "OpenStreetMap (OSMnx)",
    }
    st.session_state["restaurants"] = combined_restaurants
    _refresh_restaurant_source_status()

    # Reset state simulasi hanya ketika wilayah berubah
    st.session_state["selected_restaurant_id"] = (
        combined_restaurants[0]["restaurant_id"] if combined_restaurants else None
    )
    st.session_state["generated_customers"] = []
    st.session_state["selected_customer_id"] = None
    st.session_state["active_order"] = None
    st.session_state["route_results"] = None
    st.session_state["selected_route_view"] = "ALL"
    st.session_state["pending_click_xy"] = None

    return (
        True,
        f"Wilayah '{cleaned_name}' berhasil dimuat "
        f"({graph.number_of_nodes():,} node, {graph.number_of_edges():,} edge, "
        f"{len(osm_restaurants)} restoran OSM).",
    )


def add_manual_restaurant(name: str, lat: float, lon: float) -> Tuple[bool, str]:
    """Tambahkan restoran manual setelah validasi koordinat terhadap polygon aktif."""
    clean_name = name.strip()
    if not clean_name:
        return False, "Nama restoran wajib diisi."

    polygon = st.session_state.get("area_polygon")
    if polygon is not None and not polygon.contains(Point(float(lon), float(lat))):
        return False, "Koordinat restoran berada di luar batas wilayah operasional aktif."

    existing = list(st.session_state.get("restaurants", []))
    manual_count = sum(1 for r in existing if r.get("source") == "Manual")
    new_record = {
        "restaurant_id": f"manual_rest_{manual_count + 1:03d}",
        "name": clean_name,
        "x": round(float(lon), 6),
        "y": round(float(lat), 6),
        "source": "Manual",
    }
    existing.append(new_record)
    st.session_state["restaurants"] = existing
    if st.session_state.get("selected_restaurant_id") is None:
        st.session_state["selected_restaurant_id"] = new_record["restaurant_id"]
    _refresh_restaurant_source_status()
    return True, f"Restoran manual '{clean_name}' berhasil ditambahkan."


def _refresh_restaurant_source_status() -> None:
    restaurants = st.session_state.get("restaurants", [])
    n_osm = sum(1 for r in restaurants if r.get("source") == "OSM")
    n_manual = sum(1 for r in restaurants if r.get("source") == "Manual")
    if n_osm > 0 and n_manual > 0:
        status = f"Campuran (OSM: {n_osm}, Manual: {n_manual})"
    elif n_osm > 0:
        status = f"OpenStreetMap ({n_osm})"
    elif n_manual > 0:
        status = f"Input Manual ({n_manual})"
    else:
        status = "Belum ada restoran"
    st.session_state["restaurant_source_status"] = status


# ---------------------------------------------------------------------------
# Utilitas Ekstraksi & Tabel Pembanding Rute
# ---------------------------------------------------------------------------

def collect_route_options(route_results: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Susun daftar terstruktur berisi rute utama dan seluruh rute alternatif."""
    if not route_results:
        return []

    items: List[Dict[str, Any]] = []
    primary = route_results.get("primary_route")
    if primary:
        p_copy = dict(primary)
        p_id = str(p_copy.get("route_id") or "primary")
        p_copy["route_id"] = p_id
        p_copy["display_name"] = "Rute Utama (Terpendek)"
        p_copy["category"] = "Utama"
        items.append(p_copy)

    for idx, alt in enumerate(route_results.get("alternative_routes", []), start=1):
        a_copy = dict(alt)
        a_id = str(a_copy.get("route_id") or f"alt_{idx}")
        a_copy["route_id"] = a_id
        a_copy["display_name"] = f"Rute Alternatif #{idx}"
        a_copy["category"] = f"Alternatif #{idx}"
        items.append(a_copy)

    return items


def build_route_comparison_df(route_results: Optional[Dict[str, Any]]) -> pd.DataFrame:
    """Bangun DataFrame pembanding rute untuk ditampilkan di bawah peta."""
    options = collect_route_options(route_results)
    if not options:
        return pd.DataFrame()

    primary_dist = float(options[0].get("total_distance_m") or 0.0)
    rows: List[Dict[str, Any]] = []

    for item in options:
        dist_m = float(item.get("total_distance_m") or 0.0)
        detour_m = item.get("detour_distance_m")
        if detour_m is None:
            detour_m = max(0.0, dist_m - primary_dist)

        detour_pct = item.get("detour_percentage")
        if detour_pct is None:
            detour_pct = (detour_m / primary_dist * 100.0) if primary_dist > 0 else 0.0

        overlap_ratio = item.get("overlap_ratio")
        overlap_str = (
            "100.0% (Acuan)"
            if item["category"] == "Utama"
            else (f"{float(overlap_ratio) * 100.0:.1f}%" if overlap_ratio is not None else "-")
        )
        edge_count = len(item.get("edge_path") or [])
        node_count = len(item.get("node_path") or [])

        rows.append(
            {
                "ID Rute": item["route_id"],
                "Kategori": item["category"],
                "Jarak (m)": round(dist_m, 1),
                "Jarak (km)": round(dist_m / 1000.0, 2),
                "Detour (m)": round(float(detour_m), 1),
                "Detour (%)": round(float(detour_pct), 1),
                "Overlap": overlap_str,
                "Segmen / Node": f"{edge_count} / {node_count}",
            }
        )

    return pd.DataFrame(rows)