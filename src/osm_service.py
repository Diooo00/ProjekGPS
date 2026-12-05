"""Layanan pengambilan, validasi, dan normalisasi data spasial OpenStreetMap."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

import geopandas as gpd
import networkx as nx
import osmnx as ox
import pandas as pd
import requests
from pyproj import CRS, Transformer
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
import shapely

from src.config import (
    CACHE_DIR,
    CRS_FALLBACK_METRIC,
    CRS_WGS84,
    DEFAULT_MAX_AREA_KM2,
    DEFAULT_NETWORK_TYPE,
    OSM_OPTIONAL_AMENITIES,
    OSM_REQUEST_TIMEOUT_SEC,
    OSM_RESTAURANT_AMENITIES,
    OSM_USER_AGENT,
    WARNING_AREA_KM2,
    ensure_directories,
)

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


def load_operational_area(
    place_name: str,
    network_type: str = DEFAULT_NETWORK_TYPE,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    include_cafes: bool = False,
    use_cache: bool = True,
) -> AreaData:
    """Pipeline lengkap pemuatan wilayah operasional dari OpenStreetMap."""
    max_area_km2 = _validate_max_area_km2(max_area_km2)
    configure_osmnx(use_cache=use_cache)

    display_name, polygon_wgs84 = geocode_area(place_name)
    area_km2, area_warning = validate_area_size(polygon_wgs84, max_area_km2=max_area_km2)
    graph = fetch_road_graph(polygon_wgs84, network_type=network_type)

    raw_crs = graph.graph.get("crs", CRS_FALLBACK_METRIC)
    crs_metric = CRS.from_user_input(raw_crs).to_string()
    polygon_projected = _project_geometry(polygon_wgs84, CRS_WGS84, crs_metric)

    raw_restaurants = fetch_restaurants(polygon_wgs84, include_cafes=include_cafes)
    restaurants_df = normalize_restaurant_data(raw_restaurants, polygon_wgs84)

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
    )