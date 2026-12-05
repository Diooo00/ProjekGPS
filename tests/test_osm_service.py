"""Pengujian unit offline berbasis fixture untuk modul src/osm_service.py."""

from __future__ import annotations

import geopandas as gpd
import networkx as nx
import pandas as pd
import pytest
import requests
from shapely.geometry import Point, Polygon, box

from src import osm_service
from src.config import CRS_WGS84
from src.osm_service import (
    AreaTooLargeError,
    EmptyRoadNetworkError,
    GeocodingError,
    InvalidBoundaryError,
    OverpassTimeoutError,
    create_bbox_boundary,
    create_manual_restaurant,
    fetch_restaurant_pois,
    fetch_road_graph,
    geocode_area,
    merge_restaurant_sources,
    normalize_restaurant_data,
    validate_boundary,
)


@pytest.fixture
def sample_polygon() -> Polygon:
    """Poligon kecil (~1.2 km x 1.2 km) di sekitar koordinat Yogyakarta pada EPSG:4326."""
    return box(110.365, -7.790, 110.376, -7.779)


@pytest.fixture
def sample_multidigraph() -> nx.MultiDiGraph:
    """Graf jalan sintetis berarah (MultiDiGraph) untuk uji fetch_road_graph tanpa API live."""
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    G.add_node(1, x=110.368, y=-7.785)
    G.add_node(2, x=110.372, y=-7.785)
    G.add_edge(1, 2, key=0, length=440.0, oneway=True, highway="residential")
    return G


def test_validate_boundary_valid_polygon(sample_polygon: Polygon) -> None:
    poly_wgs84, poly_metric, crs_metric, area_km2, warning = validate_boundary(sample_polygon)
    assert poly_wgs84.is_valid
    assert poly_metric.is_valid
    assert crs_metric != CRS_WGS84
    assert 0.5 < area_km2 < 5.0
    assert warning is None


def test_validate_boundary_rejects_point() -> None:
    with pytest.raises(InvalidBoundaryError):
        validate_boundary(Point(110.37, -7.78))


def test_validate_boundary_rejects_area_too_large() -> None:
    huge_polygon = box(110.0, -8.5, 111.0, -7.5)  # ~12.000 km²
    with pytest.raises(AreaTooLargeError):
        validate_boundary(huge_polygon, max_area_km2=50.0)


def test_create_bbox_boundary_valid_and_invalid() -> None:
    boundary = create_bbox_boundary(
        min_lat=-7.790,
        max_lat=-7.779,
        min_lon=110.365,
        max_lon=110.376,
        label="Area Uji",
    )
    assert boundary.source_type == "bbox"
    assert boundary.crs_wgs84 == CRS_WGS84
    assert boundary.area_km2 > 0.0

    with pytest.raises(InvalidBoundaryError):
        create_bbox_boundary(min_lat=-7.770, max_lat=-7.790, min_lon=110.365, max_lon=110.376)


def test_geocode_area_success_mocked(monkeypatch: pytest.MonkeyPatch, sample_polygon: Polygon) -> None:
    fake_gdf = gpd.GeoDataFrame(
        {"display_name": ["Kecamatan Uji, Indonesia"]},
        geometry=[sample_polygon],
        crs=CRS_WGS84,
    )
    monkeypatch.setattr(osm_service.ox, "geocode_to_gdf", lambda _q: fake_gdf)

    result = geocode_area("Kecamatan Uji")
    assert result.display_name == "Kecamatan Uji, Indonesia"
    assert result.source_type == "place_name"
    assert result.area_km2 > 0.0


def test_geocode_area_empty_and_timeout_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(GeocodingError):
        geocode_area("   ")

    def raise_timeout(_q: str) -> gpd.GeoDataFrame:
        raise requests.exceptions.ReadTimeout("Read timed out")

    monkeypatch.setattr(osm_service.ox, "geocode_to_gdf", raise_timeout)
    with pytest.raises(OverpassTimeoutError):
        geocode_area("Wilayah Timeout")


