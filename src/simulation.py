from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple, Union

import networkx as nx
from shapely.geometry import MultiPolygon, Point, Polygon

try:
    from src.route_engine import calculate_routes as default_calculate_routes
except ImportError:  # Fallback bila dijalankan di luar root package
    try:
        from route_engine import calculate_routes as default_calculate_routes
    except ImportError:
        default_calculate_routes = None  # type: ignore[assignment]


CoordinateMode = Literal["auto", "geographic", "projected"]
PolygonLike = Union[Polygon, MultiPolygon, Sequence[Tuple[float, float]]]


# ---------------------------------------------------------------------------
# Struktur Data Ringan (Aman untuk Session State & JSON)
# ---------------------------------------------------------------------------

@dataclass
class Restaurant:
    restaurant_id: str
    name: str
    x: Optional[float] = None  # longitude (geographic) atau easting (projected)
    y: Optional[float] = None  # latitude (geographic) atau northing (projected)
    source: Literal["osm", "manual"] = "manual"
    snapped_node: Optional[Any] = None
    snapped_coords: Optional[Tuple[float, float]] = None
    snap_distance_m: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def has_valid_coordinates(self) -> bool:
        return (
            self.x is not None
            and self.y is not None
            and math.isfinite(self.x)
            and math.isfinite(self.y)
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CustomerPoint:
    customer_id: str
    original_coords: Tuple[float, float]
    snapped_coords: Optional[Tuple[float, float]]
    snapped_node: Optional[Any]
    snap_distance_m: Optional[float]
    timestamp: str
    status: Literal[
        "valid",
        "outside_polygon",
        "snap_failed",
        "too_far_from_road",
        "identical_to_restaurant",
        "too_close_to_restaurant",
        "too_close_to_other_customer",
    ]
    reason: Optional[str] = None

    @property
    def is_valid(self) -> bool:
        return self.status == "valid"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CustomerGenerationResult:
    customers: List[CustomerPoint]
    requested_count: int
    attempts_used: int
    max_attempts: int
    rejected_count: int
    rejection_reasons: Dict[str, int]
    seed: Optional[int]
    timestamp: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "customers": [c.to_dict() for c in self.customers],
            "requested_count": self.requested_count,
            "attempts_used": self.attempts_used,
            "max_attempts": self.max_attempts,
            "rejected_count": self.rejected_count,
            "rejection_reasons": dict(self.rejection_reasons),
            "seed": self.seed,
            "timestamp": self.timestamp,
        }


@dataclass
class DeliveryOrder:
    order_id: str
    restaurant: Restaurant
    customer: Optional[CustomerPoint]
    primary_route: Optional[Dict[str, Any]]
    alternative_routes: List[Dict[str, Any]]
    timestamp: str
    status: Literal[
        "routed",
        "no_route",
        "invalid_restaurant",
        "invalid_customer",
        "snap_failed",
        "error",
    ]
    error_message: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order_id": self.order_id,
            "restaurant": self.restaurant.to_dict(),
            "customer": self.customer.to_dict() if self.customer else None,
            "primary_route": self.primary_route,
            "alternative_routes": list(self.alternative_routes),
            "timestamp": self.timestamp,
            "status": self.status,
            "error_message": self.error_message,
        }


