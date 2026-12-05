"""Layanan pengambilan, validasi, dan normalisasi data spasial OpenStreetMap."""

from __future__ import annotations

import io
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Union

import geopandas as gpd
import networkx as nx
import osmnx as ox
import pandas as pd
import requests
import shapely
from pyproj import CRS, Transformer
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box

from src.config import (
    CACHE_DIR,
    CRS_FALLBACK_METRIC,
    CRS_WGS84,
    DEFAULT_MAX_AREA_KM2,
    DEFAULT_NETWORK_TYPE,
    DEFAULT_SEARCH_RADIUS_KM,
    OSM_OPTIONAL_AMENITIES,
    OSM_REQUEST_TIMEOUT_SEC,
    OSM_RESTAURANT_AMENITIES,
    OSM_USER_AGENT,
    WARNING_AREA_KM2,
    ensure_directories,
)
from src.graph_builder import get_graph_summary

logger = logging.getLogger(__name__)

PolygonLike = Union[Polygon, MultiPolygon]


# === Custom Exceptions ===
class OSMServiceError(Exception):
    """Base exception untuk seluruh kesalahan pada layanan OpenStreetMap."""


class AreaNotFoundError(OSMServiceError):
    """Wilayah tidak ditemukan atau tidak memiliki batas poligon yang valid."""


class AreaTooLargeError(OSMServiceError):
    """Luas wilayah melebihi ambang batas operasional yang aman."""


class OSMConnectionError(OSMServiceError):
    """Kesalahan jaringan, timeout, atau rate-limit dari Nominatim/Overpass."""


class EmptyGraphError(OSMServiceError):
    """Jaringan jalan yang dimuat tidak memiliki node atau edge yang dapat dirutekan."""


# === Struktur Data Output ===
@dataclass
class AreaData:
    """Bundel lengkap data wilayah operasional hasil pemuatan dari OSM."""

    place_name: str
    display_name: str
    polygon: PolygonLike            # EPSG:4326 (WGS84)
    polygon_projected: PolygonLike  # CRS metrik graf (UTM lokal)
    area_km2: float
    area_warning: Optional[str]
    graph: nx.MultiDiGraph          # Proyeksi metrik (satuan meter)
    crs_wgs84: str
    crs_metric: str
    restaurants_df: pd.DataFrame    # Kolom standar dengan lon/lat & x/y (WGS84)
    network_type: str
    node_count: int
    edge_count: int
    restaurant_count: int
    fetched_at: str = ""
    bounds_wgs84: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    source_type: str = "place_name"
    graph_summary: dict[str, Any] = field(default_factory=dict)


def configure_osmnx(
    use_cache: bool = True,
    cache_folder: Optional[Path] = None,
    timeout: int = OSM_REQUEST_TIMEOUT_SEC,
) -> None:
    """Mengatur konfigurasi global OSMnx secara aman lintas versi v1 dan v2."""
    ensure_directories()
    target_cache = cache_folder or CACHE_DIR
    target_cache.mkdir(parents=True, exist_ok=True)

    ox.settings.use_cache = use_cache
    ox.settings.cache_folder = str(target_cache)
    ox.settings.log_console = False

    if hasattr(ox.settings, "requests_timeout"):
        ox.settings.requests_timeout = timeout
    elif hasattr(ox.settings, "timeout"):
        ox.settings.timeout = timeout

    if hasattr(ox.settings, "http_user_agent"):
        ox.settings.http_user_agent = OSM_USER_AGENT
    elif hasattr(ox.settings, "requests_kwargs"):
        kwargs = dict(getattr(ox.settings, "requests_kwargs", {}) or {})
        headers = dict(kwargs.get("headers", {}) or {})
        headers["User-Agent"] = OSM_USER_AGENT
        kwargs["headers"] = headers
        ox.settings.requests_kwargs = kwargs


def _project_geometry(
    geometry: PolygonLike,
    src_crs: Union[str, CRS],
    dst_crs: Union[str, CRS],
) -> PolygonLike:
    """Proyeksikan geometri Shapely dari src_crs ke dst_crs."""
    src = CRS.from_user_input(src_crs)
    dst = CRS.from_user_input(dst_crs)
    if src == dst:
        return geometry
    transformer = Transformer.from_crs(src, dst, always_xy=True)
    return shapely.transform(
        geometry,
        transformer.transform,
        interleaved=False,
    )


