"""Unit test offline untuk modul src/snapping.py menggunakan graf sintetis terproyeksi."""

from __future__ import annotations

import math

import networkx as nx
import pytest
from pyproj import Transformer
from shapely.geometry import LineString

from src.config import CRS_WGS84
from src.graph_builder import prepare_road_graph, project_road_graph
from src.snapping import (
    SNAP_STATUS_EXCEEDS_MAX_DISTANCE,
    SNAP_STATUS_VALID,
    PointInput,
    SnapDistanceExceededError,
    UnprojectedGraphError,
    attach_virtual_node,
    compute_total_distance_with_access,
    get_access_segment,
    snap_multiple_points,
    snap_point_to_nearest_edge,
    split_directed_edge_at_point,
    validate_snap_result,
)


def _make_projected_graph(
    oneway: bool = True,
    with_geometry: bool = True,
    curved: bool = False,
) -> nx.MultiDiGraph:
    """Membuat graf sintetis 1->2 (dan 2->1 jika two-way) di area Yogyakarta lalu memproyeksikannya."""
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    # Jarak horizontal ~440 meter pada lintang Yogyakarta
    lon1, lat1 = 110.3650, -7.7850
    lon2, lat2 = 110.3690, -7.7850
    G.add_node(1, x=lon1, y=lat1)
    G.add_node(2, x=lon2, y=lat2)

    edge_attrs: dict[str, object] = {
        "osmid": 1001,
        "highway": "primary",
        "name": "Jl. Uji Snapping",
        "oneway": oneway,
    }

    if with_geometry:
        if curved:
            geom_fwd = LineString([(lon1, lat1), (110.3670, -7.7845), (lon2, lat2)])
            geom_rev = LineString([(lon2, lat2), (110.3670, -7.7845), (lon1, lat1)])
        else:
            geom_fwd = LineString([(lon1, lat1), (lon2, lat2)])
            geom_rev = LineString([(lon2, lat2), (lon1, lat1)])
        edge_attrs["geometry"] = geom_fwd

    G.add_edge(1, 2, key=0, **edge_attrs)

    if not oneway:
        rev_attrs = dict(edge_attrs)
        if with_geometry:
            rev_attrs["geometry"] = geom_rev
        G.add_edge(2, 1, key=0, **rev_attrs)

    prepared = prepare_road_graph(G)
    return project_road_graph(prepared)


def test_rejects_unprojected_wgs84_graph() -> None:
    G = nx.MultiDiGraph(crs=CRS_WGS84)
    G.add_node(1, x=110.3650, y=-7.7850)
    G.add_node(2, x=110.3690, y=-7.7850)
    G.add_edge(1, 2, key=0, length=440.0)

    with pytest.raises(UnprojectedGraphError):
        snap_point_to_nearest_edge(G, latitude=-7.7850, longitude=110.3670)


def test_point_exactly_on_edge() -> None:
    G_proj = _make_projected_graph(oneway=True, with_geometry=True)
    snap = snap_point_to_nearest_edge(G_proj, latitude=-7.7850, longitude=110.3670, point_id="on_edge")

    assert snap.is_valid is True
    assert snap.status == SNAP_STATUS_VALID
    assert snap.nearest_edge_id == (1, 2, 0)
    assert snap.snap_distance_m < 0.5
    assert 0.45 < snap.projection_fraction < 0.55
    assert snap.used_fallback_geometry is False


def test_point_near_edge_and_access_segment() -> None:
    G_proj = _make_projected_graph(oneway=True, with_geometry=True)
    # Geser ~22 meter ke utara dari garis tengah edge (0.0002 derajat lintang ~= 22.2 m)
    snap = snap_point_to_nearest_edge(
        G_proj, latitude=-7.7848, longitude=110.3670, point_id="resto", max_snap_distance_m=150.0
    )

    assert snap.is_valid is True
    assert snap.status == SNAP_STATUS_VALID
    assert 15.0 < snap.snap_distance_m < 35.0
    assert snap.snapped_latitude is not None and snap.snapped_longitude is not None

    access = get_access_segment(snap, role="origin")
    assert math.isclose(access.length_m, snap.snap_distance_m, rel_tol=1e-6)
    assert access.geometry_wgs84 is not None

    breakdown = compute_total_distance_with_access(
        network_distance_m=500.0,
        origin_snap=snap,
        destination_snap=snap,
        include_access_distance=True,
    )
    assert math.isclose(breakdown.total_distance_m, 500.0 + 2.0 * snap.snap_distance_m, rel_tol=1e-6)