@dataclass
class SimulationResult:
    simulation_id: str
    seed: Optional[int]
    restaurant: Restaurant
    customers: List[CustomerPoint]
    orders: List[DeliveryOrder]
    attempts_used: int
    max_attempts: int
    rejected_count: int
    rejection_reasons: Dict[str, int]
    timestamp: str
    status: Literal[
        "completed",
        "partial",
        "no_valid_customers",
        "invalid_restaurant",
        "no_route",
    ]
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "simulation_id": self.simulation_id,
            "seed": self.seed,
            "restaurant": self.restaurant.to_dict(),
            "customers": [c.to_dict() for c in self.customers],
            "orders": [o.to_dict() for o in self.orders],
            "attempts_used": self.attempts_used,
            "max_attempts": self.max_attempts,
            "rejected_count": self.rejected_count,
            "rejection_reasons": dict(self.rejection_reasons),
            "timestamp": self.timestamp,
            "status": self.status,
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# Utilitas Geometri, Jarak, dan Snapping
# ---------------------------------------------------------------------------

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_polygon(polygon: PolygonLike) -> Union[Polygon, MultiPolygon]:
    if isinstance(polygon, (Polygon, MultiPolygon)):
        if polygon.is_empty or not polygon.is_valid:
            raise ValueError("Polygon wilayah operasional kosong atau tidak valid.")
        return polygon
    poly = Polygon(polygon)
    if poly.is_empty or not poly.is_valid:
        raise ValueError("Polygon dari daftar koordinat kosong atau tidak valid.")
    return poly


def _is_geographic(
    x: float,
    y: float,
    coordinate_mode: CoordinateMode = "auto",
) -> bool:
    if coordinate_mode == "geographic":
        return True
    if coordinate_mode == "projected":
        return False
    return -180.0 <= x <= 180.0 and -90.0 <= y <= 90.0


def compute_distance_m(
    coord_a: Tuple[float, float],
    coord_b: Tuple[float, float],
    coordinate_mode: CoordinateMode = "auto",
) -> float:
    """Hitung jarak dalam meter antara dua titik (x, y)."""
    x1, y1 = coord_a
    x2, y2 = coord_b

    if _is_geographic(x1, y1, coordinate_mode) and _is_geographic(x2, y2, coordinate_mode):
        radius_m = 6_371_000.0
        lon1, lat1, lon2, lat2 = map(math.radians, (x1, y1, x2, y2))
        dlon = lon2 - lon1
        dlat = lat2 - lat1
        a = (
            math.sin(dlat / 2.0) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2.0) ** 2
        )
        return 2.0 * radius_m * math.asin(min(1.0, math.sqrt(a)))

    return math.hypot(x2 - x1, y2 - y1)


def snap_point_to_graph(
    graph: nx.Graph,
    x: float,
    y: float,
    coordinate_mode: CoordinateMode = "auto",
) -> Tuple[Optional[Any], Optional[Tuple[float, float]], Optional[float]]:
    """
    Cari node terdekat pada jaringan jalan berdasarkan atribut x dan y.
    Mengembalikan (node_id, (node_x, node_y), distance_m).
    """
    if graph is None or graph.number_of_nodes() == 0:
        return None, None, None

    best_node: Optional[Any] = None
    best_coords: Optional[Tuple[float, float]] = None
    best_dist = float("inf")

    for node_id, data in graph.nodes(data=True):
        nx_val = data.get("x")
        ny_val = data.get("y")
        if nx_val is None or ny_val is None:
            continue
        if not (math.isfinite(nx_val) and math.isfinite(ny_val)):
            continue

        dist = compute_distance_m((x, y), (nx_val, ny_val), coordinate_mode=coordinate_mode)
        if dist < best_dist:
            best_dist = dist
            best_node = node_id
            best_coords = (float(nx_val), float(ny_val))

    if best_node is None:
        return None, None, None

    return best_node, best_coords, round(best_dist, 3)


def _serialize_route(route_obj: Any) -> Dict[str, Any]:
    """Pastikan hasil rute berupa dictionary ringan tanpa objek geometri Shapely."""
    if isinstance(route_obj, dict):
        data = dict(route_obj)
    elif hasattr(route_obj, "to_dict") and callable(route_obj.to_dict):
        data = dict(route_obj.to_dict())
    elif hasattr(route_obj, "__dataclass_fields__"):
        data = asdict(route_obj)
    else:
        raise TypeError(f"Format objek rute tidak didukung: {type(route_obj)!r}")

    geom = data.get("geometry")
    if geom is not None and hasattr(geom, "coords"):
        data["geometry"] = [[float(x), float(y)] for x, y in geom.coords]

    return data