def _calculate_polygon_area_km2(polygon_wgs84: PolygonLike) -> float:
    """Menghitung luas poligon (km²) dengan proyeksi UTM lokal atau fallback metrik."""
    gdf = gpd.GeoDataFrame({"geometry": [polygon_wgs84]}, crs=CRS_WGS84)
    try:
        utm_crs = gdf.estimate_utm_crs()
        projected = gdf.to_crs(utm_crs)
    except Exception:
        projected = gdf.to_crs(CRS_FALLBACK_METRIC)
    area_m2 = float(projected.geometry.area.iloc[0])
    return area_m2 / 1_000_000.0


def _validate_max_area_km2(max_area_km2: float) -> float:
    """Pastikan batas luas yang diberikan finite dan lebih besar dari nol."""
    try:
        max_area = float(max_area_km2)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("max_area_km2 harus berupa angka finite yang lebih besar dari nol.") from exc

    if not math.isfinite(max_area) or max_area <= 0:
        raise ValueError("max_area_km2 harus berupa angka finite yang lebih besar dari nol.")
    return max_area


def _ensure_valid_edge_lengths(graph: nx.MultiDiGraph) -> None:
    """Pastikan seluruh edge memiliki atribut `length` numerik non-negatif dalam meter."""
    for u, v, key, data in graph.edges(keys=True, data=True):
        raw_len = data.get("length")
        is_valid_len = False
        if raw_len is not None:
            try:
                val = float(raw_len)
                is_valid_len = (not math.isnan(val)) and (not math.isinf(val)) and (val >= 0.0)
            except (TypeError, ValueError):
                is_valid_len = False

        if not is_valid_len:
            geom = data.get("geometry")
            if isinstance(geom, LineString):
                data["length"] = float(geom.length)
            else:
                nu = graph.nodes[u]
                nv = graph.nodes[v]
                dx = float(nv["x"]) - float(nu["x"])
                dy = float(nv["y"]) - float(nu["y"])
                data["length"] = float(math.hypot(dx, dy))


def geocode_area(place_name: str) -> tuple[str, PolygonLike]:
    """Mengubah nama wilayah administratif menjadi poligon batas resmi (EPSG:4326)."""
    cleaned = place_name.strip()
    if not cleaned:
        raise AreaNotFoundError("Nama wilayah tidak boleh kosong.")

    try:
        gdf = ox.geocode_to_gdf(cleaned)
    except (requests.exceptions.RequestException, TimeoutError) as exc:
        raise OSMConnectionError(
            f"Gagal menghubungi layanan Nominatim/OSM untuk '{cleaned}'. "
            "Periksa koneksi internet atau coba beberapa saat lagi."
        ) from exc
    except Exception as exc:
        msg = str(exc).lower()
        if any(k in msg for k in ("connection", "timeout", "timed out", "http", "429", "504")):
            raise OSMConnectionError(
                f"Terjadi gangguan koneksi/rate-limit saat geocoding '{cleaned}': {exc}"
            ) from exc
        raise AreaNotFoundError(
            f"Wilayah '{cleaned}' tidak ditemukan di OpenStreetMap. "
            "Coba gunakan nama yang lebih spesifik (contoh: 'Kecamatan Gondokusuman, Yogyakarta')."
        ) from exc

    if gdf is None or gdf.empty:
        raise AreaNotFoundError(f"Tidak ada hasil geocoding untuk '{cleaned}'.")

    geom = gdf.geometry.iloc[0]
    if geom is None or geom.is_empty or not isinstance(geom, (Polygon, MultiPolygon)):
        raise AreaNotFoundError(
            f"Wilayah '{cleaned}' tidak mengembalikan batas poligon administratif "
            f"(diterima: {type(geom).__name__}). Pilih nama wilayah administratif seperti kecamatan/kota."
        )

    if not geom.is_valid:
        geom = geom.buffer(0)

    display_name = (
        str(gdf["display_name"].iloc[0])
        if "display_name" in gdf.columns and pd.notna(gdf["display_name"].iloc[0])
        else cleaned
    )
    return display_name, geom


