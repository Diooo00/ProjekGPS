"""Pemetaan (snapping) koordinat restoran/pelanggan ke ruas jalan terdekat pada graf metrik berarah."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import networkx as nx
import osmnx as ox
from pyproj import CRS, Transformer
from shapely.geometry import LineString, Point
from shapely.ops import substring

from src.config import CRS_WGS84

try:
    from src.config import MAX_SNAP_DISTANCE_M as DEFAULT_MAX_SNAP_DISTANCE_M
except ImportError:
    DEFAULT_MAX_SNAP_DISTANCE_M = 150.0

DEFAULT_ENDPOINT_TOLERANCE_M: float = 1e-3
DEFAULT_REVERSE_GEOM_TOLERANCE_M: float = 2.0

# Status snapping terstandar
SNAP_STATUS_VALID = "valid"
SNAP_STATUS_EXCEEDS_MAX_DISTANCE = "exceeds_max_distance"
SNAP_STATUS_INVALID_COORDINATES = "invalid_coordinates"
SNAP_STATUS_FAILED = "failed"


# === Hierarki Error Spesifik Snapping ===
class SnappingError(Exception):
    """Base exception untuk modul snapping."""


class UnprojectedGraphError(SnappingError):
    """Error saat graf yang diberikan belum diproyeksikan ke CRS metrik."""


class InvalidSnapCoordinateError(SnappingError):
    """Error saat koordinat WGS84 tidak valid."""


class SnapDistanceExceededError(SnappingError):
    """Error saat jarak titik ke ruas jalan terdekat melebihi batas maksimum."""


class EdgeSplitError(SnappingError):
    """Error saat pemecahan directed edge gagal dilakukan."""


# === Struktur Data ===
@dataclass(frozen=True)
class PointInput:
    """Representasi input titik geografis (restoran/pelanggan) yang akan di-snap."""

    point_id: str
    latitude: float
    longitude: float


@dataclass(frozen=True)
class SnapResult:
    """Hasil pemetaan satu titik koordinat ke ruas jalan terdekat."""

    point_id: str
    original_latitude: float
    original_longitude: float
    original_x: float | None
    original_y: float | None
    snapped_x: float | None
    snapped_y: float | None
    snapped_latitude: float | None
    snapped_longitude: float | None
    nearest_edge_id: tuple[Any, Any, Any] | None
    snap_distance_m: float
    status: str
    is_valid: bool
    message: str
    projection_distance_along_edge_m: float = 0.0
    projection_fraction: float = 0.0
    used_fallback_geometry: bool = False
    virtual_node_id: Any | None = None
    access_geometry_projected: LineString | None = None
    access_geometry_wgs84: LineString | None = None


@dataclass(frozen=True)
class SnapValidationResult:
    """Hasil validasi kelayakan satu SnapResult."""

    is_valid: bool
    status: str
    message: str
    requires_reselection: bool


@dataclass(frozen=True)
class EdgeSplitResult:
    """Catatan hasil pemecahan directed edge (dan reverse edge jika ada)."""

    original_edge_id: tuple[Any, Any, Any]
    reverse_edge_id: tuple[Any, Any, Any] | None
    virtual_node_ids: list[Any]
    created_forward_edges: list[tuple[Any, Any, Any]]
    created_reverse_edges: list[tuple[Any, Any, Any]]
    original_forward_length_m: float
    split_forward_total_length_m: float
    original_reverse_length_m: float | None = None
    split_reverse_total_length_m: float | None = None
    attached_at_endpoint: bool = False


@dataclass(frozen=True)
class BatchSnapResult:
    """Hasil snapping dan augmentasi graf untuk sekumpulan titik sekaligus."""

    augmented_graph: nx.MultiDiGraph
    snap_results: dict[str, SnapResult]
    valid_point_ids: list[str]
    invalid_point_ids: list[str]
    split_records: list[EdgeSplitResult] = field(default_factory=list)


@dataclass(frozen=True)
class AccessSegment:
    """Segmen akses antara koordinat asli dan titik proyeksi pada jaringan jalan."""

    point_id: str
    role: str  # "origin" atau "destination"
    length_m: float
    geometry_projected: LineString | None
    geometry_wgs84: LineString | None


@dataclass(frozen=True)
class RouteDistanceBreakdown:
    """Rincian jarak jaringan dan jarak akses yang konsisten untuk semua kandidat rute."""

    network_distance_m: float
    origin_access_m: float
    destination_access_m: float
    total_access_m: float
    total_distance_m: float
    include_access_distance: bool


# === Utilitas Internal ===
def _ensure_projected_multidigraph(graph: Any) -> CRS:
    """Memastikan graf bertipe MultiDiGraph dan sudah diproyeksikan ke CRS metrik."""
    if not isinstance(graph, nx.MultiDiGraph):
        raise SnappingError(
            f"Graf harus bertipe networkx.MultiDiGraph, bukan {type(graph).__name__}."
        )
    if graph.number_of_nodes() == 0 or graph.number_of_edges() == 0:
        raise SnappingError("Graf kosong: tidak memiliki node atau edge untuk proses snapping.")

    raw_crs = graph.graph.get("crs")
    if raw_crs is None:
        raise UnprojectedGraphError("Graf tidak memiliki metadata CRS pada graph.graph['crs'].")

    crs_obj = raw_crs if isinstance(raw_crs, CRS) else CRS.from_user_input(raw_crs)
    if not crs_obj.is_projected:
        raise UnprojectedGraphError(
            f"Graf masih menggunakan CRS geografis '{crs_obj.to_string()}'. "
            "Proyeksikan graf ke CRS metrik terlebih dahulu menggunakan project_road_graph()."
        )
    return crs_obj


def _validate_lat_lon(latitude: float, longitude: float) -> tuple[float, float]:
    """Memvalidasi rentang koordinat WGS84."""
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError) as exc:
        raise InvalidSnapCoordinateError("Koordinat latitude/longitude harus berupa angka.") from exc

    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise InvalidSnapCoordinateError("Koordinat latitude/longitude tidak boleh NaN atau tak hingga.")
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise InvalidSnapCoordinateError(
            f"Koordinat ({lat}, {lon}) berada di luar rentang WGS84 yang valid."
        )
    return lat, lon


def _get_oriented_edge_geometry(
    graph: nx.MultiDiGraph,
    u: Any,
    v: Any,
    edge_data: dict[str, Any],
) -> tuple[LineString, bool]:
    """Mengembalikan LineString berarah dari u ke v beserta flag fallback geometry."""
    ux, uy = float(graph.nodes[u]["x"]), float(graph.nodes[u]["y"])
    vx, vy = float(graph.nodes[v]["x"]), float(graph.nodes[v]["y"])

    geom = edge_data.get("geometry")
    if isinstance(geom, LineString) and not geom.is_empty and len(geom.coords) >= 2:
        coords = list(geom.coords)
        start_pt = coords[0]
        end_pt = coords[-1]
        dist_forward = math.hypot(start_pt[0] - ux, start_pt[1] - uy) + math.hypot(
            end_pt[0] - vx, end_pt[1] - vy
        )
        dist_reverse = math.hypot(start_pt[0] - vx, start_pt[1] - vy) + math.hypot(
            end_pt[0] - ux, end_pt[1] - uy
        )
        if dist_reverse < dist_forward:
            return LineString(list(reversed(coords))), False
        return geom, False

    # Fallback terkontrol: bentuk garis lurus dari koordinat simpul u ke v
    return LineString([(ux, uy), (vx, vy)]), True


def _get_edge_length_m(edge_data: dict[str, Any], geom: LineString) -> float:
    """Mengambil atribut length edge (meter); fallback ke panjang geometri jika tidak valid."""
    raw_len = edge_data.get("length")
    if isinstance(raw_len, (int, float)) and not isinstance(raw_len, bool):
        val = float(raw_len)
        if math.isfinite(val) and val > 0.0:
            return val
    return float(geom.length)


def _find_matching_reverse_edge(
    graph: nx.MultiDiGraph,
    edge_id: tuple[Any, Any, Any],
    geom_tolerance_m: float = DEFAULT_REVERSE_GEOM_TOLERANCE_M,
) -> tuple[Any, Any, Any] | None:
    """Mencari reverse edge (v, u, rev_key) yang merepresentasikan ruas dua arah yang sama."""
    u, v, key = edge_id
    if u == v or not graph.has_edge(v, u):
        return None

    fwd_data = graph.edges[u, v, key]
    fwd_geom, _ = _get_oriented_edge_geometry(graph, u, v, fwd_data)
    fwd_osmid = fwd_data.get("osmid")

    best_match: tuple[Any, Any, Any] | None = None
    best_score: tuple[int, float] = (2, float("inf"))

    for rkey, rdata in graph[v][u].items():
        rev_geom, _ = _get_oriented_edge_geometry(graph, v, u, rdata)
        rev_geom_flipped = LineString(list(reversed(list(rev_geom.coords))))
        hausdorff = float(fwd_geom.hausdorff_distance(rev_geom_flipped))

        if hausdorff <= geom_tolerance_m:
            osmid_mismatch = 0 if (fwd_osmid is not None and rdata.get("osmid") == fwd_osmid) else 1
            score = (osmid_mismatch, hausdorff)
            if score < best_score:
                best_score = score
                best_match = (v, u, rkey)

    return best_match


def _allocate_unique_virtual_node_id(graph: nx.MultiDiGraph, base_id: str) -> str:
    """Menghasilkan ID virtual node unik yang tidak bertabrakan dengan node graf."""
    candidate = f"vnode_{base_id}"
    if candidate not in graph:
        return candidate
    suffix = 1
    while f"{candidate}_{suffix}" in graph:
        suffix += 1
    return f"{candidate}_{suffix}"


def _safe_substring(line: LineString, start_dist: float, end_dist: float) -> LineString:
    """Memotong LineString secara aman pada rentang [start_dist, end_dist]."""
    d0 = max(0.0, min(start_dist, line.length))
    d1 = max(d0, min(end_dist, line.length))
    seg = substring(line, d0, d1)
    if isinstance(seg, LineString) and len(seg.coords) >= 2:
        return seg
    p0 = line.interpolate(d0)
    p1 = line.interpolate(d1)
    return LineString([(p0.x, p0.y), (p1.x, p1.y)])


def _build_segment_attributes(
    template_attrs: dict[str, Any],
    length_m: float,
    geometry: LineString,
    parent_edge_id: tuple[Any, Any, Any],
    segment_index: int,
) -> dict[str, Any]:
    """Menyalin atribut edge asli dengan length dan geometry baru tanpa mutasi silang."""
    attrs = copy.deepcopy(template_attrs)
    attrs["length"] = float(max(0.0, length_m))
    attrs["geometry"] = geometry
    attrs["is_split_segment"] = True
    attrs["parent_edge_id"] = parent_edge_id
    attrs["split_segment_index"] = segment_index
    return attrs


def _split_single_directed_edge_chain(
    graph: nx.MultiDiGraph,
    edge_id: tuple[Any, Any, Any],
    ordered_points: list[tuple[Any, float, float, float]],
    endpoint_tolerance_m: float = DEFAULT_ENDPOINT_TOLERANCE_M,
) -> tuple[list[tuple[Any, Any, Any]], float, float, bool]:
    """Memecah satu directed edge (u, v, key) berdasarkan daftar titik terurut.

    `ordered_points`: list of (virtual_node_id, snapped_x, snapped_y, proj_dist_m)
    sudah diurutkan menaik menurut `proj_dist_m`.
    """
    u, v, key = edge_id
    if not graph.has_edge(u, v, key):
        raise EdgeSplitError(f"Edge {edge_id} tidak ditemukan pada graf.")

    edge_data = copy.deepcopy(graph.edges[u, v, key])
    geom, _ = _get_oriented_edge_geometry(graph, u, v, edge_data)
    geom_len = float(geom.length)
    orig_len = _get_edge_length_m(edge_data, geom)

    if geom_len <= 0.0:
        raise EdgeSplitError(f"Edge {edge_id} memiliki geometri dengan panjang 0 meter.")

    # Pisahkan titik yang menempel tepat pada simpul ujung u/v dan titik interior
    u_endpoint_nodes: list[Any] = []
    v_endpoint_nodes: list[Any] = []
    interior_points: list[tuple[Any, float, float, float]] = []

    for vnode_id, sx, sy, proj_dist in ordered_points:
        clamped_dist = max(0.0, min(proj_dist, geom_len))
        if vnode_id not in graph:
            graph.add_node(vnode_id, x=float(sx), y=float(sy), is_virtual=True)

        if clamped_dist <= endpoint_tolerance_m:
            u_endpoint_nodes.append(vnode_id)
        elif (geom_len - clamped_dist) <= endpoint_tolerance_m:
            v_endpoint_nodes.append(vnode_id)
        else:
            interior_points.append((vnode_id, sx, sy, clamped_dist))

    created_edges: list[tuple[Any, Any, Any]] = []
    attached_at_endpoint = bool(u_endpoint_nodes or v_endpoint_nodes)

    # Hubungkan virtual node yang jatuh tepat di simpul ujung u atau v (panjang 0 m, dua arah lokal)
    for vnode_id in u_endpoint_nodes:
        ux, uy = float(graph.nodes[u]["x"]), float(graph.nodes[u]["y"])
        zero_geom = LineString([(ux, uy), (ux, uy)])
        if not graph.has_edge(u, vnode_id):
            k1 = graph.add_edge(u, vnode_id, length=0.0, geometry=zero_geom, is_endpoint_connector=True)
            created_edges.append((u, vnode_id, k1))
        if not graph.has_edge(vnode_id, u):
            k2 = graph.add_edge(vnode_id, u, length=0.0, geometry=zero_geom, is_endpoint_connector=True)
            created_edges.append((vnode_id, u, k2))

    for vnode_id in v_endpoint_nodes:
        vx, vy = float(graph.nodes[v]["x"]), float(graph.nodes[v]["y"])
        zero_geom = LineString([(vx, vy), (vx, vy)])
        if not graph.has_edge(v, vnode_id):
            k1 = graph.add_edge(v, vnode_id, length=0.0, geometry=zero_geom, is_endpoint_connector=True)
            created_edges.append((v, vnode_id, k1))
        if not graph.has_edge(vnode_id, v):
            k2 = graph.add_edge(vnode_id, v, length=0.0, geometry=zero_geom, is_endpoint_connector=True)
            created_edges.append((vnode_id, v, k2))

    # Jika tidak ada titik interior, edge asli (u, v, key) dipertahankan utuh
    if not interior_points:
        return created_edges, orig_len, orig_len, attached_at_endpoint

    # Hapus edge asli dan bangun rantai segmen interior: u -> v1 -> ... -> vk -> v
    graph.remove_edge(u, v, key)

    chain_nodes: list[Any] = [u] + [p[0] for p in interior_points] + [v]
    chain_dists: list[float] = [0.0] + [p[3] for p in interior_points] + [geom_len]

    total_split_length = 0.0
    for idx in range(len(chain_nodes) - 1):
        n_start = chain_nodes[idx]
        n_end = chain_nodes[idx + 1]
        d_start = chain_dists[idx]
        d_end = chain_dists[idx + 1]

        delta_geom = max(0.0, d_end - d_start)
        seg_fraction = delta_geom / geom_len
        seg_length = orig_len * seg_fraction
        seg_geom = _safe_substring(geom, d_start, d_end)

        seg_attrs = _build_segment_attributes(
            template_attrs=edge_data,
            length_m=seg_length,
            geometry=seg_geom,
            parent_edge_id=edge_id,
            segment_index=idx,
        )
        new_key = graph.add_edge(n_start, n_end, **seg_attrs)
        created_edges.append((n_start, n_end, new_key))
        total_split_length += seg_length

        # Jika dua virtual node interior berada pada posisi identik (delta <= toleransi),
        # tambahkan tautan balik 0 m antar keduanya agar urutan indeks tidak memblokir salah satu titik.
        if (
            idx > 0
            and idx < len(chain_nodes) - 2
            and delta_geom <= endpoint_tolerance_m
            and not graph.has_edge(n_end, n_start)
        ):
            rev_zero_attrs = _build_segment_attributes(
                template_attrs=edge_data,
                length_m=0.0,
                geometry=LineString(list(reversed(list(seg_geom.coords)))),
                parent_edge_id=edge_id,
                segment_index=idx,
            )
            rev_key = graph.add_edge(n_end, n_start, **rev_zero_attrs)
            created_edges.append((n_end, n_start, rev_key))

    return created_edges, orig_len, total_split_length, attached_at_endpoint


# === Fungsi Publik Utama ===
def validate_snap_result(
    snap_result: SnapResult,
    max_snap_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M,
) -> SnapValidationResult:
    """Memvalidasi hasil snapping terhadap batas jarak maksimum dan kelengkapan atribut."""
    if snap_result.status == SNAP_STATUS_INVALID_COORDINATES:
        return SnapValidationResult(
            is_valid=False,
            status=SNAP_STATUS_INVALID_COORDINATES,
            message=snap_result.message,
            requires_reselection=True,
        )

    if snap_result.nearest_edge_id is None or snap_result.snapped_x is None or snap_result.snapped_y is None:
        return SnapValidationResult(
            is_valid=False,
            status=SNAP_STATUS_FAILED,
            message="Gagal memetakan titik ke ruas jalan terdekat. Pilih ulang koordinat titik.",
            requires_reselection=True,
        )

    if not math.isfinite(snap_result.snap_distance_m) or snap_result.snap_distance_m < 0.0:
        return SnapValidationResult(
            is_valid=False,
            status=SNAP_STATUS_FAILED,
            message="Jarak snapping tidak valid. Pilih ulang koordinat titik.",
            requires_reselection=True,
        )

    if snap_result.snap_distance_m > max_snap_distance_m:
        return SnapValidationResult(
            is_valid=False,
            status=SNAP_STATUS_EXCEEDS_MAX_DISTANCE,
            message=(
                f"Titik '{snap_result.point_id}' berjarak {snap_result.snap_distance_m:.1f} m dari "
                f"ruas jalan terdekat (melebihi batas maksimum {max_snap_distance_m:.1f} m). "
                "Silakan buat ulang atau pilih ulang titik lebih dekat ke jaringan jalan."
            ),
            requires_reselection=True,
        )

    return SnapValidationResult(
        is_valid=True,
        status=SNAP_STATUS_VALID,
        message=(
            f"Titik '{snap_result.point_id}' berhasil dipetakan ke ruas {snap_result.nearest_edge_id} "
            f"dengan jarak akses {snap_result.snap_distance_m:.2f} m."
        ),
        requires_reselection=False,
    )


def snap_point_to_nearest_edge(
    graph: nx.MultiDiGraph,
    latitude: float,
    longitude: float,
    point_id: str = "point",
    max_snap_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M,
) -> SnapResult:
    """Memetakan koordinat WGS84 (lat, lon) ke ruas jalan terdekat pada graf metrik.

    Menggunakan `osmnx.distance.nearest_edges` dan proyeksi Shapely pada geometry edge
    (atau garis lurus u->v sebagai fallback terkontrol bila geometry tidak tersedia).
    """
    crs_metric = _ensure_projected_multidigraph(graph)

    try:
        lat, lon = _validate_lat_lon(latitude, longitude)
    except InvalidSnapCoordinateError as exc:
        return SnapResult(
            point_id=point_id,
            original_latitude=float(latitude) if isinstance(latitude, (int, float)) else math.nan,
            original_longitude=float(longitude) if isinstance(longitude, (int, float)) else math.nan,
            original_x=None,
            original_y=None,
            snapped_x=None,
            snapped_y=None,
            snapped_latitude=None,
            snapped_longitude=None,
            nearest_edge_id=None,
            snap_distance_m=math.inf,
            status=SNAP_STATUS_INVALID_COORDINATES,
            is_valid=False,
            message=str(exc),
        )

    to_metric = Transformer.from_crs(CRS_WGS84, crs_metric, always_xy=True)
    to_wgs84 = Transformer.from_crs(crs_metric, CRS_WGS84, always_xy=True)

    # Urutan selalu X (longitude / easting), Y (latitude / northing)
    orig_x, orig_y = to_metric.transform(lon, lat)
    orig_pt_metric = Point(orig_x, orig_y)

    nearest_edge = ox.distance.nearest_edges(graph, X=orig_x, Y=orig_y)
    u, v, key = nearest_edge[0], nearest_edge[1], nearest_edge[2]
    edge_id = (u, v, key)

    edge_data = graph.edges[u, v, key]
    edge_geom, used_fallback = _get_oriented_edge_geometry(graph, u, v, edge_data)

    proj_dist = float(edge_geom.project(orig_pt_metric))
    geom_len = float(edge_geom.length)
    proj_fraction = (proj_dist / geom_len) if geom_len > 0.0 else 0.0

    snapped_pt_metric: Point = edge_geom.interpolate(proj_dist)
    snapped_x, snapped_y = float(snapped_pt_metric.x), float(snapped_pt_metric.y)
    snap_distance_m = float(orig_pt_metric.distance(snapped_pt_metric))

    snapped_lon, snapped_lat = to_wgs84.transform(snapped_x, snapped_y)

    access_geom_proj = LineString([(orig_x, orig_y), (snapped_x, snapped_y)])
    access_geom_wgs84 = LineString([(lon, lat), (snapped_lon, snapped_lat)])

    provisional = SnapResult(
        point_id=point_id,
        original_latitude=lat,
        original_longitude=lon,
        original_x=float(orig_x),
        original_y=float(orig_y),
        snapped_x=snapped_x,
        snapped_y=snapped_y,
        snapped_latitude=float(snapped_lat),
        snapped_longitude=float(snapped_lon),
        nearest_edge_id=edge_id,
        snap_distance_m=snap_distance_m,
        status=SNAP_STATUS_VALID,
        is_valid=True,
        message="",
        projection_distance_along_edge_m=proj_dist,
        projection_fraction=proj_fraction,
        used_fallback_geometry=used_fallback,
        access_geometry_projected=access_geom_proj,
        access_geometry_wgs84=access_geom_wgs84,
    )

    validation = validate_snap_result(provisional, max_snap_distance_m=max_snap_distance_m)
    return SnapResult(
        point_id=provisional.point_id,
        original_latitude=provisional.original_latitude,
        original_longitude=provisional.original_longitude,
        original_x=provisional.original_x,
        original_y=provisional.original_y,
        snapped_x=provisional.snapped_x,
        snapped_y=provisional.snapped_y,
        snapped_latitude=provisional.snapped_latitude,
        snapped_longitude=provisional.snapped_longitude,
        nearest_edge_id=provisional.nearest_edge_id,
        snap_distance_m=provisional.snap_distance_m,
        status=validation.status,
        is_valid=validation.is_valid,
        message=validation.message,
        projection_distance_along_edge_m=provisional.projection_distance_along_edge_m,
        projection_fraction=provisional.projection_fraction,
        used_fallback_geometry=provisional.used_fallback_geometry,
        access_geometry_projected=provisional.access_geometry_projected,
        access_geometry_wgs84=provisional.access_geometry_wgs84,
    )


def split_directed_edge_at_point(
    graph: nx.MultiDiGraph,
    edge_id: tuple[Any, Any, Any],
    virtual_node_id: Any,
    snapped_x: float,
    snapped_y: float,
    include_reverse_edge: bool = True,
    endpoint_tolerance_m: float = DEFAULT_ENDPOINT_TOLERANCE_M,
) -> tuple[nx.MultiDiGraph, EdgeSplitResult]:
    """Memecah satu directed edge (dan reverse edge jika dua arah) pada salinan graf baru.

    Tidak pernah memodifikasi graf input secara langsung.
    """
    _ensure_projected_multidigraph(graph)
    u, v, key = edge_id
    if not graph.has_edge(u, v, key):
        raise EdgeSplitError(f"Edge {edge_id} tidak ditemukan pada graf.")

    G_aug: nx.MultiDiGraph = copy.deepcopy(graph)
    fwd_geom, _ = _get_oriented_edge_geometry(G_aug, u, v, G_aug.edges[u, v, key])
    snapped_pt = Point(snapped_x, snapped_y)
    proj_dist_fwd = float(fwd_geom.project(snapped_pt))

    rev_edge_id = _find_matching_reverse_edge(G_aug, edge_id) if include_reverse_edge else None

    fwd_created, fwd_orig_len, fwd_split_len, fwd_at_end = _split_single_directed_edge_chain(
        graph=G_aug,
        edge_id=edge_id,
        ordered_points=[(virtual_node_id, snapped_x, snapped_y, proj_dist_fwd)],
        endpoint_tolerance_m=endpoint_tolerance_m,
    )

    rev_created: list[tuple[Any, Any, Any]] = []
    rev_orig_len: float | None = None
    rev_split_len: float | None = None
    rev_at_end = False

    if rev_edge_id is not None:
        ru, rv, rkey = rev_edge_id
        rev_geom, _ = _get_oriented_edge_geometry(G_aug, ru, rv, G_aug.edges[ru, rv, rkey])
        proj_dist_rev = float(rev_geom.project(snapped_pt))
        rev_created, rev_orig_len, rev_split_len, rev_at_end = _split_single_directed_edge_chain(
            graph=G_aug,
            edge_id=rev_edge_id,
            ordered_points=[(virtual_node_id, snapped_x, snapped_y, proj_dist_rev)],
            endpoint_tolerance_m=endpoint_tolerance_m,
        )

    split_result = EdgeSplitResult(
        original_edge_id=edge_id,
        reverse_edge_id=rev_edge_id,
        virtual_node_ids=[virtual_node_id],
        created_forward_edges=fwd_created,
        created_reverse_edges=rev_created,
        original_forward_length_m=fwd_orig_len,
        split_forward_total_length_m=fwd_split_len,
        original_reverse_length_m=rev_orig_len,
        split_reverse_total_length_m=rev_split_len,
        attached_at_endpoint=(fwd_at_end or rev_at_end),
    )
    return G_aug, split_result


def attach_virtual_node(
    graph: nx.MultiDiGraph,
    snap_result: SnapResult,
    virtual_node_id: Any | None = None,
    include_reverse_edge: bool = True,
    max_snap_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M,
    endpoint_tolerance_m: float = DEFAULT_ENDPOINT_TOLERANCE_M,
) -> tuple[nx.MultiDiGraph, SnapResult, EdgeSplitResult]:
    """Menempelkan satu titik hasil snapping sebagai virtual node pada salinan graf."""
    _ensure_projected_multidigraph(graph)

    validation = validate_snap_result(snap_result, max_snap_distance_m=max_snap_distance_m)
    if not validation.is_valid:
        if validation.status == SNAP_STATUS_EXCEEDS_MAX_DISTANCE:
            raise SnapDistanceExceededError(validation.message)
        raise SnappingError(validation.message)

    assert snap_result.nearest_edge_id is not None
    assert snap_result.snapped_x is not None and snap_result.snapped_y is not None

    vnode_id = (
        virtual_node_id
        if virtual_node_id is not None
        else _allocate_unique_virtual_node_id(graph, snap_result.point_id)
    )

    G_aug, split_result = split_directed_edge_at_point(
        graph=graph,
        edge_id=snap_result.nearest_edge_id,
        virtual_node_id=vnode_id,
        snapped_x=snap_result.snapped_x,
        snapped_y=snap_result.snapped_y,
        include_reverse_edge=include_reverse_edge,
        endpoint_tolerance_m=endpoint_tolerance_m,
    )

    G_aug.nodes[vnode_id]["point_id"] = snap_result.point_id
    G_aug.nodes[vnode_id]["original_latitude"] = snap_result.original_latitude
    G_aug.nodes[vnode_id]["original_longitude"] = snap_result.original_longitude
    G_aug.nodes[vnode_id]["snap_distance_m"] = snap_result.snap_distance_m

    updated_snap = SnapResult(
        point_id=snap_result.point_id,
        original_latitude=snap_result.original_latitude,
        original_longitude=snap_result.original_longitude,
        original_x=snap_result.original_x,
        original_y=snap_result.original_y,
        snapped_x=snap_result.snapped_x,
        snapped_y=snap_result.snapped_y,
        snapped_latitude=snap_result.snapped_latitude,
        snapped_longitude=snap_result.snapped_longitude,
        nearest_edge_id=snap_result.nearest_edge_id,
        snap_distance_m=snap_result.snap_distance_m,
        status=snap_result.status,
        is_valid=snap_result.is_valid,
        message=snap_result.message,
        projection_distance_along_edge_m=snap_result.projection_distance_along_edge_m,
        projection_fraction=snap_result.projection_fraction,
        used_fallback_geometry=snap_result.used_fallback_geometry,
        virtual_node_id=vnode_id,
        access_geometry_projected=snap_result.access_geometry_projected,
        access_geometry_wgs84=snap_result.access_geometry_wgs84,
    )
    return G_aug, updated_snap, split_result


def snap_multiple_points(
    graph: nx.MultiDiGraph,
    points: Sequence[PointInput | Mapping[str, Any]],
    max_snap_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M,
    include_reverse_edge: bool = True,
    endpoint_tolerance_m: float = DEFAULT_ENDPOINT_TOLERANCE_M,
    fail_on_invalid: bool = False,
) -> BatchSnapResult:
    """Melakukan snapping dan pemecahan edge serentak untuk banyak titik pada salinan graf.

    Menangani beberapa titik yang jatuh pada edge yang sama (maupun pasangan reverse edge
    pada jalan dua arah) dalam satu pass terurut tanpa duplikasi edge atau panjang negatif.
    """
    _ensure_projected_multidigraph(graph)

    # Normalisasi input titik
    normalized_points: list[PointInput] = []
    for idx, item in enumerate(points):
        if isinstance(item, PointInput):
            normalized_points.append(item)
        else:
            normalized_points.append(
                PointInput(
                    point_id=str(item.get("point_id", f"point_{idx}")),
                    latitude=item["latitude"],
                    longitude=item["longitude"],
                )
            )

    # 1. Snap seluruh titik terhadap graf asli (belum dimodifikasi)
    raw_snaps: dict[str, SnapResult] = {}
    valid_ids: list[str] = []
    invalid_ids: list[str] = []

    for pt in normalized_points:
        res = snap_point_to_nearest_edge(
            graph=graph,
            latitude=pt.latitude,
            longitude=pt.longitude,
            point_id=pt.point_id,
            max_snap_distance_m=max_snap_distance_m,
        )
        raw_snaps[pt.point_id] = res
        if res.is_valid:
            valid_ids.append(pt.point_id)
        else:
            invalid_ids.append(pt.point_id)
            if fail_on_invalid:
                if res.status == SNAP_STATUS_EXCEEDS_MAX_DISTANCE:
                    raise SnapDistanceExceededError(res.message)
                raise SnappingError(res.message)

    # 2. Siapkan salinan mendalam untuk augmentasi (graf cache tetap utuh)
    G_aug: nx.MultiDiGraph = copy.deepcopy(graph)
    final_snaps: dict[str, SnapResult] = dict(raw_snaps)

    # Kelompokkan titik valid menurut nearest_edge_id
    edge_to_snaps: dict[tuple[Any, Any, Any], list[SnapResult]] = {}
    for pid in valid_ids:
        snap = raw_snaps[pid]
        assert snap.nearest_edge_id is not None
        edge_to_snaps.setdefault(snap.nearest_edge_id, []).append(snap)

    # 3. Pecah per koridor (edge + pasangan reverse edge bila ada) dalam satu pass terurut
    processed_edges: set[tuple[Any, Any, Any]] = set()
    split_records: list[EdgeSplitResult] = []

    for edge_id in list(edge_to_snaps.keys()):
        if edge_id in processed_edges:
            continue

        rev_edge_id = _find_matching_reverse_edge(G_aug, edge_id) if include_reverse_edge else None
        if rev_edge_id in processed_edges:
            rev_edge_id = None

        corridor_snaps: list[SnapResult] = list(edge_to_snaps.get(edge_id, []))
        if rev_edge_id is not None:
            corridor_snaps.extend(edge_to_snaps.get(rev_edge_id, []))

        # Alokasikan virtual_node_id untuk semua titik pada koridor ini
        corridor_vnodes: list[tuple[Any, SnapResult]] = []
        for snap in corridor_snaps:
            vnode_id = _allocate_unique_virtual_node_id(G_aug, snap.point_id)
            assert snap.snapped_x is not None and snap.snapped_y is not None
            G_aug.add_node(
                vnode_id,
                x=float(snap.snapped_x),
                y=float(snap.snapped_y),
                is_virtual=True,
                point_id=snap.point_id,
                original_latitude=snap.original_latitude,
                original_longitude=snap.original_longitude,
                snap_distance_m=snap.snap_distance_m,
            )
            corridor_vnodes.append((vnode_id, snap))
            final_snaps[snap.point_id] = SnapResult(
                point_id=snap.point_id,
                original_latitude=snap.original_latitude,
                original_longitude=snap.original_longitude,
                original_x=snap.original_x,
                original_y=snap.original_y,
                snapped_x=snap.snapped_x,
                snapped_y=snap.snapped_y,
                snapped_latitude=snap.snapped_latitude,
                snapped_longitude=snap.snapped_longitude,
                nearest_edge_id=snap.nearest_edge_id,
                snap_distance_m=snap.snap_distance_m,
                status=snap.status,
                is_valid=snap.is_valid,
                message=snap.message,
                projection_distance_along_edge_m=snap.projection_distance_along_edge_m,
                projection_fraction=snap.projection_fraction,
                used_fallback_geometry=snap.used_fallback_geometry,
                virtual_node_id=vnode_id,
                access_geometry_projected=snap.access_geometry_projected,
                access_geometry_wgs84=snap.access_geometry_wgs84,
            )

        # Urutkan titik sepanjang arah forward edge (u -> v)
        u, v, key = edge_id
        fwd_geom, _ = _get_oriented_edge_geometry(G_aug, u, v, G_aug.edges[u, v, key])
        fwd_ordered = sorted(
            [
                (
                    vnode_id,
                    float(snap.snapped_x),  # type: ignore[arg-type]
                    float(snap.snapped_y),  # type: ignore[arg-type]
                    float(fwd_geom.project(Point(snap.snapped_x, snap.snapped_y))),
                )
                for vnode_id, snap in corridor_vnodes
            ],
            key=lambda item: item[3],
        )

        fwd_created, fwd_orig_len, fwd_split_len, fwd_at_end = _split_single_directed_edge_chain(
            graph=G_aug,
            edge_id=edge_id,
            ordered_points=fwd_ordered,
            endpoint_tolerance_m=endpoint_tolerance_m,
        )
        processed_edges.add(edge_id)

        rev_created: list[tuple[Any, Any, Any]] = []
        rev_orig_len: float | None = None
        rev_split_len: float | None = None
        rev_at_end = False

        if rev_edge_id is not None:
            ru, rv, rkey = rev_edge_id
            rev_geom, _ = _get_oriented_edge_geometry(G_aug, ru, rv, G_aug.edges[ru, rv, rkey])
            rev_ordered = sorted(
                [
                    (
                        vnode_id,
                        float(snap.snapped_x),  # type: ignore[arg-type]
                        float(snap.snapped_y),  # type: ignore[arg-type]
                        float(rev_geom.project(Point(snap.snapped_x, snap.snapped_y))),
                    )
                    for vnode_id, snap in corridor_vnodes
                ],
                key=lambda item: item[3],
            )
            rev_created, rev_orig_len, rev_split_len, rev_at_end = _split_single_directed_edge_chain(
                graph=G_aug,
                edge_id=rev_edge_id,
                ordered_points=rev_ordered,
                endpoint_tolerance_m=endpoint_tolerance_m,
            )
            processed_edges.add(rev_edge_id)

        split_records.append(
            EdgeSplitResult(
                original_edge_id=edge_id,
                reverse_edge_id=rev_edge_id,
                virtual_node_ids=[vn for vn, _ in corridor_vnodes],
                created_forward_edges=fwd_created,
                created_reverse_edges=rev_created,
                original_forward_length_m=fwd_orig_len,
                split_forward_total_length_m=fwd_split_len,
                original_reverse_length_m=rev_orig_len,
                split_reverse_total_length_m=rev_split_len,
                attached_at_endpoint=(fwd_at_end or rev_at_end),
            )
        )

    return BatchSnapResult(
        augmented_graph=G_aug,
        snap_results=final_snaps,
        valid_point_ids=valid_ids,
        invalid_point_ids=invalid_ids,
        split_records=split_records,
    )


# === Fungsi Utilitas Akses (Koordinat Asli <-> Titik Snapped) ===
def get_access_segment(snap_result: SnapResult, role: str = "origin") -> AccessSegment:
    """Mengembalikan segmen akses berarah antara koordinat asli dan titik snapped.

    - role='origin' (restoran): arah koordinat asli -> titik snapped pada jalan.
    - role='destination' (pelanggan): arah titik snapped pada jalan -> koordinat asli.
    """
    if role not in {"origin", "destination"}:
        raise ValueError("Parameter 'role' harus bernilai 'origin' atau 'destination'.")

    geom_proj = snap_result.access_geometry_projected
    geom_wgs84 = snap_result.access_geometry_wgs84

    if role == "destination":
        if isinstance(geom_proj, LineString):
            geom_proj = LineString(list(reversed(list(geom_proj.coords))))
        if isinstance(geom_wgs84, LineString):
            geom_wgs84 = LineString(list(reversed(list(geom_wgs84.coords))))

    return AccessSegment(
        point_id=snap_result.point_id,
        role=role,
        length_m=float(snap_result.snap_distance_m),
        geometry_projected=geom_proj,
        geometry_wgs84=geom_wgs84,
    )


def compute_total_distance_with_access(
    network_distance_m: float,
    origin_snap: SnapResult,
    destination_snap: SnapResult,
    include_access_distance: bool = True,
) -> RouteDistanceBreakdown:
    """Menghitung total jarak perjalanan secara konsisten dengan atau tanpa komponen akses.

    Gunakan fungsi ini untuk seluruh kandidat rute pada order yang sama agar perbandingan
    jarak tetap adil dan konsisten.
    """
    net_dist = float(network_distance_m)
    orig_acc = float(origin_snap.snap_distance_m) if include_access_distance else 0.0
    dest_acc = float(destination_snap.snap_distance_m) if include_access_distance else 0.0
    total_acc = orig_acc + dest_acc

    return RouteDistanceBreakdown(
        network_distance_m=net_dist,
        origin_access_m=orig_acc,
        destination_access_m=dest_acc,
        total_access_m=total_acc,
        total_distance_m=net_dist + total_acc,
        include_access_distance=include_access_distance,
    )


def build_full_route_geometry_wgs84(
    network_route_geometry_wgs84: LineString,
    origin_snap: SnapResult,
    destination_snap: SnapResult,
    include_access_geometry: bool = True,
) -> LineString:
    """Menggabungkan segmen akses asal, geometri rute jaringan, dan segmen akses tujuan (WGS84)."""
    coords = list(network_route_geometry_wgs84.coords)
    if not include_access_geometry:
        return LineString(coords)

    origin_coord = (origin_snap.original_longitude, origin_snap.original_latitude)
    dest_coord = (destination_snap.original_longitude, destination_snap.original_latitude)

    full_coords: list[tuple[float, ...]] = []
    if not coords or coords[0] != origin_coord:
        full_coords.append(origin_coord)
    full_coords.extend(coords)
    if not full_coords or full_coords[-1] != dest_coord:
        full_coords.append(dest_coord)

    return LineString(full_coords)