# ---------------------------------------------------------------------------
# Loader Restoran (Manual & OSM POI)
# ---------------------------------------------------------------------------

def load_restaurants_from_manual(records: Sequence[Dict[str, Any]]) -> List[Restaurant]:
    """Konversi daftar input manual restoran menjadi list Restaurant."""
    restaurants: List[Restaurant] = []
    for idx, item in enumerate(records, start=1):
        rest_id = str(item.get("restaurant_id") or item.get("id") or f"rest_manual_{idx:03d}")
        name = str(item.get("name") or f"Restoran {idx}")
        x = item.get("x", item.get("lon"))
        y = item.get("y", item.get("lat"))
        metadata = {
            k: v
            for k, v in item.items()
            if k not in {"restaurant_id", "id", "name", "x", "y", "lon", "lat"}
        }
        restaurants.append(
            Restaurant(
                restaurant_id=rest_id,
                name=name,
                x=float(x) if x is not None else None,
                y=float(y) if y is not None else None,
                source="manual",
                metadata=metadata,
            )
        )
    return restaurants


def load_restaurants_from_osm(
    polygon: PolygonLike,
    tags: Optional[Dict[str, Any]] = None,
) -> List[Restaurant]:
    """
    Ambil POI restoran dari OpenStreetMap dalam polygon operasional.
    Hanya menyimpan koordinat ringan (x, y), bukan objek geometri GeoDataFrame.
    """
    import osmnx as ox  # Lazy import agar modul tetap ringan saat testing offline

    poly = _normalize_polygon(polygon)
    query_tags = tags or {"amenity": ["restaurant", "fast_food", "cafe"]}
    gdf = ox.features_from_polygon(poly, tags=query_tags)

    restaurants: List[Restaurant] = []
    for idx, (osm_idx, row) in enumerate(gdf.iterrows(), start=1):
        geom = row.get("geometry")
        x_val: Optional[float] = None
        y_val: Optional[float] = None
        if geom is not None and not geom.is_empty:
            rep = geom if geom.geom_type == "Point" else geom.representative_point()
            x_val, y_val = float(rep.x), float(rep.y)

        name = row.get("name")
        if name is None or (isinstance(name, float) and math.isnan(name)):
            name = f"OSM Restaurant {idx}"

        restaurants.append(
            Restaurant(
                restaurant_id=f"osm_{osm_idx}",
                name=str(name),
                x=x_val,
                y=y_val,
                source="osm",
                metadata={"amenity": row.get("amenity")},
            )
        )
    return restaurants


# ---------------------------------------------------------------------------
# Fungsi Inti Simulasi
# ---------------------------------------------------------------------------

