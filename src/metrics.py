from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Literal, Sequence

OverlapDenominatorMode = Literal["alt_edges", "primary_edges", "union_edges"]


@dataclass(frozen=True)
class RouteMetricsInput:
    """Input metrik mentah untuk satu kandidat rute."""

    route_id: str
    label: str
    is_primary: bool = False
    network_distance_m: float = 0.0
    edge_ids: Sequence[object] = field(default_factory=tuple)
    node_ids: Sequence[object] = field(default_factory=tuple)
    origin_snap_distance_m: float = 0.0
    destination_snap_distance_m: float = 0.0
    # Opsional: hanya diisi jika ada model kecepatan eksplisit
    assumed_speed_kmh: float | None = None


@dataclass(frozen=True)
class RouteMetricsResult:
    """Hasil perhitungan metrik terstandar untuk satu rute."""

    route_id: str
    label: str
    is_primary: bool

    # 1. Jarak jaringan jalan
    network_distance_m: float
    network_distance_km: float

    # 2 & 3. Topologi graf
    edge_count: int
    node_count: int

    # 4 & 5. Perbandingan terhadap rute utama
    distance_diff_m: float
    distance_diff_km: float
    detour_pct: float

    # 6. Tumpang tindih edge
    shared_edge_count: int
    edge_overlap_ratio: float
    overlap_denominator_mode: OverlapDenominatorMode
    overlap_denominator_count: int

    # 7. Jarak snapping (terpisah dari jarak jaringan)
    origin_snap_distance_m: float
    destination_snap_distance_m: float
    total_snap_distance_m: float

    # Opsional: total dengan akses bila diaktifkan secara eksplisit
    include_access_in_total: bool
    combined_travel_distance_m: float
    combined_travel_distance_km: float

    # Opsional: estimasi waktu hanya jika model kecepatan eksplisit diberikan
    estimated_travel_minutes: float | None = None
    assumed_speed_kmh: float | None = None


def _safe_non_negative(value: float | None) -> float:
    if value is None:
        return 0.0
    val = float(value)
    return val if val > 0.0 else 0.0


def compute_distance_diff_m(alt_distance_m: float, primary_distance_m: float) -> float:
    """Selisih jarak (m) = jarak rute ini - jarak rute utama."""
    return float(alt_distance_m) - float(primary_distance_m)


def compute_detour_pct(alt_distance_m: float, primary_distance_m: float) -> float:
    """
    Persentase tambahan jarak (detour %) = ((jarak - jarak utama) / jarak utama) * 100%.
    Dilindungi dari pembagian dengan nol.
    """
    base = float(primary_distance_m)
    if base <= 0.0:
        return 0.0
    return ((float(alt_distance_m) - base) / base) * 100.0


def compute_edge_overlap_ratio(
    route_edges: Iterable[object],
    primary_edges: Iterable[object],
    denominator_mode: OverlapDenominatorMode = "alt_edges",
) -> tuple[int, int, float]:
    """
    Menghitung edge overlap ratio terhadap rute utama.

    Mengembalikan tuple:
        (shared_edge_count, denominator_count, overlap_ratio)

    Definisi denominator:
    - "alt_edges" (default): jumlah edge unik pada rute yang dievaluasi.
      Untuk rute utama itu sendiri, rasionya 1.0 bila memiliki minimal 1 edge,
      atau 0.0 bila kosong.
    - "primary_edges": jumlah edge unik pada rute utama.
    - "union_edges": jumlah edge unik gabungan antara rute ini dan rute utama.
    """
    r_set = set(route_edges)
    p_set = set(primary_edges)
    shared = len(r_set.intersection(p_set))

    if denominator_mode == "primary_edges":
        denom = len(p_set)
    elif denominator_mode == "union_edges":
        denom = len(r_set.union(p_set))
    else:  # "alt_edges"
        denom = len(r_set)

    if denom <= 0:
        return shared, denom, 0.0

    ratio = shared / denom
    # Clamp numerik aman ke [0.0, 1.0]
    ratio = max(0.0, min(1.0, float(ratio)))
    return shared, denom, ratio


def compute_combined_distance_m(
    network_distance_m: float,
    origin_snap_distance_m: float,
    destination_snap_distance_m: float,
) -> float:
    """
    Aturan penjumlahan jarak akses yang konsisten untuk semua rute:
    jarak_jaringan_m + origin_snap_distance_m + destination_snap_distance_m.
    """
    return (
        _safe_non_negative(network_distance_m)
        + _safe_non_negative(origin_snap_distance_m)
        + _safe_non_negative(destination_snap_distance_m)
    )


