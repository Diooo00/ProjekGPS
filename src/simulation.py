"""Modul domain simulasi pengantaran makanan berbasis Edge Snapping dan Graf Berarah.

Kontrak CRS terpadu:
- Koordinat publik (Restaurant.x/y, CustomerPoint.original_coords, snapped_coords,
  dan geometry rute pada DeliveryOrder) selalu disimpan dalam `source_crs` (default EPSG:4326).
- Operasi spasial presisi (proyeksi ortogonal edge snapping, jarak snap dalam meter,
  dan virtual split node) dilakukan pada CRS metrik milik `graph` (`graph.graph["crs"]`).
"""

from __future__ import annotations

import math
import random
import uuid
import weakref
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple, Union

import networkx as nx
from pyproj import CRS, Transformer
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import substring
from shapely.strtree import STRtree

from src.config import (
    CRS_WGS84,
    DEFAULT_K_CANDIDATES,
    DEFAULT_MAX_ALTERNATIVES,
    DEFAULT_MAX_DETOUR_RATIO,
    DEFAULT_MAX_EDGE_OVERLAP_RATIO,
    DEFAULT_MAX_SAMPLING_ATTEMPTS,
    DEFAULT_MAX_SNAP_DISTANCE_M,
    DEFAULT_MIN_SEPARATION_M,
    REVERSE_EDGE_MATCH_TOLERANCE_M,
    SNAP_ENDPOINT_EPSILON_M,
)
from src.route_engine import RouteEngineError, RouteResult, calculate_routes

PolygonLike = Union[Polygon, MultiPolygon, Sequence[Tuple[float, float]]]


# ---------------------------------------------------------------------------
# Model Data Domain
# ---------------------------------------------------------------------------

def _normalize_source(raw: Any) -> Literal["osm", "manual"]:
    return "osm" if str(raw).strip().lower() == "osm" else "manual"


def _to_tuple_2(val: Any) -> Optional[Tuple[float, float]]:
    if val is None or len(val) < 2:
        return None
    return (float(val[0]), float(val[1]))


def _to_edge_tuple(val: Any) -> Optional[Tuple[Any, Any, Any]]:
    if val is None or len(val) < 3:
        return None
    return (val[0], val[1], val[2])


@dataclass
class Restaurant:
    restaurant_id: str
    name: str
    x: float  # lon (EPSG:4326)
    y: float  # lat (EPSG:4326)
    source: Literal["osm", "manual"] = "manual"
    amenity: str = "restaurant"
    snapped_node: Optional[Any] = None
    snapped_edge: Optional[Tuple[Any, Any, Any]] = None
    snapped_coords: Optional[Tuple[float, float]] = None
    snapped_projected_coords: Optional[Tuple[float, float]] = None
    snap_distance_m: Optional[float] = None
    snap_position_m: Optional[float] = None
    is_valid: bool = True
    status: str = "valid"
    rejection_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["lon"] = self.x
        data["lat"] = self.y
        return data

    @classmethod
    def from_dict(cls, data: Union["Restaurant", Dict[str, Any]]) -> "Restaurant":
        if isinstance(data, cls):
            return data
        rx = data.get("x", data.get("lon"))
        ry = data.get("y", data.get("lat"))
        if rx is None or ry is None:
            raise ValueError("Data restoran tidak memiliki koordinat x/y atau lon/lat.")
        return cls(
            restaurant_id=str(data.get("restaurant_id") or f"REST_{uuid.uuid4().hex[:6].upper()}"),
            name=str(data.get("name") or "Restoran"),
            x=float(rx),
            y=float(ry),
            source=_normalize_source(data.get("source", "manual")),
            amenity=str(data.get("amenity") or "restaurant"),
            snapped_node=data.get("snapped_node"),
            snapped_edge=_to_edge_tuple(data.get("snapped_edge")),
            snapped_coords=_to_tuple_2(data.get("snapped_coords")),
            snapped_projected_coords=_to_tuple_2(data.get("snapped_projected_coords")),
            snap_distance_m=(
                float(data["snap_distance_m"]) if data.get("snap_distance_m") is not None else None
            ),
            snap_position_m=(
                float(data["snap_position_m"]) if data.get("snap_position_m") is not None else None
            ),
            is_valid=bool(data.get("is_valid", True)),
            status=str(data.get("status") or "valid"),
            rejection_reason=data.get("rejection_reason"),
        )