def test_point_outside_max_snap_distance_rejected() -> None:
    G_proj = _make_projected_graph(oneway=True, with_geometry=True)
    # Geser ~550 meter ke utara (0.005 derajat lintang ~= 555 m)
    snap = snap_point_to_nearest_edge(
        G_proj, latitude=-7.7800, longitude=110.3670, point_id="far_customer", max_snap_distance_m=150.0
    )

    assert snap.is_valid is False
    assert snap.status == SNAP_STATUS_EXCEEDS_MAX_DISTANCE
    assert snap.snap_distance_m > 150.0

    val = validate_snap_result(snap, max_snap_distance_m=150.0)
    assert val.is_valid is False
    assert val.requires_reselection is True

    with pytest.raises(SnapDistanceExceededError):
        attach_virtual_node(G_proj, snap, max_snap_distance_m=150.0)


def test_edge_without_geometry_uses_controlled_straight_line_fallback() -> None:
    G_proj = _make_projected_graph(oneway=True, with_geometry=False)
    # Hapus geometry jika project_road_graph menambahkannya
    G_proj.edges[1, 2, 0].pop("geometry", None)

    snap = snap_point_to_nearest_edge(
        G_proj, latitude=-7.7848, longitude=110.3670, point_id="no_geom_pt"
    )
    assert snap.is_valid is True
    assert snap.used_fallback_geometry is True
    # Pastikan ini exact edge projection di tengah edge (bukan nearest-node snapping ke node 1 atau 2)
    assert 0.45 < snap.projection_fraction < 0.55

    G_aug, updated_snap, split_res = attach_virtual_node(G_proj, snap)
    assert updated_snap.virtual_node_id in G_aug
    assert not G_aug.has_edge(1, 2, 0)
    assert math.isclose(
        split_res.split_forward_total_length_m,
        split_res.original_forward_length_m,
        rel_tol=1e-6,
    )


def test_oneway_edge_split_preserves_direction_and_does_not_mutate_source() -> None:
    G_proj = _make_projected_graph(oneway=True, with_geometry=True)
    orig_edge_count = G_proj.number_of_edges()

    snap = snap_point_to_nearest_edge(G_proj, latitude=-7.7849, longitude=110.3670, point_id="p1")
    G_aug, updated, split_res = attach_virtual_node(G_proj, snap, include_reverse_edge=True)

    vnode = updated.virtual_node_id
    assert split_res.reverse_edge_id is None
    assert G_aug.has_edge(1, vnode)
    assert G_aug.has_edge(vnode, 2)
    # Tidak boleh ada koneksi arah balik pada jalan satu arah
    assert not G_aug.has_edge(2, vnode)
    assert not G_aug.has_edge(vnode, 1)
    assert nx.has_path(G_aug, 1, 2) is True
    assert nx.has_path(G_aug, 2, 1) is False

    # Graf input tidak boleh termutasi
    assert G_proj.number_of_edges() == orig_edge_count
    assert G_proj.has_edge(1, 2, 0)
    assert vnode not in G_proj