def validate_area_size(
    polygon_wgs84: PolygonLike,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
) -> tuple[float, Optional[str]]:
    """Memvalidasi apakah luas wilayah berada dalam batas aman operasional."""
    max_area_km2 = _validate_max_area_km2(max_area_km2)
    area_km2 = _calculate_polygon_area_km2(polygon_wgs84)

    if area_km2 <= 0:
        raise AreaNotFoundError("Poligon wilayah memiliki luas 0 km² dan tidak valid.")

    if area_km2 > max_area_km2:
        raise AreaTooLargeError(
            f"Luas wilayah ({area_km2:.2f} km²) melebihi batas aman {max_area_km2:.1f} km². "
            "Pilih wilayah yang lebih kecil (misal tingkat kecamatan atau kelurahan)."
        )

    warning_msg: Optional[str] = None
    if area_km2 > WARNING_AREA_KM2:
        warning_msg = (
            f"Luas wilayah cukup besar ({area_km2:.2f} km²). "
            "Pengunduhan graf dan perhitungan rute alternatif dapat memakan waktu lebih lama."
        )

    return area_km2, warning_msg


def fetch_road_graph(
    polygon_wgs84: PolygonLike,
    network_type: str = DEFAULT_NETWORK_TYPE,
) -> nx.MultiDiGraph:
    """Mengunduh graf jaringan jalan berarah dari OSM dan memproyeksikannya ke CRS metrik."""
    try:
        raw_graph = ox.graph_from_polygon(
            polygon_wgs84,
            network_type=network_type,
            simplify=True,
            retain_all=True,
        )
    except (requests.exceptions.RequestException, TimeoutError) as exc:
        raise OSMConnectionError(
            "Gagal mengunduh jaringan jalan dari Overpass API (timeout/gangguan jaringan). "
            "Coba lagi atau pilih wilayah lebih kecil."
        ) from exc
    except Exception as exc:
        msg = str(exc).lower()
        if any(k in msg for k in ("connection", "timeout", "timed out", "http", "429", "504", "overpass")):
            raise OSMConnectionError(
                f"Overpass API mengalami gangguan atau rate-limit: {exc}"
            ) from exc
        if "no graph nodes" in msg or "empty" in msg:
            raise EmptyGraphError(
                "Tidak ditemukan jaringan jalan yang dapat dilalui pada wilayah tersebut."
            ) from exc
        raise OSMServiceError(f"Gagal memproses graf jaringan jalan: {exc}") from exc

    if raw_graph is None or raw_graph.number_of_nodes() == 0 or raw_graph.number_of_edges() == 0:
        raise EmptyGraphError(
            f"Graf jaringan jalan untuk tipe '{network_type}' kosong pada wilayah ini."
        )

    try:
        projected_graph = ox.project_graph(raw_graph)
    except Exception as exc:
        logger.warning("Proyeksi UTM otomatis gagal (%s), menggunakan fallback %s.", exc, CRS_FALLBACK_METRIC)
        projected_graph = ox.project_graph(raw_graph, to_crs=CRS_FALLBACK_METRIC)

    if not isinstance(projected_graph, nx.MultiDiGraph):
        projected_graph = nx.MultiDiGraph(projected_graph)

    if projected_graph.number_of_nodes() == 0 or projected_graph.number_of_edges() == 0:
        raise EmptyGraphError(
            f"Graf jaringan jalan untuk tipe '{network_type}' kosong setelah diproyeksikan."
        )

    components = list(nx.weakly_connected_components(projected_graph))
    projected_graph.graph["component_count"] = len(components)
    projected_graph.graph["largest_component_node_count"] = max(
        (len(component) for component in components),
        default=0,
    )

    _ensure_valid_edge_lengths(projected_graph)
    return projected_graph


def fetch_restaurants(
    polygon_wgs84: PolygonLike,
    include_cafes: bool = False,
) -> gpd.GeoDataFrame:
    """Mengunduh POI restoran dari OSM di dalam poligon wilayah."""
    amenities = list(OSM_RESTAURANT_AMENITIES)
    if include_cafes:
        amenities.extend(OSM_OPTIONAL_AMENITIES)

    tags: dict[str, Any] = {"amenity": amenities}

    try:
        raw_pois = ox.features_from_polygon(polygon_wgs84, tags=tags)
    except (requests.exceptions.RequestException, TimeoutError) as exc:
        raise OSMConnectionError(
            "Gagal mengunduh data restoran dari Overpass API (timeout/gangguan jaringan)."
        ) from exc
    except Exception as exc:
        msg = str(exc).lower()
        if "no matching features" in msg or "no data elements" in msg or "empty" in msg:
            return gpd.GeoDataFrame(columns=["name", "amenity", "geometry"], crs=CRS_WGS84)
        if any(k in msg for k in ("connection", "timeout", "timed out", "http", "429", "504", "overpass")):
            raise OSMConnectionError(f"Gangguan Overpass API saat memuat restoran: {exc}") from exc
        logger.warning("Tidak ada data restoran yang dapat dimuat: %s", exc)
        return gpd.GeoDataFrame(columns=["name", "amenity", "geometry"], crs=CRS_WGS84)

    if raw_pois is None or raw_pois.empty:
        return gpd.GeoDataFrame(columns=["name", "amenity", "geometry"], crs=CRS_WGS84)

    return raw_pois


