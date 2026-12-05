"""Layanan akuisisi, validasi, dan normalisasi data wilayah, jaringan jalan, dan POI OpenStreetMap."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

import geopandas as gpd
import networkx as nx
import osmnx as ox
import pandas as pd
import requests
from shapely import make_valid
from shapely.geometry import (
    GeometryCollection,
    MultiPolygon,
    Point,
    Polygon,
    box,
)
from shapely.geometry.base import BaseGeometry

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

# === Kolom Standar GeoDataFrame Restoran ===
RESTAURANT_COLUMNS: tuple[str, ...] = (
    "restaurant_id",
    "name",
    "amenity",
    "lat",
    "lon",
    "source",
    "osm_id",
    "cuisine",
    "addr_street",
    "opening_hours",
    "geometry",
)


# === Hierarki Error Spesifik OSM Service ===
class OSMServiceError(Exception):
    """Base exception untuk seluruh error pada layanan OpenStreetMap."""


class GeocodingError(OSMServiceError):
    """Error saat pencarian nama wilayah (Nominatim) gagal atau tidak ditemukan."""


class InvalidBoundaryError(OSMServiceError):
    """Error saat geometri batas wilayah kosong, bukan poligon, atau tidak valid."""


class AreaTooLargeError(OSMServiceError):
    """Error saat luas wilayah melebihi batas operasional yang aman."""


class OverpassTimeoutError(OSMServiceError):
    """Error saat request ke Overpass/Nominatim mengalami timeout atau rate limit."""


class EmptyRoadNetworkError(OSMServiceError):
    """Error saat jaringan jalan yang diunduh kosong atau tidak memiliki ruas valid."""


# === Struktur Data Kontrak ===
@dataclass(frozen=True)
class BoundaryArea:
    """Representasi batas wilayah operasional pada CRS geografis dan metrik."""

    query_name: str
    display_name: str
    source_type: Literal["place_name", "bbox"]
    geometry_wgs84: Polygon | MultiPolygon
    geometry_metric: Polygon | MultiPolygon
    crs_wgs84: str
    crs_metric: str
    bounds_wgs84: tuple[float, float, float, float]  # (min_lon, min_lat, max_lon, max_lat)
    area_km2: float
    fetched_at: str
    warning_message: str | None = None


@dataclass
class AreaMetadata:
    """Metadata ringkas status pengambilan data wilayah, jaringan jalan, dan POI."""

    area_name: str
    source_type: Literal["place_name", "bbox"]
    bounds_wgs84: tuple[float, float, float, float]
    area_km2: float
    crs_wgs84: str
    crs_metric: str
    fetched_at: str
    network_type: str
    node_count: int
    edge_count: int
    osm_poi_count: int
    manual_poi_count: int
    download_status: str
    notes: list[str] = field(default_factory=list)


# === Konfigurasi OSMnx ===
def configure_osmnx() -> None:
    """Mengonfigurasi OSMnx agar menggunakan cache lokal, rate limit, dan User-Agent bertanggung jawab."""
    ensure_directories()
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(CACHE_DIR)
    ox.settings.log_console = False

    if hasattr(ox.settings, "overpass_rate_limit"):
        ox.settings.overpass_rate_limit = True
    if hasattr(ox.settings, "requests_timeout"):
        ox.settings.requests_timeout = OSM_REQUEST_TIMEOUT_SEC
    elif hasattr(ox.settings, "timeout"):
        ox.settings.timeout = OSM_REQUEST_TIMEOUT_SEC

    if hasattr(ox.settings, "http_user_agent"):
        ox.settings.http_user_agent = OSM_USER_AGENT
    elif hasattr(ox.settings, "requests_kwargs"):
        headers = dict(ox.settings.requests_kwargs.get("headers", {}))
        headers["User-Agent"] = OSM_USER_AGENT
        ox.settings.requests_kwargs["headers"] = headers


def _utc_now_iso() -> str:
    """Mengembalikan timestamp UTC dalam format ISO-8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _is_timeout_or_rate_limit_error(exc: Exception) -> bool:
    """Mendeteksi apakah pengecualian disebabkan oleh timeout jaringan atau rate limit server."""
    if isinstance(exc, (requests.exceptions.Timeout, TimeoutError)):
        return True
    if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
        if exc.response.status_code in (429, 504):
            return True
    msg = str(exc).lower()
    keywords = ("timed out", "timeout", "429", "too many requests", "504", "rate limit")
    return any(word in msg for word in keywords)


