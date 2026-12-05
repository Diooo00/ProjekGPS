"""Konversi, validasi, proyeksi, dan inspeksi graf jaringan jalan berarah (MultiDiGraph)."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

import networkx as nx
import osmnx as ox
from pyproj import CRS, Geod
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

from src.config import CRS_FALLBACK_METRIC, CRS_WGS84

# Atribut edge penting yang selalu dipertahankan saat tersedia pada data OSM
IMPORTANT_EDGE_ATTRIBUTES: tuple[str, ...] = (
    "osmid",
    "highway",
    "name",
    "maxspeed",
    "oneway",
    "length",
    "geometry",
    "lanes",
    "ref",
    "bridge",
    "tunnel",
    "access",
)

_WGS84_GEOD = Geod(ellps="WGS84")


# === Hierarki Error Spesifik Graph Builder ===
class GraphBuilderError(Exception):
    """Base exception untuk seluruh error pada modul graph_builder."""


class InvalidGraphTypeError(GraphBuilderError):
    """Error saat input bukan networkx.MultiDiGraph."""


class EmptyGraphError(GraphBuilderError):
    """Error saat graf tidak memiliki node atau edge yang valid."""


class InvalidNodeCoordinatesError(GraphBuilderError):
    """Error saat node tidak memiliki koordinat x/y numerik yang valid."""


class GraphProjectionError(GraphBuilderError):
    """Error saat proyeksi graf ke CRS metrik gagal dilakukan."""


# === Struktur Data Output ===
@dataclass(frozen=True)
class GraphValidationResult:
    """Hasil pemeriksaan kelayakan graf jaringan jalan berarah."""

    is_valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing_coord_nodes: list[Any] = field(default_factory=list)
    invalid_length_edges: list[tuple[Any, Any, Any]] = field(default_factory=list)
    weakly_connected_components: int = 0
    strongly_connected_components: int = 0


@dataclass(frozen=True)
class GraphSummary:
    """Ringkasan statistik topologi, koordinat, dan panjang ruas graf."""

    node_count: int
    edge_count: int
    crs: str
    is_projected: bool
    weakly_connected_components: int
    strongly_connected_components: int
    largest_wcc_nodes: int
    largest_scc_nodes: int
    bounds: tuple[float, float, float, float] | None  # (min_x, min_y, max_x, max_y)
    total_length_m: float
    min_edge_length_m: float | None
    max_edge_length_m: float | None
    oneway_edge_count: int


@dataclass(frozen=True)
class ReachabilityResult:
    """Hasil pengujian keterjangkauan dari node asal ke node tujuan pada graf berarah."""

    reachable: bool
    source: Any
    target: Any
    hop_count: int | None
    reason: str


# === Fungsi Utilitas Internal ===
def _ensure_multidigraph(graph: Any) -> None:
    """Memastikan objek input adalah networkx.MultiDiGraph."""
    if not isinstance(graph, nx.MultiDiGraph):
        raise InvalidGraphTypeError(
            f"Graf jaringan jalan harus bertipe networkx.MultiDiGraph, bukan {type(graph).__name__}."
        )


def _is_finite_number(value: Any) -> bool:
    """Memeriksa apakah nilai numerik valid (bukan bool, None, NaN, atau inf)."""
    if isinstance(value, bool) or value is None:
        return False
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(num)


def _parse_crs(graph: nx.MultiDiGraph) -> CRS:
    """Membaca CRS graf dari metadata graph.graph['crs']; default ke EPSG:4326."""
    raw_crs = graph.graph.get("crs", CRS_WGS84)
    if isinstance(raw_crs, CRS):
        return raw_crs
    try:
        return CRS.from_user_input(raw_crs)
    except Exception:
        return CRS.from_user_input(CRS_WGS84)


def _compute_edge_length_meters(
    u_data: dict[str, Any],
    v_data: dict[str, Any],
    edge_data: dict[str, Any],
    is_projected: bool,
) -> float:
    """Menghitung panjang edge dalam meter dari geometry LineString atau koordinat node (u, v)."""
    geom: BaseGeometry | None = edge_data.get("geometry")

    if isinstance(geom, LineString) and not geom.is_empty and len(geom.coords) >= 2:
        if is_projected:
            return float(geom.length)
        return float(abs(_WGS84_GEOD.geometry_length(geom)))

    ux, uy = float(u_data["x"]), float(u_data["y"])
    vx, vy = float(v_data["x"]), float(v_data["y"])

    if is_projected:
        return float(math.hypot(vx - ux, vy - uy))

    _, _, dist_m = _WGS84_GEOD.inv(ux, uy, vx, vy)
    return float(abs(dist_m))


def _is_oneway_flag(value: Any) -> bool:
    """Menafsirkan atribut oneway OSM menjadi boolean secara aman."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1", "-1"}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1
    return False


