"""Unit test offline berbasis graf sintetis NetworkX untuk modul src/graph_builder.py."""

from __future__ import annotations

import math

import networkx as nx
import pytest
from pyproj import CRS
from shapely.geometry import LineString

from src.config import CRS_WGS84
from src.graph_builder import (
    EmptyGraphError,
    InvalidGraphTypeError,
    InvalidNodeCoordinatesError,
    check_reachability,
    get_graph_summary,
    prepare_road_graph,
    project_road_graph,
    validate_road_graph,
)


@pytest.fixture
def oneway_graph() -> nx.MultiDiGraph:
    """Graf sintetis dengan jalur satu arah: 1 -> 2 -> 3 (tidak bisa kembali ke 1)."""
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    G.add_node(1, x=110.3650, y=-7.7850)
    G.add_node(2, x=110.3680, y=-7.7850)
    G.add_node(3, x=110.3710, y=-7.7850)
    G.add_edge(1, 2, key=0, length=330.0, oneway=True, highway="primary", name="Jl. Satu Arah", maxspeed="50", osmid=101)
    G.add_edge(2, 3, key=0, length=330.0, oneway=True, highway="primary", name="Jl. Satu Arah", maxspeed="50", osmid=102)
    return G


@pytest.fixture
def twoway_graph() -> nx.MultiDiGraph:
    """Graf sintetis dua arah (sepasang edge berlawanan arah) pada EPSG:4326."""
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    G.add_node(1, x=110.3650, y=-7.7850)
    G.add_node(2, x=110.3680, y=-7.7850)
    G.add_edge(1, 2, key=0, length=331.0, oneway=False, highway="residential", name="Jl. Dua Arah", osmid=201)
    G.add_edge(2, 1, key=0, length=331.0, oneway=False, highway="residential", name="Jl. Dua Arah", osmid=201)
    return G


@pytest.fixture
def disconnected_graph() -> nx.MultiDiGraph:
    """Graf sintetis dengan dua komponen terpisah: {1, 2} dan {3, 4}."""
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    G.add_node(1, x=110.3650, y=-7.7850)
    G.add_node(2, x=110.3670, y=-7.7850)
    G.add_node(3, x=110.3800, y=-7.7900)
    G.add_node(4, x=110.3820, y=-7.7900)
    G.add_edge(1, 2, key=0, length=220.0, oneway=False)
    G.add_edge(2, 1, key=0, length=220.0, oneway=False)
    G.add_edge(3, 4, key=0, length=220.0, oneway=True)
    return G


def test_oneway_edges_preserved_and_reachability(oneway_graph: nx.MultiDiGraph) -> None:
    prepared = prepare_road_graph(oneway_graph)

    assert isinstance(prepared, nx.MultiDiGraph)
    assert prepared.has_edge(1, 2)
    assert not prepared.has_edge(2, 1)
    assert prepared.edges[1, 2, 0]["highway"] == "primary"
    assert prepared.edges[1, 2, 0]["name"] == "Jl. Satu Arah"
    assert prepared.edges[1, 2, 0]["maxspeed"] == "50"
    assert prepared.edges[1, 2, 0]["osmid"] == 101

    forward = check_reachability(prepared, 1, 3)
    assert forward.reachable is True
    assert forward.hop_count == 2

    backward = check_reachability(prepared, 3, 1)
    assert backward.reachable is False
    assert backward.hop_count is None
    assert "satu arah" in backward.reason.lower()


def test_twoway_edges_bidirectional_reachability(twoway_graph: nx.MultiDiGraph) -> None:
    prepared = prepare_road_graph(twoway_graph)

    ab = check_reachability(prepared, 1, 2)
    ba = check_reachability(prepared, 2, 1)
    assert ab.reachable is True and ab.hop_count == 1
    assert ba.reachable is True and ba.hop_count == 1

    summary = get_graph_summary(prepared)
    assert summary.node_count == 2
    assert summary.edge_count == 2
    assert summary.weakly_connected_components == 1
    assert summary.strongly_connected_components == 1
    assert summary.oneway_edge_count == 0


def test_empty_graph_handling() -> None:
    empty_G = nx.MultiDiGraph(crs=CRS_WGS84)

    validation = validate_road_graph(empty_G)
    assert validation.is_valid is False
    assert len(validation.errors) >= 1

    summary = get_graph_summary(empty_G)
    assert summary.node_count == 0
    assert summary.edge_count == 0
    assert summary.bounds is None
    assert summary.total_length_m == 0.0

    reach = check_reachability(empty_G, 1, 2)
    assert reach.reachable is False

    with pytest.raises(EmptyGraphError):
        prepare_road_graph(empty_G)

    with pytest.raises(EmptyGraphError):
        project_road_graph(empty_G)