def test_twoway_edge_split_preserves_both_directions() -> None:
    G_proj = _make_projected_graph(oneway=False, with_geometry=True)
    snap = snap_point_to_nearest_edge(G_proj, latitude=-7.7849, longitude=110.3670, point_id="p_two")

    G_aug, updated, split_res = attach_virtual_node(G_proj, snap, include_reverse_edge=True)
    vnode = updated.virtual_node_id

    assert split_res.reverse_edge_id is not None
    # Arah maju dan balik sama-sama terhubung melalui virtual node
    assert G_aug.has_edge(1, vnode) and G_aug.has_edge(vnode, 2)
    assert G_aug.has_edge(2, vnode) and G_aug.has_edge(vnode, 1)
    assert nx.has_path(G_aug, 1, vnode) and nx.has_path(G_aug, vnode, 1)
    assert nx.has_path(G_aug, 2, vnode) and nx.has_path(G_aug, vnode, 2)

    assert split_res.original_reverse_length_m is not None
    assert split_res.split_reverse_total_length_m is not None
    assert math.isclose(
        split_res.split_reverse_total_length_m,
        split_res.original_reverse_length_m,
        rel_tol=1e-6,
    )


def test_two_points_on_same_edge_oneway_and_twoway_split_cleanly() -> None:
    # Uji pada jalan dua arah berkelok dengan 2 titik jatuh pada ruas yang sama
    G_proj = _make_projected_graph(oneway=False, with_geometry=True, curved=True)
    orig_fwd_len = G_proj.edges[1, 2, 0]["length"]
    orig_rev_len = G_proj.edges[2, 1, 0]["length"]

    points = [
        PointInput(point_id="resto", latitude=-7.7848, longitude=110.3660),
        PointInput(point_id="cust", latitude=-7.7848, longitude=110.3680),
    ]
    batch = snap_multiple_points(G_proj, points, include_reverse_edge=True)

    assert len(batch.valid_point_ids) == 2
    assert len(batch.invalid_point_ids) == 0
    assert len(batch.split_records) == 1

    G_aug = batch.augmented_graph
    v_resto = batch.snap_results["resto"].virtual_node_id
    v_cust = batch.snap_results["cust"].virtual_node_id

    # Rantai maju: 1 -> v_resto -> v_cust -> 2
    assert G_aug.has_edge(1, v_resto)
    assert G_aug.has_edge(v_resto, v_cust)
    assert G_aug.has_edge(v_cust, 2)
    # Rantai balik: 2 -> v_cust -> v_resto -> 1
    assert G_aug.has_edge(2, v_cust)
    assert G_aug.has_edge(v_cust, v_resto)
    assert G_aug.has_edge(v_resto, 1)

    # Tidak ada edge duplikat atau panjang negatif
    assert G_aug.number_of_edges() == 6
    for _, _, _, data in G_aug.edges(keys=True, data=True):
        assert data["length"] > 0.0

    # Jumlah panjang segmen hasil split mendekati panjang edge asli
    fwd_sum = (
        G_aug.edges[1, v_resto, 0]["length"]
        + G_aug.edges[v_resto, v_cust, 0]["length"]
        + G_aug.edges[v_cust, 2, 0]["length"]
    )
    rev_sum = (
        G_aug.edges[2, v_cust, 0]["length"]
        + G_aug.edges[v_cust, v_resto, 0]["length"]
        + G_aug.edges[v_resto, 1, 0]["length"]
    )
    assert math.isclose(fwd_sum, orig_fwd_len, rel_tol=1e-6)
    assert math.isclose(rev_sum, orig_rev_len, rel_tol=1e-6)


def test_split_directed_edge_at_point_length_conservation_on_curved_road() -> None:
    G_proj = _make_projected_graph(oneway=True, with_geometry=True, curved=True)
    orig_len = G_proj.edges[1, 2, 0]["length"]

    to_metric = Transformer.from_crs(CRS_WGS84, G_proj.graph["crs"], always_xy=True)
    px, py = to_metric.transform(110.3670, -7.7845)

    G_aug, split_res = split_directed_edge_at_point(
        graph=G_proj,
        edge_id=(1, 2, 0),
        virtual_node_id="v_mid",
        snapped_x=px,
        snapped_y=py,
        include_reverse_edge=False,
    )

    assert len(split_res.created_forward_edges) == 2
    assert math.isclose(split_res.split_forward_total_length_m, orig_len, rel_tol=1e-6)
    assert not G_aug.has_edge(1, 2, 0)
    assert G_proj.has_edge(1, 2, 0)