def _extract_polygonal_geometry(geom: BaseGeometry) -> Polygon | MultiPolygon:
    """Memastikan geometri berupa Polygon atau MultiPolygon yang valid dan tidak kosong."""
    if geom is None or geom.is_empty:
        raise InvalidBoundaryError("Geometri batas wilayah kosong.")

    fixed_geom = geom if geom.is_valid else make_valid(geom)

    if isinstance(fixed_geom, (Polygon, MultiPolygon)):
        if fixed_geom.is_empty:
            raise InvalidBoundaryError("Geometri poligon batas wilayah kosong setelah validasi.")
        return fixed_geom

    if isinstance(fixed_geom, GeometryCollection):
        polygons: list[Polygon] = []
        for sub in fixed_geom.geoms:
            if isinstance(sub, Polygon) and not sub.is_empty:
                polygons.append(sub)
            elif isinstance(sub, MultiPolygon) and not sub.is_empty:
                polygons.extend(list(sub.geoms))
        if len(polygons) == 1:
            return polygons[0]
        if len(polygons) > 1:
            return MultiPolygon(polygons)

    raise InvalidBoundaryError(
        f"Hasil batas wilayah bertipe '{geom.geom_type}', bukan Polygon atau MultiPolygon. "
        "Gunakan nama wilayah administratif yang lebih spesifik atau masukkan Bounding Box manual."
    )


def validate_boundary(
    geometry_wgs84: BaseGeometry,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
    warning_area_km2: float = WARNING_AREA_KM2,
) -> tuple[Polygon | MultiPolygon, Polygon | MultiPolygon, str, float, str | None]:
    """Memvalidasi poligon batas wilayah pada EPSG:4326 dan menghitung luasnya pada CRS metrik lokal.

    Returns:
        Tuple berisi:
        - geometry_wgs84: Polygon/MultiPolygon valid pada EPSG:4326.
        - geometry_metric: Polygon/MultiPolygon terproyeksi pada CRS metrik.
        - crs_metric_str: String CRS metrik (UTM lokal atau fallback).
        - area_km2: Luas wilayah dalam kilometer persegi.
        - warning_message: Pesan peringatan jika luas mendekati batas, atau None.
    """
    poly_wgs84 = _extract_polygonal_geometry(geometry_wgs84)

    min_lon, min_lat, max_lon, max_lat = poly_wgs84.bounds
    if not (-180.0 <= min_lon < max_lon <= 180.0 and -90.0 <= min_lat < max_lat <= 90.0):
        raise InvalidBoundaryError(
            "Koordinat batas wilayah berada di luar rentang geografis WGS84 yang valid "
            "(longitude -180..180, latitude -90..90)."
        )

    gs_wgs84 = gpd.GeoSeries([poly_wgs84], crs=CRS_WGS84)
    try:
        utm_crs = gs_wgs84.estimate_utm_crs()
        crs_metric_str = utm_crs.to_string() if utm_crs is not None else CRS_FALLBACK_METRIC
    except Exception:
        crs_metric_str = CRS_FALLBACK_METRIC

    gs_metric = gs_wgs84.to_crs(crs_metric_str)
    poly_metric = _extract_polygonal_geometry(gs_metric.iloc[0])
    area_km2 = float(poly_metric.area) / 1_000_000.0

    if area_km2 <= 0.0:
        raise InvalidBoundaryError("Luas wilayah operasional tidak valid (<= 0 km²).")

    if area_km2 > max_area_km2:
        raise AreaTooLargeError(
            f"Luas wilayah ({area_km2:.2f} km²) melebihi batas aman maksimum "
            f"({max_area_km2:.1f} km²). Pilih kecamatan/kelurahan yang lebih kecil "
            "atau perkecil Bounding Box agar tidak memicu timeout Overpass API."
        )

    warning_msg: str | None = None
    if area_km2 > warning_area_km2:
        warning_msg = (
            f"Luas wilayah cukup besar ({area_km2:.2f} km²). Proses pengunduhan jaringan jalan "
            "dan pencarian rute alternatif mungkin memerlukan waktu lebih lama."
        )

    return poly_wgs84, poly_metric, crs_metric_str, area_km2, warning_msg