def test_rejects_undirected_graph() -> None:
    undirected = nx.Graph()
    undirected.add_edge(1, 2, length=100.0)

    validation = validate_road_graph(undirected)  # type: ignore[arg-type]
    assert validation.is_valid is False

    with pytest.raises(InvalidGraphTypeError):
        prepare_road_graph(undirected)  # type: ignore[arg-type]


def test_disconnected_components_detection_and_optional_filtering(
    disconnected_graph: nx.MultiDiGraph,
) -> None:
    prepared = prepare_road_graph(disconnected_graph, keep_largest_wcc=False)
    summary = get_graph_summary(prepared)
    assert summary.weakly_connected_components == 2
    assert summary.strongly_connected_components == 3  # {1,2}, {3}, {4}

    validation = validate_road_graph(prepared)
    assert validation.is_valid is True
    assert validation.weakly_connected_components == 2
    assert any("komponen terpisah" in w.lower() for w in validation.warnings)

    reach = check_reachability(prepared, 1, 4)
    assert reach.reachable is False
    assert "terpisah" in reach.reason.lower()

    # Uji opsi keep_largest_wcc=True
    filtered = prepare_road_graph(disconnected_graph, keep_largest_wcc=True)
    assert nx.number_weakly_connected_components(filtered) == 1


def test_missing_and_invalid_edge_lengths_recomputed_safely() -> None:
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    G.add_node(1, x=110.3650, y=-7.7850)
    G.add_node(2, x=110.3680, y=-7.7850)
    G.add_node(3, x=110.3710, y=-7.7850)
    G.add_node(4, x=110.3710, y=-7.7850)  # Koordinat identik dengan node 3 -> panjang 0

    # Edge tanpa length (harus dihitung geodesic ~331 m)
    G.add_edge(1, 2, key=0, highway="residential")
    # Edge dengan length negatif & geometri belok (harus dihitung dari geometry > jarak lurus)
    curved = LineString([(110.3680, -7.7850), (110.3695, -7.7840), (110.3710, -7.7850)])
    G.add_edge(2, 3, key=0, length=-50.0, geometry=curved)
    # Edge panjang 0 (koordinat identik) -> dibuang saat drop_zero_length_edges=True
    G.add_edge(3, 4, key=0, length=float("nan"))

    # Pastikan sebelum diproses, validasi mendeteksi invalid length
    pre_val = validate_road_graph(G)
    assert pre_val.is_valid is False
    assert len(pre_val.invalid_length_edges) == 3

    prepared = prepare_road_graph(G, drop_zero_length_edges=True)
    post_val = validate_road_graph(prepared)
    assert post_val.is_valid is True

    len_12 = prepared.edges[1, 2, 0]["length"]
    len_23 = prepared.edges[2, 3, 0]["length"]
    assert 300.0 < len_12 < 360.0
    assert len_23 > len_12  # Jalur berbelok lebih panjang dari garis lurus
    assert not prepared.has_edge(3, 4)

    # Pastikan graf asli (cache) tidak ikut berubah
    assert "length" not in G.edges[1, 2, 0]
    assert G.edges[2, 3, 0]["length"] == -50.0


def test_missing_node_coordinates_handling() -> None:
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    G.add_node(1, x=110.3650, y=-7.7850)
    G.add_node(2, x=110.3680, y=-7.7850)
    G.add_node(3)  # Tanpa x, y
    G.add_edge(1, 2, key=0, length=330.0)
    G.add_edge(2, 3, key=0, length=100.0)

    with pytest.raises(InvalidNodeCoordinatesError):
        prepare_road_graph(G, drop_nodes_without_coords=False)

    cleaned = prepare_road_graph(G, drop_nodes_without_coords=True)
    assert 3 not in cleaned
    assert cleaned.number_of_nodes() == 2
    assert cleaned.number_of_edges() == 1


def test_project_road_graph_to_metric_crs_without_mutating_source(
    oneway_graph: nx.MultiDiGraph,
) -> None:
    orig_x = oneway_graph.nodes[1]["x"]
    orig_y = oneway_graph.nodes[1]["y"]

    projected = project_road_graph(oneway_graph)
    proj_crs = CRS.from_user_input(projected.graph["crs"])

    assert proj_crs.is_projected is True
    assert isinstance(projected, nx.MultiDiGraph)
    assert projected.has_edge(1, 2) and not projected.has_edge(2, 1)

    # Koordinat proyeksi dalam meter (bukan derajat lon/lat lagi)
    assert not math.isclose(projected.nodes[1]["x"], orig_x)
    assert not math.isclose(projected.nodes[1]["y"], orig_y)

    # Graf sumber tetap WGS84 dan tidak berubah
    assert oneway_graph.graph["crs"] == CRS_WGS84
    assert oneway_graph.nodes[1]["x"] == orig_x
    assert oneway_graph.nodes[1]["y"] == orig_y