import json

import networkx as nx
import pytest
from shapely.geometry import Point, Polygon

from src.simulation import (
    Restaurant,
    create_delivery_order,
    generate_random_customers,
    run_delivery_simulation,
    validate_customer_point,
)


def _build_l_shaped_polygon() -> Polygon:
    """
    Polygon berbentuk L (non-konveks).
    Area kanan-atas (x in [200..400], y in [200..400]) ada di dalam bounding box,
    tetapi DI LUAR polygon.
    """
    return Polygon(
        [
            (0.0, 0.0),
            (400.0, 0.0),
            (400.0, 200.0),
            (200.0, 200.0),
            (200.0, 400.0),
            (0.0, 400.0),
        ]
    )


def _build_connected_graph() -> nx.MultiDiGraph:
    """Graf jalan sintetis dalam satuan meter (projected) di dalam polygon L."""
    G = nx.MultiDiGraph()
    coords = {
        "N1": (50.0, 50.0),
        "N2": (150.0, 50.0),
        "N3": (300.0, 100.0),
        "N4": (100.0, 150.0),
        "N5": (100.0, 300.0),
    }
    for nid, (x, y) in coords.items():
        G.add_node(nid, x=x, y=y)

    edges = [
        ("N1", "N2", 100.0),
        ("N2", "N3", 160.0),
        ("N1", "N4", 112.0),
        ("N4", "N3", 206.0),
        ("N4", "N5", 150.0),
        ("N2", "N4", 112.0),
    ]
    for u, v, length in edges:
        G.add_edge(u, v, length=length)
        G.add_edge(v, u, length=length)
    return G


def _dummy_route_fn(graph: nx.Graph, origin, destination, **kwargs):
    """Pengganti ringan route_engine untuk tes unit terisolasi."""
    path = nx.shortest_path(graph, origin, destination, weight="length")
    dist = nx.shortest_path_length(graph, origin, destination, weight="length")
    return [
        {
            "route_id": "route_primary",
            "route_type": "primary",
            "node_path": path,
            "total_distance_m": float(dist),
            "is_valid": True,
        }
    ]


def test_generated_points_strictly_inside_nonconvex_polygon():
    poly = _build_l_shaped_polygon()
    G = _build_connected_graph()
    rest = Restaurant(restaurant_id="r1", name="Warung A", x=50.0, y=50.0)

    res = generate_random_customers(
        polygon=poly,
        graph=G,
        n_customers=15,
        seed=123,
        max_attempts=1000,
        max_snap_distance_m=150.0,
        restaurant=rest,
        min_separation_m=20.0,
        coordinate_mode="projected",
    )

    assert len(res.customers) == 15
    for c in res.customers:
        assert c.is_valid
        assert poly.contains(Point(c.original_coords))
        assert c.snap_distance_m is not None
        assert c.snap_distance_m <= 150.0


def test_random_seed_reproducibility():
    poly = _build_l_shaped_polygon()
    G = _build_connected_graph()
    rest = Restaurant(restaurant_id="r1", name="Warung A", x=50.0, y=50.0)

    res_a = generate_random_customers(
        polygon=poly,
        graph=G,
        n_customers=5,
        seed=2026,
        max_attempts=500,
        max_snap_distance_m=150.0,
        restaurant=rest,
        min_separation_m=30.0,
        coordinate_mode="projected",
    )
    res_b = generate_random_customers(
        polygon=poly,
        graph=G,
        n_customers=5,
        seed=2026,
        max_attempts=500,
        max_snap_distance_m=150.0,
        restaurant=rest,
        min_separation_m=30.0,
        coordinate_mode="projected",
    )

    coords_a = [c.original_coords for c in res_a.customers]
    coords_b = [c.original_coords for c in res_b.customers]
    assert coords_a == coords_b
    assert res_a.attempts_used == res_b.attempts_used


