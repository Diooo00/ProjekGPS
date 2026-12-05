import math
import networkx as nx
import pytest

from src.route_engine import (
    InvalidGraphError,
    NodeNotFoundError,
    RouteNotFoundError,
    build_routing_digraph,
    calculate_alternative_routes,
    calculate_edge_overlap,
    calculate_route_distance,
    calculate_routes,
    calculate_shortest_route,
    validate_route,
)


def _create_base_multi_digraph() -> nx.MultiDiGraph:
    """Membuat graf sintetis MultiDiGraph dengan 3 jalur dari A ke C:
    - Utama: A -> B -> C (220 m, dengan multi-edge pada A -> B)
    - Alternatif 1: A -> D -> C (260 m)
    - Alternatif 2: A -> E -> C (285 m)
    """
    G = nx.MultiDiGraph()
    G.add_node("A", x=0.0, y=0.0)
    G.add_node("B", x=100.0, y=0.0)
    G.add_node("C", x=200.0, y=0.0)
    G.add_node("D", x=100.0, y=80.0)
    G.add_node("E", x=100.0, y=-90.0)

    # Multi-edge antara A dan B dengan length dan geometry berbeda
    G.add_edge(
        "A", "B", key=0, length=120.0,
        geometry=[(0.0, 0.0), (50.0, 10.0), (100.0, 0.0)],
    )
    G.add_edge(
        "A", "B", key=1, length=250.0,
        geometry=[(0.0, 0.0), (50.0, 60.0), (100.0, 0.0)],
    )
    G.add_edge("B", "C", key=0, length=100.0, geometry=[(100.0, 0.0), (200.0, 0.0)])

    # Jalur alternatif 1: A -> D -> C (260 m)
    G.add_edge("A", "D", key=0, length=130.0, geometry=[(0.0, 0.0), (100.0, 80.0)])
    G.add_edge("D", "C", key=0, length=130.0, geometry=[(100.0, 80.0), (200.0, 0.0)])

    # Jalur alternatif 2: A -> E -> C (285 m)
    G.add_edge("A", "E", key=0, length=140.0, geometry=[(0.0, 0.0), (100.0, -90.0)])
    G.add_edge("E", "C", key=0, length=145.0, geometry=[(100.0, -90.0), (200.0, 0.0)])

    return G


def test_1_primary_route_shorter_than_alternatives():
    """Skenario 1: Rute utama lebih pendek daripada rute alternatif."""
    G = _create_base_multi_digraph()
    routes = calculate_routes(G, "A", "C", max_alternatives=2, max_detour_ratio=1.5)

    assert len(routes) >= 2
    primary = routes[0]
    assert primary.route_type == "utama"
    assert primary.is_valid is True

    for alt in routes[1:]:
        assert alt.route_type == "alternatif"
        assert primary.total_distance_m < alt.total_distance_m
        assert alt.detour_distance_m > 0.0
        assert alt.detour_percentage > 0.0


def test_2_two_distinct_alternative_routes():
    """Skenario 2: Terdapat dua jalur alternatif yang berbeda."""
    G = _create_base_multi_digraph()
    routes = calculate_routes(
        G, "A", "C",
        max_alternatives=2,
        max_overlap_ratio=0.5,
        max_detour_ratio=1.5,
    )

    assert len(routes) == 3
    primary, alt1, alt2 = routes

    assert primary.node_path == ["A", "B", "C"]
    assert alt1.node_path == ["A", "D", "C"]
    assert alt2.node_path == ["A", "E", "C"]
    assert alt1.edge_path != alt2.edge_path
    assert alt1.edge_overlap_ratio == 0.0
    assert alt2.edge_overlap_ratio == 0.0


def test_3_one_way_edge_no_reverse_route():
    """Skenario 3: Edge satu arah, rute balik tidak boleh ditemukan jika tidak tersedia."""
    G = nx.MultiDiGraph()
    G.add_node("X", x=0.0, y=0.0)
    G.add_node("Y", x=50.0, y=0.0)
    G.add_node("Z", x=100.0, y=0.0)
    G.add_edge("X", "Y", key=0, length=50.0)
    G.add_edge("Y", "Z", key=0, length=50.0)

    forward = calculate_shortest_route(G, "X", "Z")
    assert forward.node_path == ["X", "Y", "Z"]

    # Arah balik Z -> X tidak tersedia dan tidak boleh fallback ke garis lurus
    with pytest.raises(RouteNotFoundError):
        calculate_shortest_route(G, "Z", "X")


def test_4_dead_end_handling():
    """Skenario 4: Graf memiliki jalan buntu (dead end)."""
    G = nx.MultiDiGraph()
    G.add_node("A", x=0.0, y=0.0)
    G.add_node("B", x=50.0, y=0.0)
    G.add_node("C", x=100.0, y=0.0)
    G.add_node("DEAD", x=50.0, y=50.0)

    G.add_edge("A", "B", key=0, length=50.0)
    G.add_edge("B", "C", key=0, length=50.0)
    G.add_edge("B", "DEAD", key=0, length=40.0)  # Jalan buntu tanpa edge keluar

    # Rute A -> C tetap ditemukan tanpa terganggu jalan buntu
    route = calculate_shortest_route(G, "A", "C")
    assert route.node_path == ["A", "B", "C"]
    assert route.total_distance_m == 100.0

    # Dari jalan buntu ke C tidak memiliki path keluar
    with pytest.raises(RouteNotFoundError):
        calculate_shortest_route(G, "DEAD", "C")