def validate_customer_point(
    point_coords: Tuple[float, float],
    polygon: PolygonLike,
    graph: nx.Graph,
    customer_id: str = "cust_001",
    max_snap_distance_m: float = 150.0,
    restaurant: Optional[Restaurant] = None,
    min_separation_m: float = 0.0,
    existing_customers: Optional[Sequence[CustomerPoint]] = None,
    min_customer_spacing_m: float = 0.0,
    coordinate_mode: CoordinateMode = "auto",
    snap_fn: Optional[
        Callable[[nx.Graph, float, float], Tuple[Optional[Any], Optional[Tuple[float, float]], Optional[float]]]
    ] = None,
    timestamp: Optional[str] = None,
) -> CustomerPoint:
    """
    Validasi satu titik calon pelanggan:
    1. Harus berada di dalam polygon operasional.
    2. Tidak boleh identik dengan restoran atau terlalu dekat bila min_separation_m aktif.
    3. Harus berhasil di-snap ke jaringan jalan dalam batas max_snap_distance_m.
    """
    ts = timestamp or _utc_now_iso()
    poly = _normalize_polygon(polygon)
    x, y = float(point_coords[0]), float(point_coords[1])

    # 1. Cek batas polygon (covers mengizinkan titik tepat di garis batas, contains ketat di dalam)
    if not poly.contains(Point(x, y)):
        return CustomerPoint(
            customer_id=customer_id,
            original_coords=(x, y),
            snapped_coords=None,
            snapped_node=None,
            snap_distance_m=None,
            timestamp=ts,
            status="outside_polygon",
            reason="Titik berada di luar polygon wilayah operasional.",
        )

    # 2. Cek jarak terhadap restoran
    if restaurant is not None and restaurant.has_valid_coordinates:
        rest_coords = (float(restaurant.x), float(restaurant.y))  # type: ignore[arg-type]
        dist_to_rest = compute_distance_m((x, y), rest_coords, coordinate_mode=coordinate_mode)
        if dist_to_rest <= 1e-6:
            return CustomerPoint(
                customer_id=customer_id,
                original_coords=(x, y),
                snapped_coords=None,
                snapped_node=None,
                snap_distance_m=None,
                timestamp=ts,
                status="identical_to_restaurant",
                reason="Titik pelanggan identik dengan koordinat restoran.",
            )
        if min_separation_m > 0.0 and dist_to_rest < min_separation_m:
            return CustomerPoint(
                customer_id=customer_id,
                original_coords=(x, y),
                snapped_coords=None,
                snapped_node=None,
                snap_distance_m=None,
                timestamp=ts,
                status="too_close_to_restaurant",
                reason=(
                    f"Jarak ke restoran ({dist_to_rest:.2f} m) lebih kecil dari "
                    f"minimum separation ({min_separation_m:.2f} m)."
                ),
            )

    # 3. Cek jarak terhadap pelanggan lain (opsional)
    if existing_customers and min_customer_spacing_m > 0.0:
        for other in existing_customers:
            dist_other = compute_distance_m(
                (x, y), other.original_coords, coordinate_mode=coordinate_mode
            )
            if dist_other < min_customer_spacing_m:
                return CustomerPoint(
                    customer_id=customer_id,
                    original_coords=(x, y),
                    snapped_coords=None,
                    snapped_node=None,
                    snap_distance_m=None,
                    timestamp=ts,
                    status="too_close_to_other_customer",
                    reason=(
                        f"Terlalu dekat dengan {other.customer_id} "
                        f"({dist_other:.2f} m < {min_customer_spacing_m:.2f} m)."
                    ),
                )

    # 4. Snapping ke jaringan jalan
    if snap_fn is not None:
        snapped_node, snapped_coords, snap_dist = snap_fn(graph, x, y)
    else:
        snapped_node, snapped_coords, snap_dist = snap_point_to_graph(
            graph, x, y, coordinate_mode=coordinate_mode
        )

    if snapped_node is None or snapped_coords is None or snap_dist is None:
        return CustomerPoint(
            customer_id=customer_id,
            original_coords=(x, y),
            snapped_coords=None,
            snapped_node=None,
            snap_distance_m=None,
            timestamp=ts,
            status="snap_failed",
            reason="Gagal melakukan snapping ke jaringan jalan.",
        )

    if snap_dist > max_snap_distance_m:
        return CustomerPoint(
            customer_id=customer_id,
            original_coords=(x, y),
            snapped_coords=snapped_coords,
            snapped_node=snapped_node,
            snap_distance_m=snap_dist,
            timestamp=ts,
            status="too_far_from_road",
            reason=(
                f"Jarak snapping ({snap_dist:.2f} m) melebihi batas "
                f"maksimum ({max_snap_distance_m:.2f} m)."
            ),
        )

    return CustomerPoint(
        customer_id=customer_id,
        original_coords=(x, y),
        snapped_coords=snapped_coords,
        snapped_node=snapped_node,
        snap_distance_m=snap_dist,
        timestamp=ts,
        status="valid",
        reason=None,
    )


