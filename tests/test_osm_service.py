"""Pengujian unit offline untuk modul src.osm_service."""

from __future__ import annotations

import math

import geopandas as gpd
import networkx as nx
import pandas as pd
import pytest
import requests
from shapely.geometry import Point, Polygon, box

from src import osm_service
from src.config import CRS_WGS84, DEFAULT_MAX_AREA_KM2, WARNING_AREA_KM2
from src.osm_service import (
    AreaNotFoundError,
    AreaTooLargeError,
    EmptyGraphError,
    OSMConnectionError,
    fetch_restaurants,
    fetch_road_graph,
    geocode_area,
    load_operational_area,
    normalize_restaurant_data,
    validate_area_size,
)


@pytest.fixture
def sample_polygon() -> Polygon:
    """Poligon kecil (~1.2 km x 1.2 km) di sekitar koordinat Yogyakarta."""
    return box(110.365, -7.790, 110.376, -7.779)


def _build_disconnected_graph() -> nx.MultiDiGraph:
    graph = nx.MultiDiGraph(crs="EPSG:3857")
    for node, x, y in (
        (1, 0.0, 0.0),
        (2, 10.0, 0.0),
        (3, 20.0, 0.0),
        (4, 100.0, 0.0),
        (5, 110.0, 0.0),
    ):
        graph.add_node(node, x=x, y=y)
    graph.add_edge(1, 2, key=0, length=10.0)
    graph.add_edge(2, 3, key=0, length=10.0)
    graph.add_edge(4, 5, key=0, length=10.0)
    return graph


def test_validate_area_size_returns_area_and_warning(sample_polygon: Polygon) -> None:
    area_km2, warning = validate_area_size(sample_polygon)
    assert 0.5 < area_km2 < 5.0
    assert warning is None


@pytest.mark.parametrize("area_km2", [1.0, 25.0])
def test_validate_area_size_at_or_below_warning_threshold_has_no_warning(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
    area_km2: float,
) -> None:
    monkeypatch.setattr(osm_service, "_calculate_polygon_area_km2", lambda _polygon: area_km2)
    result_area, warning = validate_area_size(sample_polygon)
    assert result_area == area_km2
    assert warning is None


@pytest.mark.parametrize("area_km2", [25.01, 50.0])
def test_validate_area_size_warns_above_warning_through_maximum(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
    area_km2: float,
) -> None:
    monkeypatch.setattr(osm_service, "_calculate_polygon_area_km2", lambda _polygon: area_km2)
    result_area, warning = validate_area_size(sample_polygon)
    assert result_area == area_km2
    assert warning is not None


def test_validate_area_size_rejects_area_above_maximum(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
) -> None:
    monkeypatch.setattr(osm_service, "_calculate_polygon_area_km2", lambda _polygon: 50.01)
    with pytest.raises(AreaTooLargeError):
        validate_area_size(sample_polygon)


@pytest.mark.parametrize("max_area_km2", [float("nan"), float("inf"), 0, -1, None])
def test_validate_area_size_rejects_invalid_maximum(
    sample_polygon: Polygon,
    max_area_km2: object,
) -> None:
    with pytest.raises(ValueError, match="max_area_km2"):
        validate_area_size(sample_polygon, max_area_km2=max_area_km2)


def test_configured_area_thresholds() -> None:
    assert DEFAULT_MAX_AREA_KM2 == 50.0
    assert WARNING_AREA_KM2 == 25.0


def test_validate_area_size_rejects_zero_area_polygon() -> None:
    with pytest.raises(AreaNotFoundError):
        validate_area_size(Polygon())


def test_geocode_area_success_mocked(monkeypatch: pytest.MonkeyPatch, sample_polygon: Polygon) -> None:
    fake_gdf = gpd.GeoDataFrame(
        {"display_name": ["Kecamatan Uji, Indonesia"]},
        geometry=[sample_polygon],
        crs=CRS_WGS84,
    )
    monkeypatch.setattr(osm_service.ox, "geocode_to_gdf", lambda _query: fake_gdf)

    display_name, polygon = geocode_area("Kecamatan Uji")
    assert display_name == "Kecamatan Uji, Indonesia"
    assert polygon.equals(sample_polygon)


def test_geocode_area_empty_and_timeout_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(AreaNotFoundError):
        geocode_area("   ")

    def raise_timeout(_query: str) -> gpd.GeoDataFrame:
        raise requests.exceptions.ReadTimeout("Read timed out")

    monkeypatch.setattr(osm_service.ox, "geocode_to_gdf", raise_timeout)
    with pytest.raises(OSMConnectionError):
        geocode_area("Wilayah Timeout")


def test_fetch_road_graph_preserves_disconnected_components(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
) -> None:
    raw_graph = _build_disconnected_graph()
    graph_request: dict[str, object] = {}

    def graph_from_polygon(_polygon: Polygon, **kwargs: object) -> nx.MultiDiGraph:
        graph_request.update(kwargs)
        return raw_graph

    monkeypatch.setattr(osm_service.ox, "graph_from_polygon", graph_from_polygon)
    monkeypatch.setattr(osm_service.ox, "project_graph", lambda graph: graph)

    projected = fetch_road_graph(sample_polygon, network_type="drive")
    assert isinstance(projected, nx.MultiDiGraph)
    assert graph_request["retain_all"] is True
    assert projected.number_of_nodes() == 5
    assert projected.number_of_edges() == 3
    assert projected.graph["component_count"] == 2
    assert projected.graph["largest_component_node_count"] == 3