@dataclass
class CustomerPoint:
    customer_id: str
    original_coords: Tuple[float, float]  # (lon, lat) EPSG:4326
    snapped_node: Optional[Any] = None
    snapped_edge: Optional[Tuple[Any, Any, Any]] = None
    snapped_coords: Optional[Tuple[float, float]] = None
    snapped_projected_coords: Optional[Tuple[float, float]] = None
    snap_distance_m: Optional[float] = None
    snap_position_m: Optional[float] = None
    is_valid: bool = False
    status: str = "pending"  # "valid" | "rejected_outside_polygon" | "rejected_too_far_from_road" | "rejected_no_graph"
    rejection_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Union["CustomerPoint", Dict[str, Any]]) -> "CustomerPoint":
        if isinstance(data, cls):
            return data
        orig = _to_tuple_2(data.get("original_coords"))
        if orig is None:
            raise ValueError("Data pelanggan tidak memiliki `original_coords`.")
        return cls(
            customer_id=str(data.get("customer_id") or f"CUST_{uuid.uuid4().hex[:6].upper()}"),
            original_coords=orig,
            snapped_node=data.get("snapped_node"),
            snapped_edge=_to_edge_tuple(data.get("snapped_edge")),
            snapped_coords=_to_tuple_2(data.get("snapped_coords")),
            snapped_projected_coords=_to_tuple_2(data.get("snapped_projected_coords")),
            snap_distance_m=(
                float(data["snap_distance_m"]) if data.get("snap_distance_m") is not None else None
            ),
            snap_position_m=(
                float(data["snap_position_m"]) if data.get("snap_position_m") is not None else None
            ),
            is_valid=bool(data.get("is_valid", False)),
            status=str(data.get("status") or "pending"),
            rejection_reason=data.get("rejection_reason"),
        )


@dataclass
class DeliveryOrder:
    order_id: str
    restaurant: Restaurant
    customer: CustomerPoint
    primary_route: Optional[Dict[str, Any]] = None
    alternative_routes: List[Dict[str, Any]] = field(default_factory=list)
    status: str = "pending"  # "success" | "invalid_restaurant" | "invalid_customer" | "route_not_found" | "error"
    error_message: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order_id": self.order_id,
            "restaurant": self.restaurant.to_dict(),
            "customer": self.customer.to_dict(),
            "primary_route": self.primary_route,
            "alternative_routes": self.alternative_routes,
            "status": self.status,
            "error_message": self.error_message,
            "metadata": self.metadata,
        }


# ---------------------------------------------------------------------------
# Utilitas CRS & Indeks Spasial Edge (STRtree)
# ---------------------------------------------------------------------------

@dataclass
class _EdgeSpatialEntry:
    u: Any
    v: Any
    key: Any
    line: LineString
    length_m: float


@dataclass
class _EdgeSpatialIndex:
    entries: List[_EdgeSpatialEntry]
    tree: Optional[STRtree]


_EDGE_INDEX_CACHE: "weakref.WeakKeyDictionary[nx.Graph, _EdgeSpatialIndex]" = (
    weakref.WeakKeyDictionary()
)


def _normalize_polygon(polygon: PolygonLike) -> Union[Polygon, MultiPolygon]:
    if isinstance(polygon, (Polygon, MultiPolygon)):
        return polygon
    return Polygon(polygon)


def _get_crs_transformers(
    graph: nx.Graph,
    source_crs: Optional[Union[str, CRS]] = CRS_WGS84,
) -> Tuple[Optional[Transformer], Optional[Transformer], bool]:
    """Bangun pasangan transformer (source -> graph, graph -> source, is_metric_graph)."""
    graph_crs_raw = graph.graph.get("crs")
    if graph_crs_raw is None or source_crs is None:
        return None, None, False

    src = CRS.from_user_input(source_crs)
    dst = CRS.from_user_input(graph_crs_raw)
    is_metric = not dst.is_geographic

    if src == dst:
        return None, None, is_metric

    to_graph = Transformer.from_crs(src, dst, always_xy=True)
    to_source = Transformer.from_crs(dst, src, always_xy=True)
    return to_graph, to_source, is_metric


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _compute_point_distance_m(
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    source_crs: Optional[Union[str, CRS]] = CRS_WGS84,
) -> float:
    """Hitung jarak dua titik (meter) sesuai CRS sumber (Haversine untuk geografis, Euclidean untuk metrik)."""
    if source_crs is not None:
        crs_obj = CRS.from_user_input(source_crs)
        if crs_obj.is_geographic:
            return _haversine_m(p1[0], p1[1], p2[0], p2[1])
    return math.hypot(p2[0] - p1[0], p2[1] - p1[1])


def _extract_restaurant_coords(
    restaurant: Optional[Union[Restaurant, Dict[str, Any]]],
) -> Optional[Tuple[float, float]]:
    if restaurant is None:
        return None
    if isinstance(restaurant, Restaurant):
        if restaurant.x is None or restaurant.y is None:
            return None
        return (float(restaurant.x), float(restaurant.y))
    if isinstance(restaurant, dict):
        rx, ry = restaurant.get("x"), restaurant.get("y")
        if rx is None or ry is None:
            return None
        return (float(rx), float(ry))
    return None