def geocode_area(
    place_query: str,
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
) -> BoundaryArea:
    """Melakukan geocoding nama wilayah melalui OSMnx/Nominatim dan memvalidasi poligonnya."""
    cleaned_query = place_query.strip()
    if not cleaned_query:
        raise GeocodingError("Nama wilayah tidak boleh kosong.")

    configure_osmnx()

    try:
        gdf = ox.geocode_to_gdf(cleaned_query)
    except Exception as exc:
        if _is_timeout_or_rate_limit_error(exc):
            raise OverpassTimeoutError(
                "Permintaan geocoding ke Nominatim mengalami timeout atau terkena batas request "
                "(rate limit). Tunggu beberapa saat lalu coba kembali, atau gunakan mode Bounding Box."
            ) from exc
        raise GeocodingError(
            f"Wilayah '{cleaned_query}' tidak ditemukan oleh geocoder OpenStreetMap. "
            "Periksa ejaan, tambahkan nama kota/negara, atau gunakan input Bounding Box manual."
        ) from exc

    if gdf is None or gdf.empty:
        raise GeocodingError(
            f"Geocoder tidak mengembalikan hasil untuk '{cleaned_query}'."
        )

    if gdf.crs is None:
        gdf = gdf.set_crs(CRS_WGS84)
    elif gdf.crs.to_string() != CRS_WGS84:
        gdf = gdf.to_crs(CRS_WGS84)

    raw_geom = gdf.geometry.iloc[0]
    display_name = (
        str(gdf["display_name"].iloc[0])
        if "display_name" in gdf.columns and pd.notna(gdf["display_name"].iloc[0])
        else cleaned_query
    )

    poly_wgs84, poly_metric, crs_metric, area_km2, warning_msg = validate_boundary(
        raw_geom,
        max_area_km2=max_area_km2,
    )

    return BoundaryArea(
        query_name=cleaned_query,
        display_name=display_name,
        source_type="place_name",
        geometry_wgs84=poly_wgs84,
        geometry_metric=poly_metric,
        crs_wgs84=CRS_WGS84,
        crs_metric=crs_metric,
        bounds_wgs84=tuple(float(v) for v in poly_wgs84.bounds),
        area_km2=area_km2,
        fetched_at=_utc_now_iso(),
        warning_message=warning_msg,
    )


def create_bbox_boundary(
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
    label: str = "Wilayah Bounding Box",
    max_area_km2: float = DEFAULT_MAX_AREA_KM2,
) -> BoundaryArea:
    """Membentuk objek BoundaryArea dari koordinat bounding box manual (EPSG:4326)."""
    if min_lat >= max_lat:
        raise InvalidBoundaryError("Nilai Latitude minimum harus lebih kecil dari Latitude maksimum.")
    if min_lon >= max_lon:
        raise InvalidBoundaryError("Nilai Longitude minimum harus lebih kecil dari Longitude maksimum.")

    bbox_poly = box(min_lon, min_lat, max_lon, max_lat)
    poly_wgs84, poly_metric, crs_metric, area_km2, warning_msg = validate_boundary(
        bbox_poly,
        max_area_km2=max_area_km2,
    )

    clean_label = label.strip() or "Wilayah Bounding Box"
    return BoundaryArea(
        query_name=clean_label,
        display_name=f"{clean_label} ({min_lat:.4f}, {min_lon:.4f} s/d {max_lat:.4f}, {max_lon:.4f})",
        source_type="bbox",
        geometry_wgs84=poly_wgs84,
        geometry_metric=poly_metric,
        crs_wgs84=CRS_WGS84,
        crs_metric=crs_metric,
        bounds_wgs84=tuple(float(v) for v in poly_wgs84.bounds),
        area_km2=area_km2,
        fetched_at=_utc_now_iso(),
        warning_message=warning_msg,
    )