def normalize_restaurant_data(
    raw_gdf: gpd.GeoDataFrame,
    polygon_wgs84: PolygonLike,
) -> pd.DataFrame:
    """Menormalkan POI restoran OSM menjadi DataFrame titik valid (WGS84) di dalam poligon."""
    columns = [
        "restaurant_id",
        "name",
        "amenity",
        "lon",
        "lat",
        "x",
        "y",
        "source",
        "geometry",
        "osm_id",
    ]
    if raw_gdf is None or raw_gdf.empty:
        return pd.DataFrame(columns=columns)

    gdf = raw_gdf.copy()
    if gdf.crs is None:
        gdf = gdf.set_crs(CRS_WGS84)
    elif str(gdf.crs) != CRS_WGS84:
        gdf = gdf.to_crs(CRS_WGS84)

    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    if gdf.empty:
        return pd.DataFrame(columns=columns)

    # Konversi geometri poligon bangunan restoran menjadi centroid secara akurat di CRS metrik
    non_point_mask = gdf.geometry.geom_type != "Point"
    if non_point_mask.any():
        try:
            utm_crs = gdf.estimate_utm_crs()
            projected_geom = gdf.loc[non_point_mask, "geometry"].to_crs(utm_crs)
            centroids_wgs84 = projected_geom.centroid.to_crs(CRS_WGS84)
        except Exception:
            projected_geom = gdf.loc[non_point_mask, "geometry"].to_crs(CRS_FALLBACK_METRIC)
            centroids_wgs84 = projected_geom.centroid.to_crs(CRS_WGS84)
        gdf.loc[non_point_mask, "geometry"] = centroids_wgs84

    # Pastikan seluruh titik berada di dalam atau pada batas poligon operasional
    gdf = gdf[gdf.geometry.apply(lambda pt: isinstance(pt, Point) and polygon_wgs84.covers(pt))].copy()
    if gdf.empty:
        return pd.DataFrame(columns=columns)

    records: list[dict[str, Any]] = []
    seen_coords: set[tuple[str, float, float]] = set()
    unnamed_counter = 1

    for idx, row in gdf.iterrows():
        geom: Point = row.geometry
        lon = round(float(geom.x), 6)
        lat = round(float(geom.y), 6)

        raw_name = row.get("name") if "name" in row.index else None
        if pd.isna(raw_name) or not str(raw_name).strip():
            name = f"Restoran Tanpa Nama #{unnamed_counter}"
            unnamed_counter += 1
        else:
            name = str(raw_name).strip()

        raw_amenity = row.get("amenity") if "amenity" in row.index else "restaurant"
        amenity = str(raw_amenity).strip() if pd.notna(raw_amenity) else "restaurant"

        dedup_key = (name.lower(), round(lon, 5), round(lat, 5))
        if dedup_key in seen_coords:
            continue
        seen_coords.add(dedup_key)

        if isinstance(idx, tuple) and len(idx) >= 2:
            osm_id = f"{idx[0]}_{idx[1]}"
        else:
            osm_id = str(idx)

        records.append(
            {
                "restaurant_id": f"REST_{len(records) + 1:04d}",
                "name": name,
                "amenity": amenity,
                "lon": lon,
                "lat": lat,
                "x": lon,
                "y": lat,
                "source": "osm",
                "geometry": Point(lon, lat),
                "osm_id": osm_id,
            }
        )

    return pd.DataFrame(records, columns=columns)