def _build_oriented_edge_linestring(
    graph: nx.Graph,
    u: Any,
    v: Any,
    data: Dict[str, Any],
) -> Optional[LineString]:
    """Bangun LineString berorientasi (u -> v) untuk sebuah edge graf."""
    nu = graph.nodes.get(u, {})
    nv = graph.nodes.get(v, {})
    has_node_xy = ("x" in nu and "y" in nu and "x" in nv and "y" in nv)

    geom = data.get("geometry")
    if isinstance(geom, LineString) and len(geom.coords) >= 2:
        coords = [(float(c[0]), float(c[1])) for c in geom.coords]
        if has_node_xy:
            ux, uy = float(nu["x"]), float(nu["y"])
            vx, vy = float(nv["x"]), float(nv["y"])
            fwd = math.hypot(coords[0][0] - ux, coords[0][1] - uy) + math.hypot(
                coords[-1][0] - vx, coords[-1][1] - vy
            )
            rev = math.hypot(coords[-1][0] - ux, coords[-1][1] - uy) + math.hypot(
                coords[0][0] - vx, coords[0][1] - vy
            )
            if rev + 1e-9 < fwd:
                coords.reverse()
        return LineString(coords)

    if has_node_xy:
        return LineString(
            [(float(nu["x"]), float(nu["y"])), (float(nv["x"]), float(nv["y"]))]
        )
    return None


def _get_edge_spatial_index(graph: nx.Graph) -> _EdgeSpatialIndex:
    cached = _EDGE_INDEX_CACHE.get(graph)
    if cached is not None:
        return cached

    entries: List[_EdgeSpatialEntry] = []
    if graph.is_multigraph():
        edge_iter = graph.edges(keys=True, data=True)
    else:
        edge_iter = ((u, v, 0, data) for u, v, data in graph.edges(data=True))

    for u, v, key, data in edge_iter:
        if u == v:
            continue
        line = _build_oriented_edge_linestring(graph, u, v, data)
        if line is None or line.is_empty:
            continue
        length_m = float(data.get("length", line.length))
        entries.append(_EdgeSpatialEntry(u=u, v=v, key=key, line=line, length_m=length_m))

    tree = STRtree([e.line for e in entries]) if entries else None
    index = _EdgeSpatialIndex(entries=entries, tree=tree)
    try:
        _EDGE_INDEX_CACHE[graph] = index
    except TypeError:
        pass
    return index


# ---------------------------------------------------------------------------
# Validasi Polygon & Edge Snapping Sejati
# ---------------------------------------------------------------------------

def is_point_inside_polygon(
    coords: Tuple[float, float],
    polygon: PolygonLike,
) -> bool:
    """Cek apakah titik (x=lon, y=lat) berada di dalam atau pada batas polygon."""
    poly = _normalize_polygon(polygon)
    return bool(poly.covers(Point(float(coords[0]), float(coords[1]))))