def generate_random_customers(
    polygon: PolygonLike,
    graph: nx.Graph,
    n_customers: int = 5,
    seed: Optional[int] = None,
    max_attempts: int = 500,
    max_snap_distance_m: float = 150.0,
    restaurant: Optional[Restaurant] = None,
    min_separation_m: float = 50.0,
    min_customer_spacing_m: float = 0.0,
    coordinate_mode: CoordinateMode = "auto",
    id_prefix: str = "cust",
    snap_fn: Optional[
        Callable[[nx.Graph, float, float], Tuple[Optional[Any], Optional[Tuple[float, float]], Optional[float]]]
    ] = None,
) -> CustomerGenerationResult:
    """
    Bangkitkan sejumlah calon pelanggan secara acak di dalam polygon operasional
    dengan rejection sampling, random seed yang dapat direproduksi, dan batas percobaan.
    """
    if n_customers < 0:
        raise ValueError("n_customers tidak boleh negatif.")
    if max_attempts < 0:
        raise ValueError("max_attempts tidak boleh negatif.")

    poly = _normalize_polygon(polygon)
    minx, miny, maxx, maxy = poly.bounds
    rng = random.Random(seed)
    ts = _utc_now_iso()

    valid_customers: List[CustomerPoint] = []
    rejection_reasons: Dict[str, int] = {}
    attempts_used = 0
    rejected_count = 0

    while len(valid_customers) < n_customers and attempts_used < max_attempts:
        attempts_used += 1
        cand_x = rng.uniform(minx, maxx)
        cand_y = rng.uniform(miny, maxy)

        # Cek polygon sebelum snapping agar percobaan di luar polygon cepat ditolak
        if not poly.contains(Point(cand_x, cand_y)):
            rejected_count += 1
            rejection_reasons["outside_polygon"] = rejection_reasons.get("outside_polygon", 0) + 1
            continue

        candidate_id = f"{id_prefix}_{len(valid_customers) + 1:03d}"
        customer = validate_customer_point(
            point_coords=(cand_x, cand_y),
            polygon=poly,
            graph=graph,
            customer_id=candidate_id,
            max_snap_distance_m=max_snap_distance_m,
            restaurant=restaurant,
            min_separation_m=min_separation_m,
            existing_customers=valid_customers,
            min_customer_spacing_m=min_customer_spacing_m,
            coordinate_mode=coordinate_mode,
            snap_fn=snap_fn,
            timestamp=ts,
        )

        if customer.is_valid:
            valid_customers.append(customer)
        else:
            rejected_count += 1
            rejection_reasons[customer.status] = rejection_reasons.get(customer.status, 0) + 1

    return CustomerGenerationResult(
        customers=valid_customers,
        requested_count=n_customers,
        attempts_used=attempts_used,
        max_attempts=max_attempts,
        rejected_count=rejected_count,
        rejection_reasons=rejection_reasons,
        seed=seed,
        timestamp=ts,
    )