def fetch_road_graph(
    boundary_polygon_wgs84: Polygon | MultiPolygon,
    network_type: str = DEFAULT_NETWORK_TYPE,
) -> nx.MultiDiGraph:
    """Mengunduh graf jaringan jalan berarah (MultiDiGraph) dari OSM berdasarkan poligon wilayah."""
    poly = _extract_polygonal_geometry(boundary_polygon_wgs84)
    configure_osmnx()

    try:
        graph = ox.graph_from_polygon(
            poly,
            network_type=network_type,
            simplify=True,
            retain_all=False,
            truncate_by_edge=True,
        )
    except Exception as exc:
        if _is_timeout_or_rate_limit_error(exc):
            raise OverpassTimeoutError(
                "Pengunduhan jaringan jalan dari Overpass API mengalami timeout atau rate limit. "
                "Coba perkecil wilayah operasional atau ulangi beberapa saat lagi."
            ) from exc
        if "no graph nodes" in str(exc).lower() or "empty" in str(exc).lower():
            raise EmptyRoadNetworkError(
                f"Tidak ditemukan jaringan jalan bertipe '{network_type}' di dalam batas wilayah yang dipilih."
            ) from exc
        raise OSMServiceError(f"Gagal mengunduh jaringan jalan dari OpenStreetMap: {exc}") from exc

    if graph is None or not isinstance(graph, nx.MultiDiGraph):
        raise EmptyRoadNetworkError("Graf yang dihasilkan bukan MultiDiGraph yang valid.")

    if graph.number_of_nodes() == 0 or graph.number_of_edges() == 0:
        raise EmptyRoadNetworkError(
            f"Jaringan jalan bertipe '{network_type}' kosong pada wilayah operasional yang dipilih."
        )

    if "crs" not in graph.graph:
        graph.graph["crs"] = CRS_WGS84

    return graph


def empty_restaurants_gdf() -> gpd.GeoDataFrame:
    """Membuat GeoDataFrame restoran kosong dengan skema kolom standar EPSG:4326."""
    df = pd.DataFrame(columns=list(RESTAURANT_COLUMNS))
    return gpd.GeoDataFrame(df, geometry="geometry", crs=CRS_WGS84)


def _extract_osm_id_series(gdf: gpd.GeoDataFrame) -> pd.Series:
    """Mengekstrak ID OSM unik dari MultiIndex (element_type, osmid) atau index standar OSMnx."""
    if isinstance(gdf.index, pd.MultiIndex):
        return pd.Series(
            [f"{elem}_{oid}" for elem, oid in gdf.index],
            index=gdf.index,
            dtype="object",
        )
    return pd.Series(
        [f"osm_{idx}" for idx in gdf.index],
        index=gdf.index,
        dtype="object",
    )


def _safe_str_value(val: Any) -> str:
    """Mengonversi nilai tag OSM (termasuk list/NaN) menjadi string bersih."""
    if val is None:
        return ""
    if isinstance(val, (list, tuple, set)):
        cleaned = [str(v).strip() for v in val if v is not None and str(v).strip()]
        return ", ".join(cleaned)
    if pd.isna(val):
        return ""
    return str(val).strip()