def snap_point_to_graph(
    coords: Tuple[float, float],
    graph: nx.Graph,
    source_crs: Optional[Union[str, CRS]] = CRS_WGS84,
) -> Dict[str, Any]:
    """Proyeksi ortogonal (edge snapping) titik input ke segmen edge terdekat pada graf.

    Mengembalikan:
        - `snapped_node`: node ujung jika dekat endpoint, atau node `u` sebagai referensi
        - `snapped_edge`: `(u, v, key)` edge terdekat
        - `snapped_coords`: `(lon, lat)` dalam `source_crs`
        - `snapped_projected_coords`: `(x, y)` dalam CRS graf
        - `snap_distance_m`: jarak ortogonal dalam meter
        - `snap_position_m`: posisi proyeksi sepanjang `LineString` dari node `u`
    """
    if graph is None or graph.number_of_edges() == 0:
        raise ValueError("Graf jalan kosong atau belum dimuat.")

    index = _get_edge_spatial_index(graph)
    if not index.entries or index.tree is None:
        raise ValueError("Graf jalan tidak memiliki edge dengan koordinat valid.")

    to_graph, to_source, is_metric = _get_crs_transformers(graph, source_crs=source_crs)
    px, py = float(coords[0]), float(coords[1])
    if to_graph is not None:
        gx, gy = to_graph.transform(px, py)
    else:
        gx, gy = px, py

    query_pt = Point(gx, gy)
    nearest_idx = int(index.tree.nearest(query_pt))
    entry = index.entries[nearest_idx]

    geom_len = entry.line.length
    if geom_len <= 0.0:
        pos_on_geom = 0.0
        proj_pt = Point(entry.line.coords[0])
    else:
        pos_on_geom = float(entry.line.project(query_pt))
        proj_pt = entry.line.interpolate(pos_on_geom)

    if to_source is not None:
        snap_x, snap_y = to_source.transform(proj_pt.x, proj_pt.y)
    else:
        snap_x, snap_y = proj_pt.x, proj_pt.y

    if is_metric:
        snap_distance_m = float(query_pt.distance(proj_pt))
    else:
        # Graf berada dalam koordinat geografis derajat (bukan proyeksi metrik)
        graph_crs_raw = graph.graph.get("crs")
        if graph_crs_raw is not None and CRS.from_user_input(graph_crs_raw).is_geographic:
            snap_distance_m = _haversine_m(px, py, snap_x, snap_y)
        else:
            # Graf sintetis tanpa CRS (unit langsung dianggap meter)
            snap_distance_m = float(query_pt.distance(proj_pt))

    # Konversi posisi proyeksi ke skala panjang atribut edge
    if geom_len > 0.0:
        frac = min(1.0, max(0.0, pos_on_geom / geom_len))
    else:
        frac = 0.0
    pos_m = frac * entry.length_m

    if pos_m <= SNAP_ENDPOINT_EPSILON_M:
        snapped_node = entry.u
        pos_m = 0.0
    elif (entry.length_m - pos_m) <= SNAP_ENDPOINT_EPSILON_M:
        snapped_node = entry.v
        pos_m = entry.length_m
    else:
        snapped_node = entry.u

    return {
        "snapped_node": snapped_node,
        "snapped_edge": (entry.u, entry.v, entry.key),
        "snapped_coords": (float(snap_x), float(snap_y)),
        "snapped_projected_coords": (float(proj_pt.x), float(proj_pt.y)),
        "snap_distance_m": round(snap_distance_m, 3),
        "snap_position_m": round(pos_m, 4),
    }


def snap_restaurant_to_graph(
    restaurant: Union[Restaurant, Dict[str, Any]],
    graph: nx.Graph,
    max_snap_distance_m: Optional[float] = None,
    source_crs: Optional[Union[str, CRS]] = CRS_WGS84,
) -> Restaurant:
    """Lakukan edge snapping pada objek/dict Restaurant dan perbarui status validasinya."""
    rest = Restaurant.from_dict(restaurant)
    if graph is None or graph.number_of_edges() == 0:
        rest.is_valid = False
        rest.status = "rejected_no_graph"
        rest.rejection_reason = "Graf jaringan jalan belum tersedia."
        return rest

    snap = snap_point_to_graph((rest.x, rest.y), graph=graph, source_crs=source_crs)
    rest.snapped_node = snap["snapped_node"]
    rest.snapped_edge = snap["snapped_edge"]
    rest.snapped_coords = snap["snapped_coords"]
    rest.snapped_projected_coords = snap["snapped_projected_coords"]
    rest.snap_distance_m = snap["snap_distance_m"]
    rest.snap_position_m = snap["snap_position_m"]

    if max_snap_distance_m is not None and rest.snap_distance_m > max_snap_distance_m:
        rest.is_valid = False
        rest.status = "rejected_too_far_from_road"
        rest.rejection_reason = (
            f"Jarak restoran ke segmen jalan terdekat ({rest.snap_distance_m:.1f} m) "
            f"melebihi ambang batas {max_snap_distance_m:.1f} m."
        )
    else:
        rest.is_valid = True
        rest.status = "valid"
        rest.rejection_reason = None

    return rest