def test_5_no_path_disconnected_graph():
    """Skenario 5: Tidak ada path antara dua komponen terpisah."""
    G = nx.MultiDiGraph()
    G.add_node("A", x=0.0, y=0.0)
    G.add_node("B", x=10.0, y=0.0)
    G.add_node("C", x=100.0, y=0.0)
    G.add_node("D", x=110.0, y=0.0)

    G.add_edge("A", "B", key=0, length=10.0)
    G.add_edge("C", "D", key=0, length=10.0)

    with pytest.raises(RouteNotFoundError):
        calculate_shortest_route(G, "A", "D")


def test_6_multi_edge_selects_shortest_and_preserves_key_geometry():
    """Skenario 6: Multi-edge antara dua node memilih length minimum & geometry yang sesuai."""
    G = nx.MultiDiGraph()
    G.add_node("A", x=0.0, y=0.0)
    G.add_node("B", x=100.0, y=0.0)

    # Key 0 lebih panjang, Key 1 lebih pendek
    G.add_edge("A", "B", key=0, length=300.0, geometry=[(0.0, 0.0), (50.0, 99.0), (100.0, 0.0)])
    G.add_edge("A", "B", key=1, length=110.0, geometry=[(0.0, 0.0), (50.0, 5.0), (100.0, 0.0)])
    G.add_edge("A", "B", key=2, length=180.0, geometry=[(0.0, 0.0), (50.0, -30.0), (100.0, 0.0)])

    digraph = build_routing_digraph(G)
    assert digraph["A"]["B"]["length"] == 110.0
    assert digraph["A"]["B"]["original_key"] == 1

    route = calculate_shortest_route(G, "A", "B", routing_digraph=digraph)
    assert route.edge_path == [("A", "B", 1)]
    assert route.total_distance_m == 110.0
    assert route.geometry == [(0.0, 0.0), (50.0, 5.0), (100.0, 0.0)]


def test_7_similar_alternative_rejected_by_overlap_threshold():
    """Skenario 7: Alternatif yang terlalu mirip dengan rute utama ditolak."""
    G = nx.MultiDiGraph()
    for node, coords in [
        ("A", (0.0, 0.0)),
        ("B", (500.0, 0.0)),
        ("C", (550.0, 0.0)),
        ("D", (550.0, 20.0)),
        ("E", (600.0, 0.0)),
    ]:
        G.add_node(node, x=coords[0], y=coords[1])

    # Segmen utama bersama sangat panjang (500 m)
    G.add_edge("A", "B", key=0, length=500.0)
    # Cabang pendek di ujung: B -> C -> E (100 m) vs B -> D -> E (120 m)
    G.add_edge("B", "C", key=0, length=50.0)
    G.add_edge("C", "E", key=0, length=50.0)
    G.add_edge("B", "D", key=0, length=60.0)
    G.add_edge("D", "E", key=0, length=60.0)

    # Overlap berbasis panjang = 500 / 620 = ~0.806 > 0.7 -> harus ditolak
    primary = calculate_shortest_route(G, "A", "E")
    alts_strict = calculate_alternative_routes(
        G, "A", "E",
        primary_route=primary,
        max_overlap_ratio=0.7,
        max_detour_ratio=1.5,
    )
    assert alts_strict == []

    # Jika threshold dilonggarkan ke 0.85, alternatif diterima
    alts_relaxed = calculate_alternative_routes(
        G, "A", "E",
        primary_route=primary,
        max_overlap_ratio=0.85,
        max_detour_ratio=1.5,
    )
    assert len(alts_relaxed) == 1
    assert alts_relaxed[0].node_path == ["A", "B", "D", "E"]


def test_8_distance_equals_sum_of_edge_lengths_not_straight_line():
    """Skenario 8: Jarak total harus sama dengan jumlah bobot edge, bukan garis lurus."""
    G = nx.MultiDiGraph()
    # Jarak garis lurus (Euclidean) A(0,0) ke C(100,0) adalah 100 m,
    # tetapi jalan berbelok dengan panjang edge 125.5 m + 134.25 m = 259.75 m.
    G.add_node("A", x=0.0, y=0.0)
    G.add_node("B", x=50.0, y=80.0)
    G.add_node("C", x=100.0, y=0.0)

    G.add_edge("A", "B", key=0, length=125.5)
    G.add_edge("B", "C", key=0, length=134.25)

    route = calculate_shortest_route(G, "A", "C")
    expected_sum = 125.5 + 134.25
    straight_line = math.hypot(100.0 - 0.0, 0.0 - 0.0)

    assert route.total_distance_m == pytest.approx(expected_sum)
    assert route.total_distance_km == pytest.approx(expected_sum / 1000.0)
    assert route.total_distance_m != pytest.approx(straight_line)

    validation = validate_route(
        G, route.node_path, route.edge_path, expected_distance_m=route.total_distance_m
    )
    assert validation.is_valid is True


def test_edge_cases_empty_graph_missing_node_and_detour_limit():
    """Pengujian tambahan: graf kosong, node tidak ada, dan filter max_detour_ratio."""
    empty_g = nx.MultiDiGraph()
    with pytest.raises(InvalidGraphError):
        calculate_shortest_route(empty_g, "A", "B")

    G = _create_base_multi_digraph()
    with pytest.raises(NodeNotFoundError):
        calculate_shortest_route(G, "A", "UNKNOWN")

    # Primary = 220 m, Alt1 = 260 m (rasio 1.18), Alt2 = 285 m (rasio 1.295)
    # Dengan max_detour_ratio=1.20, hanya Alt1 yang lolos
    alts = calculate_alternative_routes(G, "A", "C", max_alternatives=2, max_detour_ratio=1.20)
    assert len(alts) == 1
    assert alts[0].node_path == ["A", "D", "C"]