# === Fungsi Publik Utama ===
def validate_road_graph(graph: nx.MultiDiGraph) -> GraphValidationResult:
    """Memeriksa kelayakan struktur, koordinat node, panjang edge, dan konektivitas graf berarah."""
    errors: list[str] = []
    warnings: list[str] = []
    missing_coord_nodes: list[Any] = []
    invalid_length_edges: list[tuple[Any, Any, Any]] = []

    if not isinstance(graph, nx.MultiDiGraph):
        return GraphValidationResult(
            is_valid=False,
            errors=[
                f"Graf harus bertipe networkx.MultiDiGraph (bukan {type(graph).__name__}) "
                "agar arah jalan satu arah tetap terjaga."
            ],
        )

    if graph.number_of_nodes() == 0:
        errors.append("Graf kosong: tidak memiliki simpul (node).")
    if graph.number_of_edges() == 0:
        errors.append("Graf kosong: tidak memiliki ruas jalan (edge).")

    for node_id, data in graph.nodes(data=True):
        if not (_is_finite_number(data.get("x")) and _is_finite_number(data.get("y"))):
            missing_coord_nodes.append(node_id)

    if missing_coord_nodes:
        errors.append(
            f"Ditemukan {len(missing_coord_nodes)} simpul tanpa koordinat x/y yang valid."
        )

    for u, v, key, data in graph.edges(keys=True, data=True):
        length_val = data.get("length")
        if not _is_finite_number(length_val) or float(length_val) <= 0.0:
            invalid_length_edges.append((u, v, key))

    if invalid_length_edges:
        errors.append(
            f"Ditemukan {len(invalid_length_edges)} ruas jalan dengan atribut 'length' "
            "hilang, bukan angka, atau bernilai <= 0 meter."
        )

    wcc_count = nx.number_weakly_connected_components(graph) if graph.number_of_nodes() > 0 else 0
    scc_count = nx.number_strongly_connected_components(graph) if graph.number_of_nodes() > 0 else 0

    if wcc_count > 1:
        warnings.append(
            f"Graf memiliki {wcc_count} komponen terpisah (weakly connected components). "
            "Beberapa pasangan lokasi mungkin tidak saling terhubung."
        )
    if scc_count > 1 and graph.number_of_nodes() > 0:
        warnings.append(
            f"Graf memiliki {scc_count} strongly connected components karena pembatasan jalan satu arah."
        )

    return GraphValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        missing_coord_nodes=missing_coord_nodes,
        invalid_length_edges=invalid_length_edges,
        weakly_connected_components=wcc_count,
        strongly_connected_components=scc_count,
    )