def validate_and_snap_customer(
    coords: Tuple[float, float],
    polygon: PolygonLike,
    graph: nx.Graph,
    max_snap_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M,
    customer_id: Optional[str] = None,
    source_crs: Optional[Union[str, CRS]] = CRS_WGS84,
    restaurant: Optional[Union[Restaurant, Dict[str, Any]]] = None,
    min_separation_m: float = 0.0,
) -> CustomerPoint:
    """Validasi lokasi pelanggan (dalam polygon, jarak minimum dari restoran, & edge snapping)."""
    cid = customer_id or f"CUST-{uuid.uuid4().hex[:6].upper()}"
    orig = (float(coords[0]), float(coords[1]))

    if not is_point_inside_polygon(orig, polygon):
        return CustomerPoint(
            customer_id=cid,
            original_coords=orig,
            is_valid=False,
            status="rejected_outside_polygon",
            rejection_reason="Titik pelanggan berada di luar batas polygon wilayah operasional.",
        )

    rest_coords = _extract_restaurant_coords(restaurant)
    if rest_coords is not None:
        sep_m = _compute_point_distance_m(orig, rest_coords, source_crs=source_crs)
        if sep_m <= 1e-6:
            return CustomerPoint(
                customer_id=cid,
                original_coords=orig,
                is_valid=False,
                status="rejected_identical_to_restaurant",
                rejection_reason="Titik pelanggan identik dengan lokasi restoran asal.",
            )
        if min_separation_m > 0.0 and sep_m < float(min_separation_m):
            return CustomerPoint(
                customer_id=cid,
                original_coords=orig,
                is_valid=False,
                status="rejected_too_close_to_restaurant",
                rejection_reason=(
                    f"Jarak titik pelanggan ke restoran ({sep_m:.1f} m) lebih kecil dari "
                    f"batas jarak minimum ({float(min_separation_m):.1f} m)."
                ),
            )

    if graph is None or graph.number_of_edges() == 0:
        return CustomerPoint(
            customer_id=cid,
            original_coords=orig,
            is_valid=False,
            status="rejected_no_graph",
            rejection_reason="Graf jaringan jalan belum tersedia.",
        )

    snap = snap_point_to_graph(orig, graph=graph, source_crs=source_crs)
    if snap["snap_distance_m"] > max_snap_distance_m:
        return CustomerPoint(
            customer_id=cid,
            original_coords=orig,
            snapped_node=snap["snapped_node"],
            snapped_edge=snap["snapped_edge"],
            snapped_coords=snap["snapped_coords"],
            snapped_projected_coords=snap["snapped_projected_coords"],
            snap_distance_m=snap["snap_distance_m"],
            snap_position_m=snap["snap_position_m"],
            is_valid=False,
            status="rejected_too_far_from_road",
            rejection_reason=(
                f"Jarak ke segmen jalan terdekat ({snap['snap_distance_m']:.1f} m) "
                f"melebihi ambang batas {max_snap_distance_m:.1f} m."
            ),
        )

    return CustomerPoint(
        customer_id=cid,
        original_coords=orig,
        snapped_node=snap["snapped_node"],
        snapped_edge=snap["snapped_edge"],
        snapped_coords=snap["snapped_coords"],
        snapped_projected_coords=snap["snapped_projected_coords"],
        snap_distance_m=snap["snap_distance_m"],
        snap_position_m=snap["snap_position_m"],
        is_valid=True,
        status="valid",
    )


def generate_random_customers(
    polygon: PolygonLike,
    graph: nx.Graph,
    count: int = 1,
    seed: Optional[int] = None,
    max_snap_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M,
    max_attempts_per_customer: int = DEFAULT_MAX_SAMPLING_ATTEMPTS,
    source_crs: Optional[Union[str, CRS]] = CRS_WGS84,
    restaurant: Optional[Union[Restaurant, Dict[str, Any]]] = None,
    min_separation_m: float = DEFAULT_MIN_SEPARATION_M,
) -> Dict[str, Any]:
    """Generate titik pelanggan acak terkontrol (deterministic seed + rejection sampling)."""
    poly = _normalize_polygon(polygon)
    minx, miny, maxx, maxy = poly.bounds
    rng = random.Random(seed)

    valid_customers: List[CustomerPoint] = []
    rejected_count = 0
    rejection_reasons: Dict[str, int] = {}
    total_attempts = 0
    max_total_attempts = max(count, 1) * max(max_attempts_per_customer, 1)

    while len(valid_customers) < count and total_attempts < max_total_attempts:
        total_attempts += 1
        rx = rng.uniform(minx, maxx)
        ry = rng.uniform(miny, maxy)

        if not poly.covers(Point(rx, ry)):
            rejected_count += 1
            rejection_reasons["rejected_outside_polygon"] = (
                rejection_reasons.get("rejected_outside_polygon", 0) + 1
            )
            continue

        cid = f"CUST-{len(valid_customers) + 1:03d}"
        candidate = validate_and_snap_customer(
            coords=(rx, ry),
            polygon=poly,
            graph=graph,
            max_snap_distance_m=max_snap_distance_m,
            customer_id=cid,
            source_crs=source_crs,
            restaurant=restaurant,
            min_separation_m=min_separation_m,
        )
        if candidate.is_valid:
            valid_customers.append(candidate)
        else:
            rejected_count += 1
            rejection_reasons[candidate.status] = rejection_reasons.get(candidate.status, 0) + 1

    return {
        "customers": valid_customers,
        "requested_count": count,
        "generated_count": len(valid_customers),
        "attempts": total_attempts,
        "rejected_count": rejected_count,
        "rejection_reasons": rejection_reasons,
        "seed": seed,
        "min_separation_m": float(min_separation_m),
        "is_complete": len(valid_customers) == count,
    }


# ---------------------------------------------------------------------------
# Virtual Split Node pada Graf Kerja untuk Edge Snapping Akurat
# ---------------------------------------------------------------------------