def compute_estimated_minutes(
    distance_m: float,
    speed_kmh: float | None,
) -> float | None:
    """
    Menghitung estimasi waktu tempuh (menit) HANYA jika speed_kmh > 0 diberikan
    secara eksplisit sebagai model kecepatan asumsi.
    """
    if speed_kmh is None or speed_kmh <= 0.0:
        return None
    dist_km = _safe_non_negative(distance_m) / 1000.0
    return (dist_km / float(speed_kmh)) * 60.0


def evaluate_routes(
    routes: Sequence[RouteMetricsInput],
    primary_route_id: str | None = None,
    overlap_denominator_mode: OverlapDenominatorMode = "alt_edges",
    include_access_in_total: bool = False,
) -> list[RouteMetricsResult]:
    """Menghitung seluruh metrik untuk daftar rute secara konsisten."""
    if not routes:
        return []

    primary: RouteMetricsInput | None = None
    if primary_route_id is not None:
        for r in routes:
            if r.route_id == primary_route_id:
                primary = r
                break
    if primary is None:
        for r in routes:
            if r.is_primary:
                primary = r
                break
    if primary is None:
        primary = routes[0]

    primary_net_m = _safe_non_negative(primary.network_distance_m)
    primary_edges = primary.edge_ids

    results: list[RouteMetricsResult] = []
    for r in routes:
        net_m = _safe_non_negative(r.network_distance_m)
        net_km = net_m / 1000.0

        snap_o = _safe_non_negative(r.origin_snap_distance_m)
        snap_d = _safe_non_negative(r.destination_snap_distance_m)
        snap_total = snap_o + snap_d

        diff_m = compute_distance_diff_m(net_m, primary_net_m)
        diff_km = diff_m / 1000.0
        detour_pct = compute_detour_pct(net_m, primary_net_m)

        shared_cnt, denom_cnt, overlap_ratio = compute_edge_overlap_ratio(
            route_edges=r.edge_ids,
            primary_edges=primary_edges,
            denominator_mode=overlap_denominator_mode,
        )

        combined_m = (
            compute_combined_distance_m(net_m, snap_o, snap_d)
            if include_access_in_total
            else net_m
        )
        combined_km = combined_m / 1000.0

        est_minutes = compute_estimated_minutes(combined_m, r.assumed_speed_kmh)

        results.append(
            RouteMetricsResult(
                route_id=r.route_id,
                label=r.label,
                is_primary=(r.route_id == primary.route_id),
                network_distance_m=net_m,
                network_distance_km=net_km,
                edge_count=len(r.edge_ids),
                node_count=len(r.node_ids),
                distance_diff_m=diff_m,
                distance_diff_km=diff_km,
                detour_pct=detour_pct,
                shared_edge_count=shared_cnt,
                edge_overlap_ratio=overlap_ratio,
                overlap_denominator_mode=overlap_denominator_mode,
                overlap_denominator_count=denom_cnt,
                origin_snap_distance_m=snap_o,
                destination_snap_distance_m=snap_d,
                total_snap_distance_m=snap_total,
                include_access_in_total=include_access_in_total,
                combined_travel_distance_m=combined_m,
                combined_travel_distance_km=combined_km,
                estimated_travel_minutes=est_minutes,
                assumed_speed_kmh=r.assumed_speed_kmh if est_minutes is not None else None,
            )
        )

    return results


def build_neutral_conclusion(results: Sequence[RouteMetricsResult]) -> str:
    """
    Menghasilkan kesimpulan netral berbasis jarak jaringan jalan:
    rute terpendek memiliki jarak jaringan paling kecil; rute alternatif dapat
    lebih panjang tetapi menawarkan pilihan koridor berbeda.
    """
    if not results:
        return "Belum ada hasil rute untuk dievaluasi."

    shortest = min(results, key=lambda item: item.network_distance_m)
    alternatives = [item for item in results if item.route_id != shortest.route_id]

    base_text = (
        f"Rute terpendek berdasarkan jarak jaringan jalan adalah **{shortest.label}** "
        f"dengan jarak **{shortest.network_distance_m:,.1f} m** "
        f"(**{shortest.network_distance_km:.3f} km**)."
    )

    if not alternatives:
        return f"{base_text} Tidak ada rute alternatif pembanding pada skenario ini."

    diverse_alts = [
        alt for alt in alternatives if alt.edge_overlap_ratio < 1.0 or alt.network_distance_m > shortest.network_distance_m
    ]
    if diverse_alts:
        return (
            f"{base_text} Rute alternatif dapat memiliki jarak jaringan yang sama atau lebih "
            f"panjang, namun memberikan pilihan koridor jalan yang berbeda (ditunjukkan oleh "
            f"variasi *edge overlap ratio* dan *detour %*)."
        )

    return (
        f"{base_text} Rute alternatif pada hasil ini memiliki jarak jaringan dan koridor "
        f"yang setara dengan rute terpendek."
    )