def prepare_road_graph(
    raw_graph: nx.MultiDiGraph,
    drop_nodes_without_coords: bool = False,
    drop_zero_length_edges: bool = True,
    keep_largest_wcc: bool = False,
) -> nx.MultiDiGraph:
    """Menyiapkan salinan graf MultiDiGraph berarah agar siap dipakai oleh algoritma rute.

    - Tidak pernah memodifikasi `raw_graph` secara langsung (melakukan deep copy).
    - Mempertahankan arah edge (tidak diubah menjadi undirected) dan atribut penting OSM.
    - Memastikan seluruh edge memiliki atribut `length` numerik dalam meter (> 0).
    - Secara opsional dapat membuang node tanpa koordinat, edge berpanjang 0, atau
      menyimpan hanya weakly connected component terbesar.
    """
    _ensure_multidigraph(raw_graph)

    if raw_graph.number_of_nodes() == 0 or raw_graph.number_of_edges() == 0:
        raise EmptyGraphError("Graf input kosong (tidak memiliki node atau edge).")

    # Salinan mendalam agar graf pada cache Streamlit/OSMnx tidak pernah bermutasi
    G: nx.MultiDiGraph = copy.deepcopy(raw_graph)

    crs_obj = _parse_crs(G)
    G.graph["crs"] = crs_obj.to_string()
    is_projected = bool(crs_obj.is_projected)

    # 1. Validasi / pembersihan koordinat node
    invalid_nodes = [
        node_id
        for node_id, data in G.nodes(data=True)
        if not (_is_finite_number(data.get("x")) and _is_finite_number(data.get("y")))
    ]
    if invalid_nodes:
        if drop_nodes_without_coords:
            G.remove_nodes_from(invalid_nodes)
        else:
            raise InvalidNodeCoordinatesError(
                f"Terdapat {len(invalid_nodes)} simpul tanpa koordinat x/y valid "
                f"(contoh: {invalid_nodes[:5]})."
            )

    for _, data in G.nodes(data=True):
        data["x"] = float(data["x"])
        data["y"] = float(data["y"])

    # 2. Normalisasi atribut `length` dan pertahankan arah serta atribut OSM penting
    recomputed_edges = 0
    edges_to_remove: list[tuple[Any, Any, Any]] = []

    for u, v, key, data in G.edges(keys=True, data=True):
        raw_len = data.get("length")
        if _is_finite_number(raw_len) and float(raw_len) > 0.0:
            data["length"] = float(raw_len)
        else:
            computed_len = _compute_edge_length_meters(
                u_data=G.nodes[u],
                v_data=G.nodes[v],
                edge_data=data,
                is_projected=is_projected,
            )
            if computed_len > 0.0:
                data["length"] = float(computed_len)
                recomputed_edges += 1
            elif drop_zero_length_edges:
                edges_to_remove.append((u, v, key))
            else:
                raise GraphBuilderError(
                    f"Edge ({u}, {v}, {key}) memiliki panjang 0 meter dan tidak dapat dihitung ulang."
                )

        # Pastikan geometry valid jika ada; jika rusak/bukan LineString, buat garis lurus u -> v
        geom = data.get("geometry")
        if geom is not None and not (isinstance(geom, LineString) and not geom.is_empty):
            data["geometry"] = LineString(
                [(G.nodes[u]["x"], G.nodes[u]["y"]), (G.nodes[v]["x"], G.nodes[v]["y"])]
            )

    if edges_to_remove:
        G.remove_edges_from(edges_to_remove)

    # 3. Opsional: pertahankan komponen terbesar (tetap sebagai subgraph berarah)
    dropped_component_nodes = 0
    if keep_largest_wcc and G.number_of_nodes() > 0:
        wccs = list(nx.weakly_connected_components(G))
        if len(wccs) > 1:
            largest_nodes = max(wccs, key=len)
            dropped_component_nodes = G.number_of_nodes() - len(largest_nodes)
            G = G.subgraph(largest_nodes).copy()

    # Hapus node terisolasi tanpa edge jika sebelumnya ada edge yang dibuang
    if edges_to_remove or invalid_nodes:
        isolated = list(nx.isolates(G))
        if isolated:
            G.remove_nodes_from(isolated)

    if G.number_of_nodes() == 0 or G.number_of_edges() == 0:
        raise EmptyGraphError("Graf menjadi kosong setelah proses pembersihan node/edge tidak valid.")

    G.graph["preparation_info"] = {
        "recomputed_length_edges": recomputed_edges,
        "removed_zero_length_edges": len(edges_to_remove),
        "removed_invalid_coord_nodes": len(invalid_nodes) if drop_nodes_without_coords else 0,
        "removed_disconnected_nodes": dropped_component_nodes,
        "preserved_attributes": list(IMPORTANT_EDGE_ATTRIBUTES),
    }

    return G