def _find_matching_reverse_edge(
    graph: nx.MultiDiGraph,
    u: Any,
    v: Any,
    projected_pt: Point,
    tolerance_m: float = REVERSE_EDGE_MATCH_TOLERANCE_M,
) -> Optional[Tuple[Any, LineString, float]]:
    """Cari edge berarah balik (v -> u, rev_key) yang sejajar dengan titik proyeksi (jalan dua arah)."""
    if not graph.has_edge(v, u):
        return None

    best_match: Optional[Tuple[float, Any, LineString, float]] = None
    for rev_key, rev_data in graph.get_edge_data(v, u).items():
        rev_line = _build_oriented_edge_linestring(graph, v, u, rev_data)
        if rev_line is None or rev_line.is_empty:
            continue
        dist = float(rev_line.distance(projected_pt))
        if dist <= tolerance_m:
            rev_len = float(rev_data.get("length", rev_line.length))
            if best_match is None or dist < best_match[0]:
                best_match = (dist, rev_key, rev_line, rev_len)

    if best_match is None:
        return None
    return best_match[1], best_match[2], best_match[3]


def _split_single_edge_with_points(
    work_graph: nx.MultiDiGraph,
    u: Any,
    v: Any,
    key: Any,
    split_specs: List[Tuple[str, float, Point]],
) -> None:
    """Belah satu edge `(u, v, key)` pada `work_graph` di satu atau lebih posisi `pos_m` (berurutan)."""
    if not work_graph.has_edge(u, v, key=key):
        return

    edge_data = dict(work_graph.edges[u, v, key])
    line = _build_oriented_edge_linestring(work_graph, u, v, edge_data)
    if line is None or line.is_empty:
        return

    total_len = float(edge_data.get("length", line.length))
    geom_len = float(line.length)

    # Urutkan split point berdasarkan posisi sepanjang edge dari u -> v
    ordered = sorted(split_specs, key=lambda item: item[1])
    work_graph.remove_edge(u, v, key=key)

    chain_nodes: List[Any] = [u]
    chain_fracs: List[float] = [0.0]

    for node_id, pos_m, proj_pt in ordered:
        if node_id not in work_graph:
            work_graph.add_node(node_id, x=float(proj_pt.x), y=float(proj_pt.y), is_virtual=True)
        frac = min(1.0, max(0.0, pos_m / total_len)) if total_len > 0.0 else 0.0
        chain_nodes.append(node_id)
        chain_fracs.append(frac)

    chain_nodes.append(v)
    chain_fracs.append(1.0)

    for idx in range(len(chain_nodes) - 1):
        a_node = chain_nodes[idx]
        b_node = chain_nodes[idx + 1]
        if a_node == b_node:
            continue

        f_start = chain_fracs[idx]
        f_end = chain_fracs[idx + 1]
        seg_len = max(0.0, total_len * (f_end - f_start))

        if geom_len > 0.0 and f_end > f_start:
            sub_geom = substring(line, f_start, f_end, normalized=True)
            if not isinstance(sub_geom, LineString) or len(sub_geom.coords) < 2:
                na, nb = work_graph.nodes[a_node], work_graph.nodes[b_node]
                sub_geom = LineString([(na["x"], na["y"]), (nb["x"], nb["y"])])
        else:
            na, nb = work_graph.nodes[a_node], work_graph.nodes[b_node]
            sub_geom = LineString([(na["x"], na["y"]), (nb["x"], nb["y"])])

        seg_attrs = {k: val for k, val in edge_data.items() if k not in ("length", "geometry")}
        seg_attrs["length"] = seg_len
        seg_attrs["geometry"] = sub_geom
        work_graph.add_edge(a_node, b_node, **seg_attrs)