def test_fetch_road_graph_success_and_empty_mocked(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
    sample_multidigraph: nx.MultiDiGraph,
) -> None:
    monkeypatch.setattr(osm_service.ox, "graph_from_polygon", lambda *args, **kwargs: sample_multidigraph)
    G = fetch_road_graph(sample_polygon, network_type="drive")
    assert isinstance(G, nx.MultiDiGraph)
    assert G.number_of_nodes() == 2
    assert G.number_of_edges() == 1

    empty_G = nx.MultiDiGraph(crs=CRS_WGS84)
    monkeypatch.setattr(osm_service.ox, "graph_from_polygon", lambda *args, **kwargs: empty_G)
    with pytest.raises(EmptyRoadNetworkError):
        fetch_road_graph(sample_polygon, network_type="drive")


def test_normalize_restaurant_data_filters_outside_converts_polygon_and_deduplicates(
    sample_polygon: Polygon,
) -> None:
    idx = pd.MultiIndex.from_tuples(
        [
            ("node", 101),
            ("node", 101),  # Duplikat osm_id yang sama
            ("way", 202),   # Poligon gedung restoran di dalam wilayah
            ("node", 303),  # Titik di luar wilayah (harus dibuang)
            ("node", 404),  # Nama + koordinat sama persis dengan node 101 (harus terdeduplikasi)
        ],
        names=["element", "id"],
    )
    building_poly = box(110.369, -7.786, 110.370, -7.785)
    raw = gpd.GeoDataFrame(
        {
            "name": ["Warung A", "Warung A", "Resto Gedung B", "Resto Luar", "warung a"],
            "amenity": ["restaurant", "restaurant", "fast_food", "restaurant", "restaurant"],
            "cuisine": ["indonesian", "indonesian", "burger", "noodle", "indonesian"],
        },
        geometry=[
            Point(110.36800, -7.78400),
            Point(110.36800, -7.78400),
            building_poly,
            Point(110.50000, -7.90000),
            Point(110.36800, -7.78400),
        ],
        index=idx,
        crs=CRS_WGS84,
    )

    cleaned = normalize_restaurant_data(raw, sample_polygon, source="osm")
    assert len(cleaned) == 2
    assert set(cleaned["name"].tolist()) == {"Warung A", "Resto Gedung B"}
    assert all(cleaned.geometry.geom_type == "Point")
    assert all(cleaned["source"] == "osm")


def test_fetch_restaurant_pois_empty_returns_empty_gdf_without_fake_data(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
) -> None:
    class InsufficientResponseError(Exception):
        pass

    def raise_no_features(*_args, **_kwargs):
        raise InsufficientResponseError("No matching features")

    monkeypatch.setattr(osm_service.ox, "features_from_polygon", raise_no_features)
    result = fetch_restaurant_pois(sample_polygon, include_cafes=False)
    assert isinstance(result, gpd.GeoDataFrame)
    assert result.empty


def test_manual_restaurant_and_merge_preserves_source_labels(sample_polygon: Polygon) -> None:
    # Di luar poligon harus ditolak
    with pytest.raises(ValueError):
        create_manual_restaurant(
            name="Warung Luar",
            lat=-7.900,
            lon=110.500,
            boundary_polygon_wgs84=sample_polygon,
        )

    manual_rec = create_manual_restaurant(
        name="Ayam Bakar Manual",
        lat=-7.784,
        lon=110.370,
        boundary_polygon_wgs84=sample_polygon,
        amenity="restaurant",
    )
    assert manual_rec["source"] == "manual"

    osm_gdf = gpd.GeoDataFrame(
        {
            "restaurant_id": ["osm_node_1"],
            "name": ["Resto OSM"],
            "amenity": ["fast_food"],
            "lat": [-7.785],
            "lon": [110.371],
            "source": ["osm"],
            "osm_id": ["node_1"],
            "cuisine": ["chicken"],
            "addr_street": ["Jl. Contoh"],
            "opening_hours": [""],
        },
        geometry=[Point(110.371, -7.785)],
        crs=CRS_WGS84,
    )

    merged = merge_restaurant_sources(osm_gdf, [manual_rec], sample_polygon)
    assert len(merged) == 2
    assert set(merged["source"].tolist()) == {"osm", "manual"}