def project_road_graph(
    graph: nx.MultiDiGraph,
    target_crs: str | CRS | None = None,
) -> nx.MultiDiGraph:
    """Memproyeksikan salinan graf MultiDiGraph ke CRS metrik lokal (UTM) atau CRS target.

    Tidak mengubah graf input secara langsung.
    """
    _ensure_multidigraph(graph)

    if graph.number_of_nodes() == 0 or graph.number_of_edges() == 0:
        raise EmptyGraphError("Tidak dapat memproyeksikan graf yang kosong.")

    validation = validate_road_graph(graph)
    if validation.missing_coord_nodes:
        raise InvalidNodeCoordinatesError(
            "Graf memiliki node tanpa koordinat x/y valid sehingga tidak dapat diproyeksikan."
        )

    G_copy: nx.MultiDiGraph = copy.deepcopy(graph)
    current_crs = _parse_crs(G_copy)
    G_copy.graph["crs"] = current_crs.to_string()

    # Jika sudah berada pada target_crs yang diminta, kembalikan salinan langsung
    if target_crs is not None:
        target_crs_obj = CRS.from_user_input(target_crs)
        if not target_crs_obj.is_projected:
            raise GraphProjectionError(
                f"CRS target '{target_crs_obj.to_string()}' bukan CRS metrik/terproyeksi."
            )
        if current_crs == target_crs_obj:
            return G_copy
        try:
            projected = ox.project_graph(G_copy, to_crs=target_crs_obj)
            projected.graph["crs"] = CRS.from_user_input(projected.graph["crs"]).to_string()
            return projected
        except Exception as exc:
            raise GraphProjectionError(
                f"Gagal memproyeksikan graf ke CRS '{target_crs_obj.to_string()}': {exc}"
            ) from exc

    # Jika target_crs=None dan graf sudah terproyeksi metrik, kembalikan salinannya
    if current_crs.is_projected:
        return G_copy

    # Estimasi otomatis UTM lokal melalui OSMnx, dengan fallback ke CRS_FALLBACK_METRIC
    try:
        projected = ox.project_graph(G_copy)
        projected.graph["crs"] = CRS.from_user_input(projected.graph["crs"]).to_string()
        return projected
    except Exception:
        try:
            projected = ox.project_graph(G_copy, to_crs=CRS_FALLBACK_METRIC)
            projected.graph["crs"] = CRS.from_user_input(projected.graph["crs"]).to_string()
            return projected
        except Exception as exc:
            raise GraphProjectionError(
                f"Gagal memproyeksikan graf ke UTM lokal maupun fallback '{CRS_FALLBACK_METRIC}': {exc}"
            ) from exc