def _prepare_edge_snapped_graph(
    graph: nx.MultiDiGraph,
    restaurant: Restaurant,
    customer: CustomerPoint,
) -> Tuple[nx.MultiDiGraph, Any, Any]:
    """Bangun salinan graf kerja dengan virtual split node pada titik edge snapping.

    Menjamin rute dimulai & berakhir tepat di proyeksi pinggir jalan (bukan melompat
    ke persimpangan) sambil tetap menghormati jalan satu arah dan dua arah.
    """
    work_graph = graph.copy()

    def _resolve_point_split(
        entity: Union[Restaurant, CustomerPoint],
        virtual_node_id: str,
    ) -> Tuple[Any, Optional[Tuple[Any, Any, Any]], Optional[float], Optional[Point]]:
        edge = entity.snapped_edge
        pos_m = entity.snap_position_m
        proj_xy = entity.snapped_projected_coords

        if edge is None or pos_m is None or proj_xy is None or not work_graph.has_edge(*edge):
            return entity.snapped_node, None, None, None

        u, v, key = edge
        edge_len = float(work_graph.edges[u, v, key].get("length", 0.0))

        if pos_m <= SNAP_ENDPOINT_EPSILON_M:
            return u, None, None, None
        if edge_len - pos_m <= SNAP_ENDPOINT_EPSILON_M:
            return v, None, None, None

        return virtual_node_id, edge, pos_m, Point(proj_xy[0], proj_xy[1])

    origin_node, origin_edge, origin_pos, origin_pt = _resolve_point_split(
        restaurant, "__origin_snap__"
    )
    dest_node, dest_edge, dest_pos, dest_pt = _resolve_point_split(
        customer, "__dest_snap__"
    )

    # Kasus khusus: asal dan tujuan berada di titik proyeksi yang sama persis
    if (
        origin_edge is not None
        and dest_edge == origin_edge
        and origin_pos is not None
        and dest_pos is not None
        and abs(origin_pos - dest_pos) <= SNAP_ENDPOINT_EPSILON_M
    ):
        dest_node = origin_node
        dest_edge = None

    # Kumpulkan seluruh titik split per edge (termasuk reverse edge untuk jalan dua arah)
    edge_splits: Dict[Tuple[Any, Any, Any], List[Tuple[str, float, Point]]] = {}

    for node_id, edge, pos_m, proj_pt in (
        (origin_node, origin_edge, origin_pos, origin_pt),
        (dest_node, dest_edge, dest_pos, dest_pt),
    ):
        if edge is None or pos_m is None or proj_pt is None:
            continue

        edge_splits.setdefault(edge, []).append((str(node_id), pos_m, proj_pt))

        u, v, _ = edge
        rev_match = _find_matching_reverse_edge(work_graph, u, v, proj_pt)
        if rev_match is not None:
            rev_key, rev_line, rev_len = rev_match
            rev_geom_len = float(rev_line.length)
            rev_pos_on_geom = float(rev_line.project(proj_pt)) if rev_geom_len > 0.0 else 0.0
            rev_frac = min(1.0, max(0.0, rev_pos_on_geom / rev_geom_len)) if rev_geom_len > 0.0 else 0.0
            rev_pos_m = rev_frac * rev_len
            if SNAP_ENDPOINT_EPSILON_M < rev_pos_m < (rev_len - SNAP_ENDPOINT_EPSILON_M):
                rev_edge = (v, u, rev_key)
                edge_splits.setdefault(rev_edge, []).append((str(node_id), rev_pos_m, proj_pt))

    for edge_ref, specs in edge_splits.items():
        _split_single_edge_with_points(work_graph, edge_ref[0], edge_ref[1], edge_ref[2], specs)

    return work_graph, origin_node, dest_node


def _convert_route_to_source_crs(
    route_result: RouteResult,
    to_source: Optional[Transformer],
    source_crs: Optional[Union[str, CRS]],
) -> Dict[str, Any]:
    """Konversi `geometry` RouteResult dari CRS graf ke `source_crs` (default EPSG:4326)."""
    route_dict = route_result.to_dict()
    if to_source is not None and route_dict.get("geometry"):
        converted = []
        for x, y in route_dict["geometry"]:
            lon, lat = to_source.transform(float(x), float(y))
            converted.append((float(lon), float(lat)))
        route_dict["geometry"] = converted
        route_dict["crs"] = CRS.from_user_input(source_crs).to_string() if source_crs else None
    return route_dict


# ---------------------------------------------------------------------------
# Orkestrasi Order & Integrasi Route Engine
# ---------------------------------------------------------------------------

