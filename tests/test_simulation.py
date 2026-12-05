"""Pengujian offline untuk validasi pelanggan dan routing order."""

from __future__ import annotations

import json

import networkx as nx
import pytest
from shapely.geometry import Point, Polygon, box

from src.simulation import (
    Restaurant,
    create_delivery_order,
    generate_random_customers,
    validate_and_snap_customer,
)


SOURCE_CRS = "EPSG:3857"


def _build_l_shaped_polygon() -> Polygon:
    """Poligon L non-konveks; sudut kanan-atas bounding box berada di luar polygon."""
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
    graph = nx.MultiDiGraph(crs=SOURCE_CRS)
    coords = {
        "N1": (50.0, 50.0),
        "N2": (150.0, 50.0),
        "N3": (300.0, 100.0),
        "N4": (100.0, 150.0),
        "N5": (100.0, 300.0),
    }
    for node, (x, y) in coords.items():
        graph.add_node(node, x=x, y=y)

    for u, v, length in (
        ("N1", "N2", 100.0),
        ("N2", "N3", 160.0),
        ("N1", "N4", 112.0),
        ("N4", "N3", 206.0),
        ("N4", "N5", 150.0),
        ("N2", "N4", 112.0),
    ):
        graph.add_edge(u, v, length=length)
        graph.add_edge(v, u, length=length)
    return graph


def test_random_customers_are_inside_nonconvex_polygon() -> None:
    polygon = _build_l_shaped_polygon()
    graph = _build_connected_graph()

    result = generate_random_customers(
        polygon=polygon,
        graph=graph,
        count=15,
        seed=123,
        max_attempts_per_customer=100,
        max_snap_distance_m=150.0,
        source_crs=SOURCE_CRS,
    )

    assert result["generated_count"] == 15
    assert result["is_complete"] is True
    for customer in result["customers"]:
        assert customer.is_valid
        assert polygon.contains(Point(customer.original_coords))
        assert customer.snap_distance_m is not None
        assert customer.snap_distance_m <= 150.0


def test_random_seed_reproducibility() -> None:
    polygon = _build_l_shaped_polygon()
    graph = _build_connected_graph()
    arguments = {
        "polygon": polygon,
        "graph": graph,
        "count": 10,
        "seed": 2026,
        "max_attempts_per_customer": 100,
        "max_snap_distance_m": 150.0,
        "source_crs": SOURCE_CRS,
    }

    result_a = generate_random_customers(**arguments)
    result_b = generate_random_customers(**arguments)

    coords_a = [customer.original_coords for customer in result_a["customers"]]
    coords_b = [customer.original_coords for customer in result_b["customers"]]
    assert coords_a == coords_b
    assert result_a["attempts"] == result_b["attempts"]
    assert result_a["rejected_count"] == result_b["rejected_count"]


def test_rejection_sampling_stops_after_attempt_limit() -> None:
    polygon = _build_l_shaped_polygon()
    far_graph = nx.MultiDiGraph(crs=SOURCE_CRS)
    far_graph.add_node("FAR_1", x=5000.0, y=5000.0)
    far_graph.add_node("FAR_2", x=5100.0, y=5000.0)
    far_graph.add_edge("FAR_1", "FAR_2", length=100.0)

    result = generate_random_customers(
        polygon=polygon,
        graph=far_graph,
        count=1,
        seed=7,
        max_attempts_per_customer=50,
        max_snap_distance_m=100.0,
        source_crs=SOURCE_CRS,
    )

    assert result["customers"] == []
    assert result["generated_count"] == 0
    assert result["attempts"] == 50
    assert result["rejected_count"] == 50
    assert result["is_complete"] is False


def test_customer_validation_accepts_inside_and_rejects_outside() -> None:
    polygon = _build_l_shaped_polygon()
    graph = _build_connected_graph()

    inside = validate_and_snap_customer(
        coords=(300.0, 100.0),
        polygon=polygon,
        graph=graph,
        source_crs=SOURCE_CRS,
    )
    outside = validate_and_snap_customer(
        coords=(350.0, 300.0),
        polygon=polygon,
        graph=graph,
        source_crs=SOURCE_CRS,
    )

    assert inside.is_valid
    assert inside.status == "valid"
    assert not outside.is_valid
    assert outside.status == "rejected_outside_polygon"


