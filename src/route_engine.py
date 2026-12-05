"""Modul routing untuk jaringan jalan berarah (MultiDiGraph / DiGraph).

Fitur utama:
- Pencarian rute terpendek menggunakan Dijkstra berbasis bobot `length` (meter).
- Pencarian rute alternatif menggunakan Yen's K-Shortest Loopless Paths
  melalui DiGraph turunan yang tetap memetakan `key` edge asli MultiDiGraph.
- Ekstraksi geometri akurat sesuai `key` edge yang terpilih dan terverifikasi orientasinya.
- Validasi ketat integritas path, loopless, arah edge, dan konsistensi jarak.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Hashable, Iterable, List, Optional, Sequence, Tuple, Union

import networkx as nx
from pyproj import CRS

from src.config import (
    DEFAULT_K_CANDIDATES,
    DEFAULT_MAX_ALTERNATIVES,
    DEFAULT_MAX_DETOUR_RATIO,
    DEFAULT_MAX_EDGE_OVERLAP_RATIO,
)

NodeId = Hashable
EdgeKey = Hashable
EdgeRef = Tuple[NodeId, NodeId, EdgeKey]
Coordinate = Tuple[float, float]
DirectedGraph = Union[nx.MultiDiGraph, nx.DiGraph]


class RouteEngineError(Exception):
    """Base exception untuk error pada route_engine."""


class InvalidGraphError(RouteEngineError):
    """Dilempar jika graf kosong, tidak berarah, atau memiliki bobot tidak valid."""


class NodeNotFoundError(RouteEngineError):
    """Dilempar jika node asal atau tujuan tidak ditemukan pada graf."""


class RouteNotFoundError(RouteEngineError):
    """Dilempar jika tidak ada path berarah dari asal ke tujuan."""


@dataclass
class ValidationResult:
    """Hasil validasi sebuah rute."""

    is_valid: bool
    status: str  # "valid" | "invalid"
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RouteResult:
    """Representasi terstruktur untuk satu rute (utama atau alternatif)."""

    route_id: str
    route_name: str
    route_type: str  # "utama" | "alternatif"
    node_path: List[NodeId]
    edge_path: List[EdgeRef]
    geometry: List[Coordinate]
    crs: Optional[str]
    total_distance_m: float
    total_distance_km: float
    edge_count: int
    node_count: int
    detour_distance_m: float
    detour_percentage: float
    edge_overlap_ratio: float
    validation_status: str
    is_valid: bool
    validation_errors: List[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _get_graph_crs_str(graph: DirectedGraph) -> Optional[str]:
    raw_crs = graph.graph.get("crs")
    if raw_crs is None:
        return None
    try:
        return CRS.from_user_input(raw_crs).to_string()
    except Exception:
        return str(raw_crs)


def _validate_graph_and_nodes(
    graph: DirectedGraph,
    origin: NodeId,
    destination: NodeId,
) -> None:
    """Memastikan graf berarah tidak kosong dan node asal/tujuan tersedia."""
    if graph is None or graph.number_of_nodes() == 0:
        raise InvalidGraphError("Graf kosong atau tidak memiliki node.")
    if not graph.is_directed():
        raise InvalidGraphError(
            "Graf harus berarah (DiGraph atau MultiDiGraph). "
            "Graf tidak berarah tidak didukung."
        )
    if origin not in graph:
        raise NodeNotFoundError(f"Node asal '{origin}' tidak ditemukan pada graf.")
    if destination not in graph:
        raise NodeNotFoundError(
            f"Node tujuan '{destination}' tidak ditemukan pada graf."
        )


def _get_edge_data(
    graph: DirectedGraph,
    u: NodeId,
    v: NodeId,
    key: EdgeKey,
) -> dict[str, Any]:
    """Mengambil dictionary atribut edge dari MultiDiGraph atau DiGraph."""
    if isinstance(graph, nx.MultiDiGraph):
        if not graph.has_edge(u, v, key=key):
            raise KeyError(f"Edge ({u}, {v}, key={key}) tidak ditemukan pada MultiDiGraph.")
        return graph.edges[u, v, key]

    if not graph.has_edge(u, v):
        raise KeyError(f"Edge ({u}, {v}) tidak ditemukan pada DiGraph.")
    return graph.edges[u, v]


def _orient_coords_u_to_v(
    coords: List[Coordinate],
    u_data: dict[str, Any],
    v_data: dict[str, Any],
) -> List[Coordinate]:
    """Pastikan urutan koordinat segmen bergerak dari node u menuju node v."""
    if len(coords) < 2:
        return coords
    if not ({"x", "y"}.issubset(u_data) and {"x", "y"}.issubset(v_data)):
        return coords

    ux, uy = float(u_data["x"]), float(u_data["y"])
    vx, vy = float(v_data["x"]), float(v_data["y"])
    start = coords[0]
    end = coords[-1]

    forward_cost = math.hypot(start[0] - ux, start[1] - uy) + math.hypot(end[0] - vx, end[1] - vy)
    reverse_cost = math.hypot(end[0] - ux, end[1] - uy) + math.hypot(start[0] - vx, start[1] - vy)

    if reverse_cost + 1e-9 < forward_cost:
        return list(reversed(coords))
    return coords


def _extract_edge_coords(
    graph: DirectedGraph,
    u: NodeId,
    v: NodeId,
    key: EdgeKey,
) -> List[Coordinate]:
    """Mengekstrak urutan koordinat polyline untuk satu edge berdasarkan key asli."""
    edge_data = _get_edge_data(graph, u, v, key)
    geom = edge_data.get("geometry")
    u_data = graph.nodes[u]
    v_data = graph.nodes[v]

    if geom is not None:
        if hasattr(geom, "coords"):
            raw_coords = [(float(pt[0]), float(pt[1])) for pt in geom.coords]
            return _orient_coords_u_to_v(raw_coords, u_data, v_data)
        if isinstance(geom, (list, tuple)) and len(geom) >= 2:
            raw_coords = [(float(pt[0]), float(pt[1])) for pt in geom]
            return _orient_coords_u_to_v(raw_coords, u_data, v_data)

    if {"x", "y"}.issubset(u_data) and {"x", "y"}.issubset(v_data):
        return [
            (float(u_data["x"]), float(u_data["y"])),
            (float(v_data["x"]), float(v_data["y"])),
        ]

    return []


def _coords_close(a: Coordinate, b: Coordinate, tol: float = 1e-7) -> bool:
    return math.isclose(a[0], b[0], abs_tol=tol) and math.isclose(a[1], b[1], abs_tol=tol)


def extract_route_geometry(
    original_graph: DirectedGraph,
    edge_path: Sequence[EdgeRef],
    node_path: Optional[Sequence[NodeId]] = None,
) -> List[Coordinate]:
    """Memetakan `edge_path` kembali ke polyline geometri pada graf asli."""
    if not edge_path:
        if node_path and len(node_path) == 1:
            n_data = original_graph.nodes.get(node_path[0], {})
            if {"x", "y"}.issubset(n_data):
                return [(float(n_data["x"]), float(n_data["y"]))]
        return []

    polyline: List[Coordinate] = []
    for u, v, key in edge_path:
        segment = _extract_edge_coords(original_graph, u, v, key)
        if not segment:
            continue
        if polyline and _coords_close(polyline[-1], segment[0]):
            polyline.extend(segment[1:])
        else:
            polyline.extend(segment)

    return polyline


def build_routing_digraph(
    graph: DirectedGraph,
    weight: str = "length",
) -> nx.DiGraph:
    """Membangun DiGraph turunan dari MultiDiGraph/DiGraph dengan mempertahankan arah.

    Untuk setiap pasangan berarah (u, v) dengan edge paralel, memilih edge berbobot
    minimum dan menyimpan `original_key` untuk pemetaan kembali ke graf asli.
    """
    if graph is None or graph.number_of_nodes() == 0:
        raise InvalidGraphError("Graf kosong tidak dapat dikonversi menjadi routing DiGraph.")
    if not graph.is_directed():
        raise InvalidGraphError("Graf input harus berarah (DiGraph atau MultiDiGraph).")

    digraph = nx.DiGraph()
    digraph.graph.update(graph.graph)

    for node, attrs in graph.nodes(data=True):
        digraph.add_node(node, **attrs)

    if isinstance(graph, nx.MultiDiGraph):
        edge_iter: Iterable[Tuple[NodeId, NodeId, EdgeKey, dict[str, Any]]] = (
            graph.edges(keys=True, data=True)
        )
    else:
        edge_iter = ((u, v, 0, data) for u, v, data in graph.edges(data=True))

    for u, v, key, data in edge_iter:
        if u == v:
            continue

        raw_weight = data.get(weight)
        if raw_weight is None:
            raise InvalidGraphError(
                f"Edge ({u}, {v}, key={key}) tidak memiliki atribut bobot '{weight}'."
            )

        edge_weight = float(raw_weight)
        if math.isnan(edge_weight) or math.isinf(edge_weight) or edge_weight < 0.0:
            raise InvalidGraphError(
                f"Bobot '{weight}' pada edge ({u}, {v}, key={key}) tidak valid: {raw_weight}."
            )

        if not digraph.has_edge(u, v) or edge_weight < digraph[u][v][weight]:
            digraph.add_edge(
                u,
                v,
                **{
                    weight: edge_weight,
                    "original_key": key,
                    "original_u": u,
                    "original_v": v,
                },
            )

    return digraph


def map_node_path_to_edge_path(
    routing_digraph: nx.DiGraph,
    node_path: Sequence[NodeId],
) -> List[EdgeRef]:
    """Mengonversi urutan node pada routing DiGraph menjadi daftar `(u, v, original_key)`."""
    edge_path: List[EdgeRef] = []
    for u, v in zip(node_path[:-1], node_path[1:]):
        if not routing_digraph.has_edge(u, v):
            raise RouteNotFoundError(
                f"Edge berarah ({u} -> {v}) tidak ditemukan pada routing DiGraph."
            )
        original_key = routing_digraph[u][v].get("original_key", 0)
        edge_path.append((u, v, original_key))
    return edge_path


def calculate_route_distance(
    graph: DirectedGraph,
    edge_path: Sequence[EdgeRef],
    weight: str = "length",
) -> float:
    """Menghitung total jarak rute (meter) dari penjumlahan bobot setiap edge."""
    total_distance = 0.0
    for u, v, key in edge_path:
        edge_data = _get_edge_data(graph, u, v, key)
        raw_weight = edge_data.get(weight)
        if raw_weight is None:
            raise InvalidGraphError(
                f"Edge ({u}, {v}, key={key}) tidak memiliki atribut '{weight}'."
            )
        total_distance += float(raw_weight)
    return total_distance


def calculate_edge_overlap(
    candidate_edge_path: Sequence[EdgeRef],
    reference_edge_path: Sequence[EdgeRef],
    graph: Optional[DirectedGraph] = None,
    weight: str = "length",
    by_length: bool = True,
) -> float:
    """Menghitung rasio overlap edge kandidat terhadap rute referensi (0.0 - 1.0)."""
    if not candidate_edge_path and not reference_edge_path:
        return 1.0
    if not candidate_edge_path or not reference_edge_path:
        return 0.0

    ref_set = set(reference_edge_path)
    shared_edges = [edge for edge in candidate_edge_path if edge in ref_set]

    if not shared_edges:
        return 0.0

    if graph is not None and by_length:
        candidate_total = calculate_route_distance(graph, candidate_edge_path, weight=weight)
        if candidate_total <= 0.0:
            return len(shared_edges) / len(candidate_edge_path)
        shared_total = calculate_route_distance(graph, shared_edges, weight=weight)
        return min(1.0, max(0.0, shared_total / candidate_total))

    return len(shared_edges) / len(candidate_edge_path)


def validate_route(
    original_graph: DirectedGraph,
    node_path: Sequence[NodeId],
    edge_path: Sequence[EdgeRef],
    expected_distance_m: Optional[float] = None,
    weight: str = "length",
    distance_tol: float = 1e-6,
) -> ValidationResult:
    """Memvalidasi integritas struktural dan matematis sebuah rute."""
    errors: List[str] = []

    if not original_graph.is_directed():
        errors.append("Graf referensi bukan graf berarah.")

    if not node_path:
        errors.append("node_path kosong.")
        return ValidationResult(is_valid=False, status="invalid", errors=errors)

    if len(node_path) != len(set(node_path)):
        errors.append("Ditemukan node berulang (rute tidak loopless).")

    if len(edge_path) != len(node_path) - 1:
        errors.append(
            f"Jumlah edge ({len(edge_path)}) tidak sesuai dengan jumlah node ({len(node_path)})."
        )

    computed_distance = 0.0
    for idx, edge in enumerate(edge_path):
        u, v, key = edge
        if idx < len(node_path) - 1:
            expected_u, expected_v = node_path[idx], node_path[idx + 1]
            if u != expected_u or v != expected_v:
                errors.append(
                    f"Edge ke-{idx} ({u} -> {v}) tidak cocok dengan transisi node "
                    f"({expected_u} -> {expected_v})."
                )

        if isinstance(original_graph, nx.MultiDiGraph):
            exists = original_graph.has_edge(u, v, key=key)
        else:
            exists = original_graph.has_edge(u, v)

        if not exists:
            errors.append(
                f"Edge berarah ({u} -> {v}, key={key}) tidak tersedia pada graf asli."
            )
            continue

        edge_data = _get_edge_data(original_graph, u, v, key)
        raw_weight = edge_data.get(weight)
        if raw_weight is None:
            errors.append(f"Edge ({u} -> {v}, key={key}) tidak memiliki atribut '{weight}'.")
        else:
            computed_distance += float(raw_weight)

    if expected_distance_m is not None and not errors:
        if not math.isclose(
            computed_distance,
            float(expected_distance_m),
            rel_tol=distance_tol,
            abs_tol=distance_tol,
        ):
            errors.append(
                f"Jarak teragregasi ({expected_distance_m:.6f} m) tidak sama dengan "
                f"penjumlahan bobot edge ({computed_distance:.6f} m)."
            )

    is_valid = len(errors) == 0
    return ValidationResult(
        is_valid=is_valid,
        status="valid" if is_valid else "invalid",
        errors=errors,
    )


def _build_route_result(
    original_graph: DirectedGraph,
    routing_digraph: nx.DiGraph,
    node_path: List[NodeId],
    route_id: str,
    route_name: str,
    route_type: str,
    primary_distance_m: Optional[float] = None,
    primary_edge_path: Optional[Sequence[EdgeRef]] = None,
    weight: str = "length",
    overlap_by_length: bool = True,
) -> RouteResult:
    """Menyusun objek RouteResult lengkap beserta validasi dan geometri."""
    edge_path = map_node_path_to_edge_path(routing_digraph, node_path)
    total_distance_m = calculate_route_distance(original_graph, edge_path, weight=weight)
    geometry = extract_route_geometry(original_graph, edge_path, node_path=node_path)

    if route_type == "utama" or primary_distance_m is None:
        detour_distance_m = 0.0
        detour_percentage = 0.0
        edge_overlap_ratio = 1.0
    else:
        detour_distance_m = max(0.0, total_distance_m - primary_distance_m)
        if primary_distance_m > 0.0:
            detour_percentage = (detour_distance_m / primary_distance_m) * 100.0
        else:
            detour_percentage = 0.0
        edge_overlap_ratio = calculate_edge_overlap(
            candidate_edge_path=edge_path,
            reference_edge_path=primary_edge_path or [],
            graph=original_graph,
            weight=weight,
            by_length=overlap_by_length,
        )

    validation = validate_route(
        original_graph=original_graph,
        node_path=node_path,
        edge_path=edge_path,
        expected_distance_m=total_distance_m,
        weight=weight,
    )

    return RouteResult(
        route_id=route_id,
        route_name=route_name,
        route_type=route_type,
        node_path=list(node_path),
        edge_path=edge_path,
        geometry=geometry,
        crs=_get_graph_crs_str(original_graph),
        total_distance_m=round(total_distance_m, 4),
        total_distance_km=round(total_distance_m / 1000.0, 6),
        edge_count=len(edge_path),
        node_count=len(node_path),
        detour_distance_m=round(detour_distance_m, 4),
        detour_percentage=round(detour_percentage, 2),
        edge_overlap_ratio=round(edge_overlap_ratio, 4),
        validation_status=validation.status,
        is_valid=validation.is_valid,
        validation_errors=validation.errors,
    )


def calculate_shortest_route(
    graph: DirectedGraph,
    origin: NodeId,
    destination: NodeId,
    weight: str = "length",
    routing_digraph: Optional[nx.DiGraph] = None,
) -> RouteResult:
    """Menghitung rute utama terpendek dengan algoritma Dijkstra pada graf berarah."""
    _validate_graph_and_nodes(graph, origin, destination)

    digraph = routing_digraph if routing_digraph is not None else build_routing_digraph(graph, weight=weight)

    try:
        node_path = nx.dijkstra_path(digraph, source=origin, target=destination, weight=weight)
    except nx.NetworkXNoPath as exc:
        raise RouteNotFoundError(
            f"Tidak ditemukan rute berarah dari '{origin}' ke '{destination}'."
        ) from exc

    return _build_route_result(
        original_graph=graph,
        routing_digraph=digraph,
        node_path=node_path,
        route_id="route_primary",
        route_name="Rute Utama (Dijkstra)",
        route_type="utama",
        weight=weight,
    )


def calculate_alternative_routes(
    graph: DirectedGraph,
    origin: NodeId,
    destination: NodeId,
    primary_route: Optional[RouteResult] = None,
    max_alternatives: int = DEFAULT_MAX_ALTERNATIVES,
    k_candidates: int = DEFAULT_K_CANDIDATES,
    max_overlap_ratio: float = DEFAULT_MAX_EDGE_OVERLAP_RATIO,
    max_detour_ratio: float = DEFAULT_MAX_DETOUR_RATIO,
    weight: str = "length",
    overlap_by_length: bool = True,
    routing_digraph: Optional[nx.DiGraph] = None,
) -> List[RouteResult]:
    """Menghitung rute alternatif menggunakan Yen's K-Shortest Loopless Paths."""
    _validate_graph_and_nodes(graph, origin, destination)

    if max_alternatives <= 0 or k_candidates <= 0 or origin == destination:
        return []
    if not (0.0 <= max_overlap_ratio <= 1.0):
        raise ValueError("max_overlap_ratio harus berada di rentang [0.0, 1.0].")
    if max_detour_ratio < 1.0:
        raise ValueError("max_detour_ratio harus lebih besar atau sama dengan 1.0.")

    digraph = routing_digraph if routing_digraph is not None else build_routing_digraph(graph, weight=weight)

    if primary_route is None:
        primary_route = calculate_shortest_route(
            graph=graph,
            origin=origin,
            destination=destination,
            weight=weight,
            routing_digraph=digraph,
        )

    primary_distance_m = primary_route.total_distance_m
    max_allowed_distance_m = primary_distance_m * max_detour_ratio

    alternatives: List[RouteResult] = []
    seen_edge_paths = {tuple(primary_route.edge_path)}

    try:
        path_generator = nx.shortest_simple_paths(
            digraph,
            source=origin,
            target=destination,
            weight=weight,
        )

        for candidate_nodes in itertools.islice(path_generator, k_candidates + 1):
            if len(alternatives) >= max_alternatives:
                break

            if len(candidate_nodes) != len(set(candidate_nodes)):
                continue

            candidate_edge_path = map_node_path_to_edge_path(digraph, candidate_nodes)
            edge_signature = tuple(candidate_edge_path)

            if edge_signature in seen_edge_paths:
                continue

            candidate_distance_m = calculate_route_distance(
                graph, candidate_edge_path, weight=weight
            )

            if primary_distance_m > 0.0 and candidate_distance_m > max_allowed_distance_m:
                break

            overlap_with_primary = calculate_edge_overlap(
                candidate_edge_path=candidate_edge_path,
                reference_edge_path=primary_route.edge_path,
                graph=graph,
                weight=weight,
                by_length=overlap_by_length,
            )
            if overlap_with_primary > max_overlap_ratio:
                continue

            too_similar_to_selected = any(
                calculate_edge_overlap(
                    candidate_edge_path=candidate_edge_path,
                    reference_edge_path=selected.edge_path,
                    graph=graph,
                    weight=weight,
                    by_length=overlap_by_length,
                )
                > max_overlap_ratio
                for selected in alternatives
            )
            if too_similar_to_selected:
                continue

            alt_idx = len(alternatives) + 1
            route_result = _build_route_result(
                original_graph=graph,
                routing_digraph=digraph,
                node_path=list(candidate_nodes),
                route_id=f"route_alt_{alt_idx}",
                route_name=f"Alternatif #{alt_idx}",
                route_type="alternatif",
                primary_distance_m=primary_distance_m,
                primary_edge_path=primary_route.edge_path,
                weight=weight,
                overlap_by_length=overlap_by_length,
            )

            if route_result.is_valid:
                alternatives.append(route_result)
                seen_edge_paths.add(edge_signature)

    except nx.NetworkXNoPath:
        return []

    return alternatives