def normalize_restaurant_data(
    raw_gdf: gpd.GeoDataFrame | None,
    boundary_polygon_wgs84: Polygon | MultiPolygon,
    source: Literal["osm", "manual", "csv"] = "osm",
) -> gpd.GeoDataFrame:
    """Menormalisasi data POI restoran, memfilter dalam poligon wilayah, dan menghapus duplikat."""
    if raw_gdf is None or raw_gdf.empty:
        return empty_restaurants_gdf()

    poly = _extract_polygonal_geometry(boundary_polygon_wgs84)
    gdf = raw_gdf.copy()

    if gdf.crs is None:
        gdf = gdf.set_crs(CRS_WGS84)
    elif gdf.crs.to_string() != CRS_WGS84:
        gdf = gdf.to_crs(CRS_WGS84)

    gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
    if gdf.empty:
        return empty_restaurants_gdf()

    # Konversi geometri non-Point (Polygon/MultiPolygon gedung restoran) ke centroid pada CRS metrik
    non_point_mask = gdf.geometry.geom_type != "Point"
    if non_point_mask.any():
        try:
            utm_crs = gdf.estimate_utm_crs()
            metric_crs = utm_crs if utm_crs is not None else CRS_FALLBACK_METRIC
        except Exception:
            metric_crs = CRS_FALLBACK_METRIC
        centroids_wgs84 = (
            gdf.loc[non_point_mask, "geometry"]
            .to_crs(metric_crs)
            .centroid
            .to_crs(CRS_WGS84)
        )
        gdf.loc[non_point_mask, "geometry"] = centroids_wgs84

    # Pastikan seluruh POI berada di dalam atau pada batas poligon wilayah operasional
    inside_mask = gdf.geometry.apply(lambda pt: bool(poly.covers(pt)))
    gdf = gdf[inside_mask].copy()
    if gdf.empty:
        return empty_restaurants_gdf()

    osm_ids = (
        gdf["osm_id"].apply(_safe_str_value)
        if "osm_id" in gdf.columns
        else _extract_osm_id_series(gdf)
    )

    records: list[dict[str, Any]] = []
    for pos, (idx, row) in enumerate(gdf.iterrows()):
        pt: Point = row.geometry
        lon = float(pt.x)
        lat = float(pt.y)

        raw_name = _safe_str_value(row.get("name")) if "name" in gdf.columns else ""
        amenity = _safe_str_value(row.get("amenity")) if "amenity" in gdf.columns else "manual"
        if not amenity:
            amenity = "manual" if source == "manual" else "restaurant"

        osm_id_val = _safe_str_value(osm_ids.iloc[pos]) if source == "osm" else ""
        if "restaurant_id" in gdf.columns and _safe_str_value(row.get("restaurant_id")):
            rest_id = _safe_str_value(row.get("restaurant_id"))
        elif source == "osm" and osm_id_val:
            rest_id = f"osm_{osm_id_val}"
        else:
            rest_id = f"{source}_{pos + 1:03d}"

        display_name = raw_name if raw_name else f"Tanpa Nama ({amenity})"

        records.append(
            {
                "restaurant_id": rest_id,
                "name": display_name,
                "amenity": amenity,
                "lat": lat,
                "lon": lon,
                "source": source,
                "osm_id": osm_id_val or None,
                "cuisine": _safe_str_value(row.get("cuisine")) if "cuisine" in gdf.columns else "",
                "addr_street": (
                    _safe_str_value(row.get("addr:street"))
                    if "addr:street" in gdf.columns
                    else _safe_str_value(row.get("addr_street"))
                    if "addr_street" in gdf.columns
                    else ""
                ),
                "opening_hours": (
                    _safe_str_value(row.get("opening_hours"))
                    if "opening_hours" in gdf.columns
                    else ""
                ),
                "geometry": Point(lon, lat),
            }
        )

    normalized = gpd.GeoDataFrame(records, geometry="geometry", crs=CRS_WGS84)

    # Deduplikasi tahap 1: berdasarkan (source, osm_id) untuk data OSM
    if source == "osm":
        has_osm_id = normalized["osm_id"].notna() & (normalized["osm_id"] != "")
        with_id = normalized[has_osm_id].drop_duplicates(subset=["source", "osm_id"], keep="first")
        without_id = normalized[~has_osm_id]
        normalized = pd.concat([with_id, without_id], ignore_index=True)

    # Deduplikasi tahap 2: nama ter-normalisasi + koordinat identik (~1 meter presisi 5 desimal)
    normalized["_norm_name"] = normalized["name"].str.strip().str.lower()
    normalized["_lat_r"] = normalized["lat"].round(5)
    normalized["_lon_r"] = normalized["lon"].round(5)
    normalized = normalized.drop_duplicates(
        subset=["source", "_norm_name", "_lat_r", "_lon_r"],
        keep="first",
    ).drop(columns=["_norm_name", "_lat_r", "_lon_r"])

    normalized = normalized.sort_values(by=["name", "restaurant_id"]).reset_index(drop=True)
    return gpd.GeoDataFrame(normalized[list(RESTAURANT_COLUMNS)], geometry="geometry", crs=CRS_WGS84)