def create_delivery_order(
    graph: nx.Graph,
    restaurant: Restaurant,
    customer: Optional[CustomerPoint],
    order_id: Optional[str] = None,
    max_snap_distance_m: float = 150.0,
    coordinate_mode: CoordinateMode = "auto",
    route_fn: Optional[Callable[..., List[Any]]] = None,
    route_kwargs: Optional[Dict[str, Any]] = None,
    snap_fn: Optional[
        Callable[[nx.Graph, float, float], Tuple[Optional[Any], Optional[Tuple[float, float]], Optional[float]]]
    ] = None,
) -> DeliveryOrder:
    """
    Buat satu order pengiriman dari restoran ke pelanggan dan hitung rute utama
    serta rute alternatif menggunakan route_engine.
    """
    ts = _utc_now_iso()
    resolved_order_id = order_id or f"ord_{restaurant.restaurant_id}_{customer.customer_id if customer else 'none'}"

    # 1. Tangani restoran tanpa koordinat
    if not restaurant.has_valid_coordinates:
        return DeliveryOrder(
            order_id=resolved_order_id,
            restaurant=restaurant,
            customer=customer,
            primary_route=None,
            alternative_routes=[],
            timestamp=ts,
            status="invalid_restaurant",
            error_message=f"Restoran '{restaurant.name}' tidak memiliki koordinat valid.",
        )

    # 2. Tangani pelanggan kosong atau tidak valid
    if customer is None or not customer.is_valid or customer.snapped_node is None:
        return DeliveryOrder(
            order_id=resolved_order_id,
            restaurant=restaurant,
            customer=customer,
            primary_route=None,
            alternative_routes=[],
            timestamp=ts,
            status="invalid_customer",
            error_message="Data pelanggan tidak valid atau belum ter-snap ke jaringan jalan.",
        )

    # 3. Snap restoran bila belum memiliki snapped_node
    rest_copy = Restaurant(**restaurant.to_dict())
    if rest_copy.snapped_node is None:
        if snap_fn is not None:
            r_node, r_coords, r_dist = snap_fn(graph, float(rest_copy.x), float(rest_copy.y))  # type: ignore[arg-type]
        else:
            r_node, r_coords, r_dist = snap_point_to_graph(
                graph,
                float(rest_copy.x),  # type: ignore[arg-type]
                float(rest_copy.y),  # type: ignore[arg-type]
                coordinate_mode=coordinate_mode,
            )

        if r_node is None or r_dist is None or r_dist > max_snap_distance_m:
            return DeliveryOrder(
                order_id=resolved_order_id,
                restaurant=rest_copy,
                customer=customer,
                primary_route=None,
                alternative_routes=[],
                timestamp=ts,
                status="snap_failed",
                error_message=(
                    f"Gagal snapping restoran '{rest_copy.name}' ke jaringan jalan "
                    f"(jarak: {r_dist} m, batas: {max_snap_distance_m} m)."
                ),
            )
        rest_copy.snapped_node = r_node
        rest_copy.snapped_coords = r_coords
        rest_copy.snap_distance_m = r_dist

    # 4. Hitung rute dengan route_engine
    active_route_fn = route_fn or default_calculate_routes
    if active_route_fn is None:
        return DeliveryOrder(
            order_id=resolved_order_id,
            restaurant=rest_copy,
            customer=customer,
            primary_route=None,
            alternative_routes=[],
            timestamp=ts,
            status="error",
            error_message="Fungsi route_engine.calculate_routes tidak tersedia.",
        )

    kwargs = dict(route_kwargs or {})
    try:
        raw_routes = active_route_fn(
            graph,
            rest_copy.snapped_node,
            customer.snapped_node,
            **kwargs,
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound) as exc:
        return DeliveryOrder(
            order_id=resolved_order_id,
            restaurant=rest_copy,
            customer=customer,
            primary_route=None,
            alternative_routes=[],
            timestamp=ts,
            status="no_route",
            error_message=f"Tidak ada rute yang dapat dicapai: {exc}",
        )
    except Exception as exc:  # Tangani error tak terduga dengan aman
        return DeliveryOrder(
            order_id=resolved_order_id,
            restaurant=rest_copy,
            customer=customer,
            primary_route=None,
            alternative_routes=[],
            timestamp=ts,
            status="error",
            error_message=f"Gagal menghitung rute: {exc}",
        )

    if not raw_routes:
        return DeliveryOrder(
            order_id=resolved_order_id,
            restaurant=rest_copy,
            customer=customer,
            primary_route=None,
            alternative_routes=[],
            timestamp=ts,
            status="no_route",
            error_message="Mesin rute tidak menemukan lintasan yang valid.",
        )

    serialized = [_serialize_route(r) for r in raw_routes]
    return DeliveryOrder(
        order_id=resolved_order_id,
        restaurant=rest_copy,
        customer=customer,
        primary_route=serialized[0],
        alternative_routes=serialized[1:],
        timestamp=ts,
        status="routed",
        error_message=None,
    )