def calculate_routes(
    graph: DirectedGraph,
    origin: NodeId,
    destination: NodeId,
    max_alternatives: int = DEFAULT_MAX_ALTERNATIVES,
    k_candidates: int = DEFAULT_K_CANDIDATES,
    max_overlap_ratio: float = DEFAULT_MAX_EDGE_OVERLAP_RATIO,
    max_detour_ratio: float = DEFAULT_MAX_DETOUR_RATIO,
    weight: str = "length",
    overlap_by_length: bool = True,
) -> List[RouteResult]:
    """Fungsi orkestrasi: mengembalikan daftar `[rute_utama, *rute_alternatif]`."""
    _validate_graph_and_nodes(graph, origin, destination)
    digraph = build_routing_digraph(graph, weight=weight)

    primary = calculate_shortest_route(
        graph=graph,
        origin=origin,
        destination=destination,
        weight=weight,
        routing_digraph=digraph,
    )
    alternatives = calculate_alternative_routes(
        graph=graph,
        origin=origin,
        destination=destination,
        primary_route=primary,
        max_alternatives=max_alternatives,
        k_candidates=k_candidates,
        max_overlap_ratio=max_overlap_ratio,
        max_detour_ratio=max_detour_ratio,
        weight=weight,
        overlap_by_length=overlap_by_length,
        routing_digraph=digraph,
    )
    return [primary, *alternatives]