def test_fetch_road_graph_empty_raises_error(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
) -> None:
    monkeypatch.setattr(
        osm_service.ox,
        "graph_from_polygon",
        lambda *_args, **_kwargs: nx.MultiDiGraph(crs=CRS_WGS84),
    )
    with pytest.raises(EmptyGraphError):
        fetch_road_graph(sample_polygon)


def test_normalize_restaurant_data_filters_and_deduplicates(sample_polygon: Polygon) -> None:
    index = pd.MultiIndex.from_tuples(
        [("node", 101), ("way", 202), ("node", 303), ("node", 404)],
        names=["element", "id"],
    )
    raw = gpd.GeoDataFrame(
        {
            "name": ["Warung A", "Resto Gedung B", "Resto Luar", "warung a"],
            "amenity": ["restaurant", "fast_food", "restaurant", "restaurant"],
        },
        geometry=[
            Point(110.368, -7.784),
            box(110.369, -7.786, 110.370, -7.785),
            Point(110.500, -7.900),
            Point(110.368, -7.784),
        ],
        index=index,
        crs=CRS_WGS84,
    )

    cleaned = normalize_restaurant_data(raw, sample_polygon)
    assert len(cleaned) == 2
    assert set(cleaned["name"]) == {"Warung A", "Resto Gedung B"}
    assert cleaned["source"].tolist() == ["osm", "osm"]
    assert all(geom.geom_type == "Point" for geom in cleaned["geometry"])


def test_fetch_restaurants_empty_returns_empty_geodataframe(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
) -> None:
    def raise_no_features(*_args: object, **_kwargs: object) -> None:
        raise ValueError("No matching features")

    monkeypatch.setattr(osm_service.ox, "features_from_polygon", raise_no_features)
    result = fetch_restaurants(sample_polygon)
    assert isinstance(result, gpd.GeoDataFrame)
    assert result.empty


def test_load_operational_area_returns_area_data_offline(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
) -> None:
    graph = nx.MultiDiGraph(crs="EPSG:3857")
    graph.add_node(1, x=0.0, y=0.0)
    graph.add_node(2, x=1.0, y=0.0)
    graph.add_edge(1, 2, length=1.0)
    empty_restaurants = gpd.GeoDataFrame(
        columns=["name", "amenity", "geometry"],
        geometry="geometry",
        crs=CRS_WGS84,
    )
    monkeypatch.setattr(osm_service, "configure_osmnx", lambda **_kwargs: None)
    monkeypatch.setattr(
        osm_service,
        "geocode_location_flexible",
        lambda *_args, **_kwargs: ("Area Uji", sample_polygon, "place_name", None),
    )
    monkeypatch.setattr(osm_service, "_calculate_polygon_area_km2", lambda _polygon: 2.0)
    monkeypatch.setattr(osm_service, "fetch_road_graph", lambda *_args, **_kwargs: graph)
    monkeypatch.setattr(osm_service, "fetch_restaurants", lambda *_args, **_kwargs: empty_restaurants)

    area = load_operational_area("Area Uji")
    assert area.place_name == "Area Uji"
    assert area.display_name == "Area Uji"
    assert area.area_km2 == 2.0
    assert area.node_count == 2
    assert area.edge_count == 1
    assert area.restaurant_count == 0


def test_load_operational_area_validates_area_before_downloads(
    monkeypatch: pytest.MonkeyPatch,
    sample_polygon: Polygon,
) -> None:
    downloaded: list[str] = []
    monkeypatch.setattr(osm_service, "configure_osmnx", lambda **_kwargs: None)
    monkeypatch.setattr(
        osm_service,
        "geocode_location_flexible",
        lambda *_args, **_kwargs: ("Area Uji", sample_polygon, "place_name", None),
    )
    monkeypatch.setattr(osm_service, "_calculate_polygon_area_km2", lambda _polygon: 50.01)
    monkeypatch.setattr(
        osm_service,
        "fetch_road_graph",
        lambda *_args, **_kwargs: downloaded.append("graph"),
    )
    monkeypatch.setattr(
        osm_service,
        "fetch_restaurants",
        lambda *_args, **_kwargs: downloaded.append("restaurants"),
    )
    with pytest.raises(AreaTooLargeError):
        load_operational_area("Area Uji")
    assert downloaded == []


def test_load_operational_area_rejects_invalid_maximum_before_geocoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    geocoded: list[bool] = []
    monkeypatch.setattr(
        osm_service,
        "geocode_location_flexible",
        lambda *_args, **_kwargs: geocoded.append(True),
    )
    with pytest.raises(ValueError, match="max_area_km2"):
        load_operational_area("Area Uji", max_area_km2=math.inf)
    assert geocoded == []