def test_customer_snapping_enforces_maximum_distance() -> None:
    polygon = box(-10.0, -10.0, 110.0, 110.0)
    graph = nx.MultiDiGraph(crs=SOURCE_CRS)
    graph.add_node("A", x=0.0, y=0.0)
    graph.add_node("B", x=100.0, y=0.0)
    graph.add_edge("A", "B", length=100.0)

    at_limit = validate_and_snap_customer(
        coords=(50.0, 25.0),
        polygon=polygon,
        graph=graph,
        max_snap_distance_m=25.0,
        source_crs=SOURCE_CRS,
    )
    beyond_limit = validate_and_snap_customer(
        coords=(50.0, 25.0),
        polygon=polygon,
        graph=graph,
        max_snap_distance_m=24.9,
        source_crs=SOURCE_CRS,
    )

    assert at_limit.is_valid
    assert at_limit.snap_distance_m == pytest.approx(25.0)
    assert not beyond_limit.is_valid
    assert beyond_limit.status == "rejected_too_far_from_road"


def test_create_delivery_order_returns_primary_and_alternative_routes() -> None:
    polygon = _build_l_shaped_polygon()
    graph = nx.MultiDiGraph(crs=SOURCE_CRS)
    for node, x, y in (
        ("A", 0.0, 0.0),
        ("B", 100.0, 0.0),
        ("C", 0.0, 100.0),
        ("D", 100.0, 100.0),
    ):
        graph.add_node(node, x=x, y=y)
    graph.add_edge("A", "B", length=100.0)
    graph.add_edge("B", "D", length=100.0)
    graph.add_edge("A", "C", length=120.0)
    graph.add_edge("C", "D", length=120.0)

    restaurant = Restaurant(restaurant_id="r1", name="Warung A", x=0.0, y=0.0)
    customer = validate_and_snap_customer(
        coords=(100.0, 100.0),
        polygon=polygon,
        graph=graph,
        source_crs=SOURCE_CRS,
    )
    order = create_delivery_order(
        graph=graph,
        restaurant=restaurant,
        customer=customer,
        source_crs=SOURCE_CRS,
    )

    assert order.status == "success"
    assert order.primary_route is not None
    assert order.primary_route["total_distance_m"] == pytest.approx(200.0)
    assert order.alternative_routes
    assert order.alternative_routes[0]["total_distance_m"] == pytest.approx(240.0)
    assert json.dumps(order.to_dict())


def test_order_on_disconnected_components_has_no_route() -> None:
    polygon = _build_l_shaped_polygon()
    graph = nx.MultiDiGraph(crs=SOURCE_CRS)
    for node, x, y in (
        ("R1", 50.0, 50.0),
        ("R2", 150.0, 50.0),
        ("C1", 300.0, 100.0),
        ("C2", 350.0, 100.0),
    ):
        graph.add_node(node, x=x, y=y)
    graph.add_edge("R1", "R2", length=100.0)
    graph.add_edge("R2", "R1", length=100.0)
    graph.add_edge("C1", "C2", length=50.0)
    graph.add_edge("C2", "C1", length=50.0)

    restaurant = Restaurant(restaurant_id="r1", name="Warung Terpisah", x=50.0, y=50.0)
    customer = validate_and_snap_customer(
        coords=(300.0, 100.0),
        polygon=polygon,
        graph=graph,
        source_crs=SOURCE_CRS,
    )
    assert customer.is_valid

    order = create_delivery_order(
        graph=graph,
        restaurant=restaurant,
        customer=customer,
        source_crs=SOURCE_CRS,
    )

    assert order.status == "route_not_found"
    assert order.primary_route is None
    assert order.alternative_routes == []
    assert order.error_message is not None