def fetch_restaurant_pois(
    boundary_polygon_wgs84: Polygon | MultiPolygon,
    include_cafes: bool = False,
) -> gpd.GeoDataFrame:
    """Mengambil POI restoran nyata dari OpenStreetMap di dalam poligon wilayah.

    Tidak membuat data fiktif jika OSM tidak memiliki POI pada wilayah tersebut;
    mengembalikan GeoDataFrame kosong agar UI dapat memberi peringatan dan menawarkan input manual.
    """
    poly = _extract_polygonal_geometry(boundary_polygon_wgs84)
    configure_osmnx()

    amenities = list(OSM_RESTAURANT_AMENITIES)
    if include_cafes:
        amenities.extend(OSM_OPTIONAL_AMENITIES)

    tags = {"amenity": amenities}

    try:
        raw_pois = ox.features_from_polygon(poly, tags=tags)
    except Exception as exc:
        if _is_timeout_or_rate_limit_error(exc):
            raise OverpassTimeoutError(
                "Pengambilan data POI restoran dari Overpass API mengalami timeout atau rate limit. "
                "Silakan coba lagi beberapa saat atau gunakan input restoran manual."
            ) from exc
        # OSMnx 2.x melempar InsufficientResponseError saat tidak ada fitur OSM di poligon
        if exc.__class__.__name__ == "InsufficientResponseError" or "no matching features" in str(exc).lower():
            return empty_restaurants_gdf()
        raise OSMServiceError(f"Gagal mengambil data POI restoran dari OpenStreetMap: {exc}") from exc

    return normalize_restaurant_data(raw_pois, poly, source="osm")


def create_manual_restaurant(
    name: str,
    lat: float,
    lon: float,
    boundary_polygon_wgs84: Polygon | MultiPolygon,
    amenity: str = "restaurant",
    cuisine: str = "",
    addr_street: str = "",
    existing_count: int = 0,
) -> dict[str, Any]:
    """Memvalidasi dan membentuk satu record restoran manual berlabel source='manual'."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Nama restoran manual tidak boleh kosong.")

    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError("Koordinat restoran berada di luar rentang WGS84 yang valid.")

    poly = _extract_polygonal_geometry(boundary_polygon_wgs84)
    pt = Point(float(lon), float(lat))
    if not poly.covers(pt):
        raise ValueError(
            "Koordinat restoran manual berada di luar batas wilayah operasional yang aktif. "
            "Masukkan koordinat yang berada di dalam poligon wilayah."
        )

    return {
        "restaurant_id": f"manual_{existing_count + 1:03d}",
        "name": clean_name,
        "amenity": amenity.strip() or "restaurant",
        "lat": float(lat),
        "lon": float(lon),
        "source": "manual",
        "osm_id": None,
        "cuisine": cuisine.strip(),
        "addr_street": addr_street.strip(),
        "opening_hours": "",
        "geometry": pt,
    }


def merge_restaurant_sources(
    osm_gdf: gpd.GeoDataFrame | None,
    manual_records: list[dict[str, Any]],
    boundary_polygon_wgs84: Polygon | MultiPolygon,
) -> gpd.GeoDataFrame:
    """Menggabungkan POI OSM dan restoran manual tanpa mencampur label sumbernya."""
    frames: list[gpd.GeoDataFrame] = []

    if osm_gdf is not None and not osm_gdf.empty:
        frames.append(osm_gdf[list(RESTAURANT_COLUMNS)].copy())

    if manual_records:
        raw_manual = gpd.GeoDataFrame(manual_records, geometry="geometry", crs=CRS_WGS84)
        clean_manual = normalize_restaurant_data(raw_manual, boundary_polygon_wgs84, source="manual")
        if not clean_manual.empty:
            frames.append(clean_manual)

    if not frames:
        return empty_restaurants_gdf()

    combined = pd.concat(frames, ignore_index=True)
    return gpd.GeoDataFrame(combined[list(RESTAURANT_COLUMNS)], geometry="geometry", crs=CRS_WGS84)