def create_delivery_order(
    graph: nx.MultiDiGraph,
    restaurant: Union[Restaurant, Dict[str, Any]],
    customer: Union[CustomerPoint, Dict[str, Any]],
    max_alternatives: int = DEFAULT_MAX_ALTERNATIVES,
    k_candidates: int = DEFAULT_K_CANDIDATES,
    max_overlap_ratio: float = DEFAULT_MAX_EDGE_OVERLAP_RATIO,
    max_detour_ratio: float = DEFAULT_MAX_DETOUR_RATIO,
    max_snap_distance_m: Optional[float] = None,
    source_crs: Optional[Union[str, CRS]] = CRS_WGS84,
) -> DeliveryOrder:
    """Bangun DeliveryOrder dan hitung rute utama (Dijkstra) + rute alternatif (Yen)."""
    order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    rest_obj = Restaurant.from_dict(restaurant)
    cust_obj = CustomerPoint.from_dict(customer)

    if graph is None or graph.number_of_nodes() == 0:
        return DeliveryOrder(
            order_id=order_id,
            restaurant=rest_obj,
            customer=cust_obj,
            status="error",
            error_message="Graf jaringan jalan belum dimuat.",
        )

    # Pastikan restoran sudah di-snap dengan edge snapping
    if rest_obj.snapped_edge is None or rest_obj.snapped_projected_coords is None:
        rest_obj = snap_restaurant_to_graph(
            rest_obj,
            graph=graph,
            max_snap_distance_m=max_snap_distance_m,
            source_crs=source_crs,
        )
    elif max_snap_distance_m is not None and rest_obj.snap_distance_m is not None:
        if rest_obj.snap_distance_m > max_snap_distance_m:
            rest_obj.is_valid = False
            rest_obj.status = "rejected_too_far_from_road"
            rest_obj.rejection_reason = (
                f"Jarak restoran ke jalan ({rest_obj.snap_distance_m:.1f} m) "
                f"melebihi batas {max_snap_distance_m:.1f} m."
            )

    if not rest_obj.is_valid:
        return DeliveryOrder(
            order_id=order_id,
            restaurant=rest_obj,
            customer=cust_obj,
            status="invalid_restaurant",
            error_message=rest_obj.rejection_reason or "Lokasi restoran tidak valid.",
        )

    # Pastikan pelanggan valid & sudah di-snap
    if cust_obj.snapped_edge is None or cust_obj.snapped_projected_coords is None:
        snap_c = snap_point_to_graph(cust_obj.original_coords, graph=graph, source_crs=source_crs)
        cust_obj.snapped_node = snap_c["snapped_node"]
        cust_obj.snapped_edge = snap_c["snapped_edge"]
        cust_obj.snapped_coords = snap_c["snapped_coords"]
        cust_obj.snapped_projected_coords = snap_c["snapped_projected_coords"]
        cust_obj.snap_distance_m = snap_c["snap_distance_m"]
        cust_obj.snap_position_m = snap_c["snap_position_m"]

    if not cust_obj.is_valid:
        return DeliveryOrder(
            order_id=order_id,
            restaurant=rest_obj,
            customer=cust_obj,
            status="invalid_customer",
            error_message=cust_obj.rejection_reason or "Titik pelanggan tidak valid.",
        )

    if max_snap_distance_m is not None and cust_obj.snap_distance_m is not None:
        if cust_obj.snap_distance_m > max_snap_distance_m:
            return DeliveryOrder(
                order_id=order_id,
                restaurant=rest_obj,
                customer=cust_obj,
                status="invalid_customer",
                error_message=(
                    f"Jarak snap pelanggan ({cust_obj.snap_distance_m:.1f} m) "
                    f"melebihi batas saat ini ({max_snap_distance_m:.1f} m)."
                ),
            )

    try:
        work_graph, origin_node, dest_node = _prepare_edge_snapped_graph(
            graph=graph,
            restaurant=rest_obj,
            customer=cust_obj,
        )
        route_results = calculate_routes(
            graph=work_graph,
            origin=origin_node,
            destination=dest_node,
            max_alternatives=max_alternatives,
            k_candidates=k_candidates,
            max_overlap_ratio=max_overlap_ratio,
            max_detour_ratio=max_detour_ratio,
        )
    except RouteEngineError as exc:
        return DeliveryOrder(
            order_id=order_id,
            restaurant=rest_obj,
            customer=cust_obj,
            status="route_not_found",
            error_message=str(exc),
        )
    except Exception as exc:
        return DeliveryOrder(
            order_id=order_id,
            restaurant=rest_obj,
            customer=cust_obj,
            status="error",
            error_message=f"Gagal menghitung rute: {exc}",
        )

    if not route_results:
        return DeliveryOrder(
            order_id=order_id,
            restaurant=rest_obj,
            customer=cust_obj,
            status="route_not_found",
            error_message="Tidak ada rute berarah yang ditemukan antara restoran dan pelanggan.",
        )

    _, to_source, _ = _get_crs_transformers(graph, source_crs=source_crs)
    converted_routes = [
        _convert_route_to_source_crs(r, to_source=to_source, source_crs=source_crs)
        for r in route_results
    ]

    primary_dict = converted_routes[0]
    alt_dicts = converted_routes[1:]

    return DeliveryOrder(
        order_id=order_id,
        restaurant=rest_obj,
        customer=cust_obj,
        primary_route=primary_dict,
        alternative_routes=alt_dicts,
        status="success",
        metadata={
            "max_alternatives": max_alternatives,
            "k_candidates": k_candidates,
            "max_overlap_ratio": max_overlap_ratio,
            "max_detour_ratio": max_detour_ratio,
            "restaurant_snap_distance_m": rest_obj.snap_distance_m,
            "customer_snap_distance_m": cust_obj.snap_distance_m,
            "snapping_method": "edge_snapping_virtual_split",
        },
    )