def create_bbox_polygon(
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
) -> Polygon:
    """Membentuk dan memvalidasi poligon bounding box WGS84 (EPSG:4326)."""
    coords = (min_lat, max_lat, min_lon, max_lon)
    if not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in coords):
        raise AreaNotFoundError("Koordinat bounding box harus berupa angka yang valid.")

    s_lat, n_lat = float(min_lat), float(max_lat)
    w_lon, e_lon = float(min_lon), float(max_lon)

    if not (-90.0 <= s_lat <= 90.0 and -90.0 <= n_lat <= 90.0):
        raise AreaNotFoundError("Nilai latitude bounding box harus berada di antara -90 dan 90.")
    if not (-180.0 <= w_lon <= 180.0 and -180.0 <= e_lon <= 180.0):
        raise AreaNotFoundError("Nilai longitude bounding box harus berada di antara -180 dan 180.")
    if s_lat >= n_lat:
        raise AreaNotFoundError("Latitude minimum (Selatan) harus lebih kecil dari latitude maksimum (Utara).")
    if w_lon >= e_lon:
        raise AreaNotFoundError("Longitude minimum (Barat) harus lebih kecil dari longitude maksimum (Timur).")

    poly = box(w_lon, s_lat, e_lon, n_lat)
    if not poly.is_valid or poly.is_empty:
        raise AreaNotFoundError("Bounding box menghasilkan poligon yang tidak valid.")
    return poly


def _build_graph_summary_dict(graph: nx.MultiDiGraph) -> dict[str, Any]:
    """Ringkas statistik topologi & konektivitas graf menggunakan src/graph_builder.py."""
    summary = get_graph_summary(graph)
    return {
        "node_count": summary.node_count,
        "edge_count": summary.edge_count,
        "crs": summary.crs,
        "is_projected": summary.is_projected,
        "weakly_connected_components": summary.weakly_connected_components,
        "strongly_connected_components": summary.strongly_connected_components,
        "largest_wcc_nodes": summary.largest_wcc_nodes,
        "largest_scc_nodes": summary.largest_scc_nodes,
        "bounds": summary.bounds,
        "total_length_m": round(summary.total_length_m, 2),
        "oneway_edge_count": summary.oneway_edge_count,
    }


def _build_area_data_from_polygon(
    place_name: str,
    display_name: str,
    polygon_wgs84: PolygonLike,
    source_type: str,
    network_type: str = DEFAULT_NETWORK_TYPE,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    include_cafes: bool = False,
) -> AreaData:
    """Pipeline bersama untuk memuat graf, statistik konektivitas, dan POI dari poligon WGS84."""
    area_km2, area_warning = validate_area_size(polygon_wgs84, max_area_km2=max_area_km2)
    graph = fetch_road_graph(polygon_wgs84, network_type=network_type)

    raw_crs = graph.graph.get("crs", CRS_FALLBACK_METRIC)
    crs_metric = CRS.from_user_input(raw_crs).to_string()
    polygon_projected = _project_geometry(polygon_wgs84, CRS_WGS84, crs_metric)

    raw_restaurants = fetch_restaurants(polygon_wgs84, include_cafes=include_cafes)
    restaurants_df = normalize_restaurant_data(raw_restaurants, polygon_wgs84)

    fetched_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    minx, miny, maxx, maxy = polygon_wgs84.bounds
    bounds_wgs84 = (round(float(minx), 6), round(float(miny), 6), round(float(maxx), 6), round(float(maxy), 6))
    graph_summary = _build_graph_summary_dict(graph)

    return AreaData(
        place_name=place_name.strip(),
        display_name=display_name,
        polygon=polygon_wgs84,
        polygon_projected=polygon_projected,
        area_km2=round(area_km2, 3),
        area_warning=area_warning,
        graph=graph,
        crs_wgs84=CRS_WGS84,
        crs_metric=crs_metric,
        restaurants_df=restaurants_df,
        network_type=network_type,
        node_count=graph.number_of_nodes(),
        edge_count=graph.number_of_edges(),
        restaurant_count=len(restaurants_df),
        fetched_at=fetched_at,
        bounds_wgs84=bounds_wgs84,
        source_type=source_type,
        graph_summary=graph_summary,
    )