def run_delivery_simulation(
    polygon: PolygonLike,
    graph: nx.Graph,
    restaurant: Restaurant,
    n_customers: int = 3,
    seed: Optional[int] = 42,
    max_attempts: int = 500,
    max_snap_distance_m: float = 150.0,
    min_separation_m: float = 50.0,
    min_customer_spacing_m: float = 0.0,
    coordinate_mode: CoordinateMode = "auto",
    route_fn: Optional[Callable[..., List[Any]]] = None,
    route_kwargs: Optional[Dict[str, Any]] = None,
    snap_fn: Optional[
        Callable[[nx.Graph, float, float], Tuple[Optional[Any], Optional[Tuple[float, float]], Optional[float]]]
    ] = None,
    simulation_id: Optional[str] = None,
) -> SimulationResult:
    """
    Orkestrasi penuh simulasi pengiriman:
    1. Validasi koordinat restoran.
    2. Bangkitkan calon pelanggan acak di dalam polygon dan snap ke jalan.
    3. Buat order dan hitung rute utama + alternatif untuk setiap pelanggan valid.
    """
    ts = _utc_now_iso()
    sim_id = simulation_id or f"sim_{restaurant.restaurant_id}_{seed if seed is not None else 'rand'}"
    notes: List[str] = []

    if not restaurant.has_valid_coordinates:
        return SimulationResult(
            simulation_id=sim_id,
            seed=seed,
            restaurant=restaurant,
            customers=[],
            orders=[],
            attempts_used=0,
            max_attempts=max_attempts,
            rejected_count=0,
            rejection_reasons={},
            timestamp=ts,
            status="invalid_restaurant",
            notes=[f"Restoran '{restaurant.name}' tidak memiliki koordinat valid."],
        )

    gen_result = generate_random_customers(
        polygon=polygon,
        graph=graph,
        n_customers=n_customers,
        seed=seed,
        max_attempts=max_attempts,
        max_snap_distance_m=max_snap_distance_m,
        restaurant=restaurant,
        min_separation_m=min_separation_m,
        min_customer_spacing_m=min_customer_spacing_m,
        coordinate_mode=coordinate_mode,
        snap_fn=snap_fn,
    )

    if not gen_result.customers:
        return SimulationResult(
            simulation_id=sim_id,
            seed=seed,
            restaurant=restaurant,
            customers=[],
            orders=[],
            attempts_used=gen_result.attempts_used,
            max_attempts=gen_result.max_attempts,
            rejected_count=gen_result.rejected_count,
            rejection_reasons=gen_result.rejection_reasons,
            timestamp=ts,
            status="no_valid_customers",
            notes=["Tidak ada pelanggan valid yang berhasil dibangkitkan dalam batas percobaan."],
        )

    if len(gen_result.customers) < n_customers:
        notes.append(
            f"Hanya {len(gen_result.customers)} dari {n_customers} pelanggan valid berhasil "
            f"dibangkitkan setelah {gen_result.attempts_used} percobaan."
        )

    orders: List[DeliveryOrder] = []
    for idx, cust in enumerate(gen_result.customers, start=1):
        order = create_delivery_order(
            graph=graph,
            restaurant=restaurant,
            customer=cust,
            order_id=f"ord_{idx:03d}_{cust.customer_id}",
            max_snap_distance_m=max_snap_distance_m,
            coordinate_mode=coordinate_mode,
            route_fn=route_fn,
            route_kwargs=route_kwargs,
            snap_fn=snap_fn,
        )
        orders.append(order)

    routed_count = sum(1 for o in orders if o.status == "routed")
    if routed_count == 0:
        final_status: Literal[
            "completed", "partial", "no_valid_customers", "invalid_restaurant", "no_route"
        ] = "no_route"
        notes.append("Semua order gagal menemukan rute yang dapat dicapai.")
    elif routed_count == n_customers:
        final_status = "completed"
    else:
        final_status = "partial"

    return SimulationResult(
        simulation_id=sim_id,
        seed=seed,
        restaurant=restaurant,
        customers=gen_result.customers,
        orders=orders,
        attempts_used=gen_result.attempts_used,
        max_attempts=gen_result.max_attempts,
        rejected_count=gen_result.rejected_count,
        rejection_reasons=gen_result.rejection_reasons,
        timestamp=ts,
        status=final_status,
        notes=notes,
    )