def get_graph_summary(graph: nx.MultiDiGraph) -> GraphSummary:
    """Menghitung statistik topologi, konektivitas, rentang koordinat, dan panjang ruas graf."""
    _ensure_multidigraph(graph)

    crs_obj = _parse_crs(graph)
    node_count = graph.number_of_nodes()
    edge_count = graph.number_of_edges()

    if node_count == 0:
        return GraphSummary(
            node_count=0,
            edge_count=0,
            crs=crs_obj.to_string(),
            is_projected=bool(crs_obj.is_projected),
            weakly_connected_components=0,
            strongly_connected_components=0,
            largest_wcc_nodes=0,
            largest_scc_nodes=0,
            bounds=None,
            total_length_m=0.0,
            min_edge_length_m=None,
            max_edge_length_m=None,
            oneway_edge_count=0,
        )

    xs = [float(d["x"]) for _, d in graph.nodes(data=True) if _is_finite_number(d.get("x"))]
    ys = [float(d["y"]) for _, d in graph.nodes(data=True) if _is_finite_number(d.get("y"))]
    bounds = (min(xs), min(ys), max(xs), max(ys)) if xs and ys else None

    wccs = list(nx.weakly_connected_components(graph))
    sccs = list(nx.strongly_connected_components(graph))

    lengths: list[float] = []
    oneway_count = 0
    for _, _, _, data in graph.edges(keys=True, data=True):
        val = data.get("length")
        if _is_finite_number(val) and float(val) > 0.0:
            lengths.append(float(val))
        if _is_oneway_flag(data.get("oneway")):
            oneway_count += 1

    return GraphSummary(
        node_count=node_count,
        edge_count=edge_count,
        crs=crs_obj.to_string(),
        is_projected=bool(crs_obj.is_projected),
        weakly_connected_components=len(wccs),
        strongly_connected_components=len(sccs),
        largest_wcc_nodes=max((len(c) for c in wccs), default=0),
        largest_scc_nodes=max((len(c) for c in sccs), default=0),
        bounds=bounds,
        total_length_m=float(sum(lengths)),
        min_edge_length_m=min(lengths) if lengths else None,
        max_edge_length_m=max(lengths) if lengths else None,
        oneway_edge_count=oneway_count,
    )


def check_reachability(
    graph: nx.MultiDiGraph,
    source: Any,
    target: Any,
) -> ReachabilityResult:
    """Menguji apakah simpul tujuan dapat dicapai dari simpul asal mengikuti arah edge graf."""
    _ensure_multidigraph(graph)

    if graph.number_of_nodes() == 0:
        return ReachabilityResult(
            reachable=False,
            source=source,
            target=target,
            hop_count=None,
            reason="Graf jaringan jalan kosong.",
        )

    if source not in graph:
        return ReachabilityResult(
            reachable=False,
            source=source,
            target=target,
            hop_count=None,
            reason=f"Simpul asal '{source}' tidak ditemukan pada graf.",
        )

    if target not in graph:
        return ReachabilityResult(
            reachable=False,
            source=source,
            target=target,
            hop_count=None,
            reason=f"Simpul tujuan '{target}' tidak ditemukan pada graf.",
        )

    if source == target:
        return ReachabilityResult(
            reachable=True,
            source=source,
            target=target,
            hop_count=0,
            reason="Simpul asal dan tujuan identik.",
        )

    if nx.has_path(graph, source, target):
        hop_count = int(nx.shortest_path_length(graph, source=source, target=target))
        return ReachabilityResult(
            reachable=True,
            source=source,
            target=target,
            hop_count=hop_count,
            reason=f"Terdapat lintasan berarah dari '{source}' ke '{target}' ({hop_count} segmen).",
        )

    # Bedakan penyebab: terpisah secara komponen (WCC) vs terhalang arah jalan satu arah
    undirected_reachable = nx.has_path(graph.to_undirected(as_view=True), source, target)
    if undirected_reachable:
        reason = (
            f"Simpul '{target}' berada pada komponen jaringan yang sama dengan '{source}', "
            "tetapi tidak dapat dicapai karena arah jalan satu arah (one-way)."
        )
    else:
        reason = (
            f"Simpul '{source}' dan '{target}' berada pada komponen graf yang terpisah "
            "(tidak terhubung oleh ruas jalan mana pun)."
        )

    return ReachabilityResult(
        reachable=False,
        source=source,
        target=target,
        hop_count=None,
        reason=reason,
    )