def test_max_attempts_prevents_infinite_loop_when_road_too_far():
    poly = _build_l_shaped_polygon()
    # Graf jalan jauh di luar jangkauan polygon (x=5000, y=5000)
    far_graph = nx.MultiDiGraph()
    far_graph.add_node("FAR_1", x=5000.0, y=5000.0)

    res = generate_random_customers(
        polygon=poly,
        graph=far_graph,
        n_customers=5,
        seed=7,
        max_attempts=50,
        max_snap_distance_m=100.0,
        coordinate_mode="projected",
    )

    assert len(res.customers) == 0
    assert res.attempts_used == 50
    assert res.rejected_count == 50
    assert res.rejection_reasons.get("too_far_from_road", 0) > 0


def test_validate_rejects_identical_and_too_close_to_restaurant():
    poly = _build_l_shaped_polygon()
    G = _build_connected_graph()
    rest = Restaurant(restaurant_id="r1", name="Warung A", x=50.0, y=50.0)

    same_point = validate_customer_point(
        point_coords=(50.0, 50.0),
        polygon=poly,
        graph=G,
        restaurant=rest,
        min_separation_m=30.0,
        coordinate_mode="projected",
    )
    assert not same_point.is_valid
    assert same_point.status == "identical_to_restaurant"

    too_close = validate_customer_point(
        point_coords=(60.0, 50.0),  # 10 m dari restoran
        polygon=poly,
        graph=G,
        restaurant=rest,
        min_separation_m=30.0,
        coordinate_mode="projected",
    )
    assert not too_close.is_valid
    assert too_close.status == "too_close_to_restaurant"


def test_order_fails_safely_when_no_path_exists():
    poly = _build_l_shaped_polygon()
    # Graf terputus: pulau R dan pulau C tidak terhubung edge
    G = nx.MultiDiGraph()
    G.add_node("R_NODE", x=50.0, y=50.0)
    G.add_node("C_NODE", x=300.0, y=100.0)

    rest = Restaurant(restaurant_id="r1", name="Warung Terpisah", x=50.0, y=50.0)
    cust = validate_customer_point(
        point_coords=(300.0, 100.0),
        polygon=poly,
        graph=G,
        customer_id="cust_iso",
        max_snap_distance_m=50.0,
        restaurant=rest,
        min_separation_m=20.0,
        coordinate_mode="projected",
    )
    assert cust.is_valid

    order = create_delivery_order(
        graph=G,
        restaurant=rest,
        customer=cust,
        coordinate_mode="projected",
        route_fn=_dummy_route_fn,
    )

    assert order.status == "no_route"
    assert order.primary_route is None
    assert order.alternative_routes == []
    assert order.error_message is not None


def test_simulation_handles_restaurant_without_coordinates():
    poly = _build_l_shaped_polygon()
    G = _build_connected_graph()
    bad_rest = Restaurant(restaurant_id="r_none", name="Tanpa Koordinat", x=None, y=None)

    sim = run_delivery_simulation(
        polygon=poly,
        graph=G,
        restaurant=bad_rest,
        n_customers=3,
        seed=42,
        coordinate_mode="projected",
        route_fn=_dummy_route_fn,
    )

    assert sim.status == "invalid_restaurant"
    assert sim.customers == []
    assert sim.orders == []


def test_full_simulation_result_is_json_serializable():
    poly = _build_l_shaped_polygon()
    G = _build_connected_graph()
    rest = Restaurant(restaurant_id="r1", name="Warung A", x=50.0, y=50.0)

    sim = run_delivery_simulation(
        polygon=poly,
        graph=G,
        restaurant=rest,
        n_customers=3,
        seed=99,
        max_attempts=300,
        max_snap_distance_m=150.0,
        min_separation_m=25.0,
        coordinate_mode="projected",
        route_fn=_dummy_route_fn,
    )

    assert sim.status == "completed"
    assert len(sim.orders) == 3
    assert all(o.status == "routed" and o.primary_route is not None for o in sim.orders)

    # Verifikasi aman untuk disimpan ke Session State / JSON tanpa objek Shapely berat
    encoded = json.dumps(sim.to_dict())
    assert isinstance(encoded, str)