def parse_manual_restaurants_csv(
    csv_content: Union[bytes, str],
    polygon_wgs84: PolygonLike,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Mem-parsing file CSV restoran manual, memvalidasi batas poligon, dan memberi label source='manual'."""
    if isinstance(csv_content, bytes):
        text = csv_content.decode("utf-8-sig", errors="replace")
    else:
        text = str(csv_content)

    if not text.strip():
        return [], ["File CSV kosong."]

    try:
        df = pd.read_csv(io.StringIO(text))
    except Exception as exc:
        logger.warning("Gagal membaca file CSV restoran manual: %s", exc)
        return [], ["Format CSV tidak dapat dibaca. Pastikan pemisah kolom menggunakan koma (,)."]

    if df.empty:
        return [], ["File CSV tidak memiliki baris data."]

    col_map = {str(c).strip().lower(): c for c in df.columns}
    name_col = next((col_map[k] for k in ("name", "nama", "nama_restoran", "restaurant_name") if k in col_map), None)
    lat_col = next((col_map[k] for k in ("latitude", "lat", "y") if k in col_map), None)
    lon_col = next((col_map[k] for k in ("longitude", "lon", "lng", "long", "x") if k in col_map), None)
    amenity_col = next((col_map[k] for k in ("amenity", "kategori", "category") if k in col_map), None)

    missing = []
    if name_col is None:
        missing.append("name/nama")
    if lat_col is None:
        missing.append("latitude/lat")
    if lon_col is None:
        missing.append("longitude/lon")
    if missing:
        return [], [f"Kolom wajib tidak ditemukan pada CSV: {', '.join(missing)}."]

    valid_records: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_keys: set[tuple[str, float, float]] = set()

    for row_idx, row in df.iterrows():
        line_no = int(row_idx) + 2  # Baris 1 adalah header
        raw_name = row.get(name_col)
        if pd.isna(raw_name) or not str(raw_name).strip():
            warnings.append(f"Baris {line_no} dilewati: nama restoran kosong.")
            continue
        name = str(raw_name).strip()

        try:
            lat = float(row.get(lat_col))
            lon = float(row.get(lon_col))
        except (TypeError, ValueError):
            warnings.append(f"Baris {line_no} ('{name}') dilewati: koordinat bukan angka valid.")
            continue

        if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            warnings.append(f"Baris {line_no} ('{name}') dilewati: koordinat di luar rentang WGS84.")
            continue

        pt = Point(lon, lat)
        if not polygon_wgs84.covers(pt):
            warnings.append(f"Baris {line_no} ('{name}') dilewati: titik berada di luar batas wilayah aktif.")
            continue

        dedup_key = (name.lower(), round(lon, 5), round(lat, 5))
        if dedup_key in seen_keys:
            warnings.append(f"Baris {line_no} ('{name}') dilewati: duplikat di dalam CSV.")
            continue
        seen_keys.add(dedup_key)

        amenity = "restaurant"
        if amenity_col is not None and pd.notna(row.get(amenity_col)) and str(row.get(amenity_col)).strip():
            amenity = str(row.get(amenity_col)).strip()

        valid_records.append(
            {
                "name": name,
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "amenity": amenity,
                "source": "manual",
            }
        )

    return valid_records, warnings


def create_radius_polygon(
    center_lat: float,
    center_lon: float,
    radius_km: float = DEFAULT_SEARCH_RADIUS_KM,
) -> Polygon:
    """Membentuk poligon area operasional (EPSG:4326) berbentuk lingkaran dari titik pusat & radius (km)."""
    if not (
        isinstance(center_lat, (int, float))
        and isinstance(center_lon, (int, float))
        and isinstance(radius_km, (int, float))
        and math.isfinite(float(center_lat))
        and math.isfinite(float(center_lon))
        and math.isfinite(float(radius_km))
    ):
        raise AreaNotFoundError("Koordinat pusat dan radius harus berupa angka yang valid.")

    lat = float(center_lat)
    lon = float(center_lon)
    rad_km = float(radius_km)

    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise AreaNotFoundError("Koordinat pusat berada di luar rentang WGS84.")
    if not (0.1 <= rad_km <= 10.0):
        raise AreaNotFoundError("Radius area operasional harus berada antara 0,1 km hingga 10,0 km.")

    pt_gdf = gpd.GeoDataFrame({"geometry": [Point(lon, lat)]}, crs=CRS_WGS84)
    try:
        utm_crs = pt_gdf.estimate_utm_crs()
        projected_pt = pt_gdf.to_crs(utm_crs)
    except Exception:
        projected_pt = pt_gdf.to_crs(CRS_FALLBACK_METRIC)

    buffered_wgs84 = projected_pt.geometry.buffer(rad_km * 1000.0, quad_segs=32).to_crs(CRS_WGS84).iloc[0]
    if not buffered_wgs84.is_valid:
        buffered_wgs84 = buffered_wgs84.buffer(0)
    if not isinstance(buffered_wgs84, Polygon) or buffered_wgs84.is_empty:
        raise AreaNotFoundError("Gagal membentuk poligon radius yang valid dari titik pusat.")
    return buffered_wgs84


def _geometry_centroid_wgs84(geom: Any) -> tuple[float, float]:
    """Mengembalikan centroid (lat, lon) dalam WGS84 menggunakan proyeksi metrik."""
    if isinstance(geom, Point):
        return float(geom.y), float(geom.x)
    gdf = gpd.GeoDataFrame({"geometry": [geom]}, crs=CRS_WGS84)
    try:
        utm_crs = gdf.estimate_utm_crs()
        cent = gdf.to_crs(utm_crs).geometry.centroid.to_crs(CRS_WGS84).iloc[0]
    except Exception:
        cent = gdf.to_crs(CRS_FALLBACK_METRIC).geometry.centroid.to_crs(CRS_WGS84).iloc[0]
    return float(cent.y), float(cent.x)


def geocode_location_flexible(
    place_name: str,
    radius_km: float = DEFAULT_SEARCH_RADIUS_KM,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    force_radius: bool = False,
) -> tuple[str, PolygonLike, str, Optional[str]]:
    """Geocoding lokasi bebas (kawasan, kampus, jalan, kecamatan, atau kota).

    - Jika OSM mengembalikan poligon administratif dengan luas <= max_area_km2 (dan force_radius=False),
      poligon aslinya digunakan langsung.
    - Jika OSM mengembalikan titik (Point/landmark/jalan) atau poligon terlalu luas (> max_area_km2)
      atau force_radius=True, sistem membentuk poligon radius dari titik pusat lokasi.
    """
    cleaned = place_name.strip()
    if not cleaned:
        raise AreaNotFoundError("Nama lokasi tidak boleh kosong.")

    # 1. Coba geocode_to_gdf untuk memperoleh poligon administratif bila tersedia
    gdf = None
    try:
        gdf = ox.geocode_to_gdf(cleaned)
    except (requests.exceptions.RequestException, TimeoutError) as exc:
        raise OSMConnectionError(
            f"Gagal menghubungi layanan Nominatim/OSM untuk '{cleaned}'. "
            "Periksa koneksi internet atau coba beberapa saat lagi."
        ) from exc
    except Exception as exc:
        msg = str(exc).lower()
        if any(k in msg for k in ("connection", "timeout", "timed out", "http", "429", "504")):
            raise OSMConnectionError(
                f"Terjadi gangguan koneksi/rate-limit saat geocoding '{cleaned}': {exc}"
            ) from exc
        # Bukan gangguan jaringan: kemungkinan hasil berupa titik/landmark -> lanjut ke fallback ox.geocode
        logger.info("geocode_to_gdf tidak mengembalikan poligon untuk '%s', mencoba fallback titik.", cleaned)

    if gdf is not None and not gdf.empty:
        geom = gdf.geometry.iloc[0]
        display_name = (
            str(gdf["display_name"].iloc[0])
            if "display_name" in gdf.columns and pd.notna(gdf["display_name"].iloc[0])
            else cleaned
        )
        if geom is not None and not geom.is_empty:
            if isinstance(geom, (Polygon, MultiPolygon)):
                if not geom.is_valid:
                    geom = geom.buffer(0)
                area_km2 = _calculate_polygon_area_km2(geom)
                if not force_radius and 0 < area_km2 <= max_area_km2:
                    return display_name, geom, "place_name", None

                center_lat, center_lon = _geometry_centroid_wgs84(geom)
                radius_poly = create_radius_polygon(center_lat, center_lon, radius_km=radius_km)
                if force_radius:
                    note = (
                        f"Mode radius aktif: area operasional dibentuk dengan radius {radius_km:.2f} km "
                        f"dari pusat '{cleaned}' ({center_lat:.5f}, {center_lon:.5f})."
                    )
                else:
                    note = (
                        f"Wilayah '{cleaned}' memiliki luas {area_km2:.1f} km² (melebihi batas aman "
                        f"{max_area_km2:.0f} km²). Sistem otomatis menggunakan area radius {radius_km:.2f} km "
                        f"dari titik pusatnya ({center_lat:.5f}, {center_lon:.5f})."
                    )
                return f"{display_name} [Radius {radius_km:.2f} km]", radius_poly, "radius", note

            # Geometri berupa Point / LineString -> bentuk poligon radius
            center_lat, center_lon = _geometry_centroid_wgs84(geom)
            radius_poly = create_radius_polygon(center_lat, center_lon, radius_km=radius_km)
            note = (
                f"Lokasi '{cleaned}' ditemukan sebagai titik/garis ({center_lat:.5f}, {center_lon:.5f}) "
                f"dan dibentuk menjadi area operasional radius {radius_km:.2f} km."
            )
            return f"{display_name} [Radius {radius_km:.2f} km]", radius_poly, "radius", note

    # 2. Fallback: ox.geocode untuk pencarian landmark, kampus, jalan, kawasan (mengembalikan (lat, lon))
    try:
        center_lat, center_lon = ox.geocode(cleaned)
    except (requests.exceptions.RequestException, TimeoutError) as exc:
        raise OSMConnectionError(
            f"Gagal menghubungi layanan Nominatim/OSM untuk '{cleaned}'. "
            "Periksa koneksi internet atau coba beberapa saat lagi."
        ) from exc
    except Exception as exc:
        msg = str(exc).lower()
        if any(k in msg for k in ("connection", "timeout", "timed out", "http", "429", "504")):
            raise OSMConnectionError(
                f"Terjadi gangguan koneksi/rate-limit saat geocoding '{cleaned}': {exc}"
            ) from exc
        raise AreaNotFoundError(
            f"Lokasi '{cleaned}' tidak ditemukan di OpenStreetMap. "
            "Coba tambahkan nama kota/provinsi (contoh: 'Malioboro, Yogyakarta' atau 'Kampus UGM, Yogyakarta')."
        ) from exc

    radius_poly = create_radius_polygon(float(center_lat), float(center_lon), radius_km=radius_km)
    note = (
        f"Lokasi '{cleaned}' ditemukan pada koordinat ({float(center_lat):.5f}, {float(center_lon):.5f}) "
        f"dan dibentuk menjadi area operasional radius {radius_km:.2f} km."
    )
    return f"{cleaned} [Radius {radius_km:.2f} km]", radius_poly, "radius", note


def load_operational_area(
    place_name: str,
    network_type: str = DEFAULT_NETWORK_TYPE,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    include_cafes: bool = False,
    use_cache: bool = True,
    radius_km: float = DEFAULT_SEARCH_RADIUS_KM,
    force_radius: bool = False,
) -> AreaData:
    """Pipeline lengkap pemuatan wilayah operasional dari OpenStreetMap (poligon atau radius bebas)."""
    max_area_km2 = _validate_max_area_km2(max_area_km2)
    configure_osmnx(use_cache=use_cache)
    display_name, polygon_wgs84, source_type, info_note = geocode_location_flexible(
        place_name=place_name,
        radius_km=radius_km,
        max_area_km2=max_area_km2,
        force_radius=force_radius,
    )
    area_data = _build_area_data_from_polygon(
        place_name=place_name,
        display_name=display_name,
        polygon_wgs84=polygon_wgs84,
        source_type=source_type,
        network_type=network_type,
        max_area_km2=max_area_km2,
        include_cafes=include_cafes,
    )
    if info_note:
        area_data.area_warning = (
            f"{info_note} {area_data.area_warning}" if area_data.area_warning else info_note
        )
    return area_data


def load_operational_area_from_bbox(
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
    area_label: str = "",
    network_type: str = DEFAULT_NETWORK_TYPE,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    include_cafes: bool = False,
    use_cache: bool = True,
) -> AreaData:
    """Pipeline lengkap pemuatan wilayah operasional dari koordinat bounding box manual (WGS84)."""
    max_area_km2 = _validate_max_area_km2(max_area_km2)
    configure_osmnx(use_cache=use_cache)
    polygon_wgs84 = create_bbox_polygon(
        min_lat=min_lat,
        max_lat=max_lat,
        min_lon=min_lon,
        max_lon=max_lon,
    )
    cleaned_label = area_label.strip() or (
        f"Bounding Box ({min_lat:.4f}, {min_lon:.4f}) - ({max_lat:.4f}, {max_lon:.4f})"
    )
    display_name = (
        f"{cleaned_label} [BBox: S={min_lat:.5f}, W={min_lon:.5f}, N={max_lat:.5f}, E={max_lon:.5f}]"
    )
    return _build_area_data_from_polygon(
        place_name=cleaned_label,
        display_name=display_name,
        polygon_wgs84=polygon_wgs84,
        source_type="bbox",
        network_type=network_type,
        max_area_km2=max_area_km2,
        include_cafes=include_cafes,
    )