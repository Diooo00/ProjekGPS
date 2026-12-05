"""Modul perhitungan metrik evaluasi efisiensi rute dan interpretasi hasil (Prompt 10).

Aturan metodologis:
- Seluruh jarak rute dihitung dari panjang ruas jaringan jalan graf (meter), bukan garis lurus.
- Jarak akses snapping (titik asli bangunan ke titik proyeksi ruas jalan) selalu dipisahkan
  dari jarak jaringan jalan agar perbandingan antar-rute jujur dan transparan.
- Definisi Edge Overlap Ratio (Opsi A - Berbobot Panjang):
  denominator menggunakan total panjang (meter) rute yang dibandingkan (rute alternatif),
  sedangkan numerator adalah jumlah panjang (meter) edge berarah yang sama dengan rute utama.
- Tidak menghasilkan estimasi waktu tempuh (ETA) karena MVP tidak memodelkan kecepatan/lalu lintas.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence

import pandas as pd


OVERLAP_DEFINITION_NOTE: str = (
    "Edge Overlap Ratio dihitung berbasis panjang ruas jalan (meter): "
    "(Total panjang edge bersama dengan rute utama) / (Total panjang rute yang dibandingkan) x 100%."
)

SNAP_SEPARATION_NOTE: str = (
    "Jarak rute pada tabel adalah jarak murni pada jaringan jalan OpenStreetMap (meter/km). "
    "Jarak akses snapping restoran dan pelanggan ditampilkan terpisah dan tidak dicampurkan ke panjang jalan."
)


@dataclass(frozen=True)
class RouteMetrics:
    """Metrik terstruktur untuk satu opsi rute (utama atau alternatif)."""

    route_id: str
    route_name: str
    route_type: str  # "utama" | "alternatif"
    network_distance_m: float
    network_distance_km: float
    edge_count: int
    node_count: int
    detour_distance_m: float
    detour_percentage: float
    edge_overlap_ratio: float
    edge_overlap_pct: float
    origin_snap_distance_m: float
    destination_snap_distance_m: float
    total_access_distance_m: float
    validation_status: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _safe_non_negative_float(value: Any, default: float = 0.0) -> float:
    """Konversi nilai numerik secara aman dan pastikan berhingga serta non-negatif."""
    if value is None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num) or num < 0.0:
        return default
    return num


def calculate_detour_distance_m(route_distance_m: float, primary_distance_m: float) -> float:
    """Menghitung selisih jarak (meter) rute terhadap rute utama."""
    r_dist = _safe_non_negative_float(route_distance_m)
    p_dist = _safe_non_negative_float(primary_distance_m)
    return max(0.0, r_dist - p_dist)


def calculate_detour_percentage(route_distance_m: float, primary_distance_m: float) -> float:
    """Menghitung persentase tambahan jarak (%) terhadap rute utama dengan proteksi bagi nol."""
    p_dist = _safe_non_negative_float(primary_distance_m)
    if p_dist <= 0.0:
        return 0.0
    detour_m = calculate_detour_distance_m(route_distance_m, p_dist)
    return (detour_m / p_dist) * 100.0


def calculate_length_weighted_overlap_ratio(
    shared_length_m: float,
    compared_route_length_m: float,
) -> float:
    """Menghitung Edge Overlap Ratio (0.0 - 1.0) berbobot panjang dengan denominator panjang rute dibandingkan."""
    denom = _safe_non_negative_float(compared_route_length_m)
    if denom <= 0.0:
        return 0.0
    num = _safe_non_negative_float(shared_length_m)
    return min(1.0, max(0.0, num / denom))


def compute_route_metrics(
    route_results: Sequence[Dict[str, Any]],
    origin_snap_distance_m: float = 0.0,
    destination_snap_distance_m: float = 0.0,
) -> List[RouteMetrics]:
    """Menghitung metrik evaluasi konsisten untuk daftar hasil rute (utama dan alternatif)."""
    if not route_results:
        return []

    origin_snap = round(_safe_non_negative_float(origin_snap_distance_m), 2)
    dest_snap = round(_safe_non_negative_float(destination_snap_distance_m), 2)
    total_access = round(origin_snap + dest_snap, 2)

    # Identifikasi rute utama sebagai referensi detour
    primary_route = next(
        (r for r in route_results if str(r.get("route_type", "")).lower() == "utama"),
        route_results[0],
    )
    primary_dist_m = _safe_non_negative_float(primary_route.get("total_distance_m", 0.0))

    metrics_list: List[RouteMetrics] = []
    alt_counter = 0

    for idx, route in enumerate(route_results):
        is_primary = str(route.get("route_type", "")).lower() == "utama" or (
            idx == 0 and str(route.get("route_type", "")).lower() != "alternatif"
        )
        if not is_primary:
            alt_counter += 1

        dist_m = _safe_non_negative_float(route.get("total_distance_m", 0.0))
        dist_km = dist_m / 1000.0

        edge_count = int(route.get("edge_count", len(route.get("edge_path", []))))
        node_count = int(route.get("node_count", len(route.get("node_path", []))))

        if is_primary:
            detour_m = 0.0
            detour_pct = 0.0
            overlap_ratio = 1.0
        else:
            detour_m = calculate_detour_distance_m(dist_m, primary_dist_m)
            detour_pct = calculate_detour_percentage(dist_m, primary_dist_m)
            raw_overlap = route.get("edge_overlap_ratio", 0.0)
            overlap_ratio = min(1.0, max(0.0, _safe_non_negative_float(raw_overlap, 0.0)))

        default_name = "Rute Utama (Dijkstra)" if is_primary else f"Alternatif #{alt_counter}"
        route_id = str(route.get("route_id") or ("route_primary" if is_primary else f"route_alt_{alt_counter}"))
        route_name = str(route.get("route_name") or default_name)
        status = str(route.get("validation_status", "valid")).lower()

        metrics_list.append(
            RouteMetrics(
                route_id=route_id,
                route_name=route_name,
                route_type="utama" if is_primary else "alternatif",
                network_distance_m=round(dist_m, 1),
                network_distance_km=round(dist_km, 3),
                edge_count=max(0, edge_count),
                node_count=max(0, node_count),
                detour_distance_m=round(detour_m, 1),
                detour_percentage=round(detour_pct, 2),
                edge_overlap_ratio=round(overlap_ratio, 4),
                edge_overlap_pct=round(overlap_ratio * 100.0, 1),
                origin_snap_distance_m=origin_snap,
                destination_snap_distance_m=dest_snap,
                total_access_distance_m=total_access,
                validation_status=status,
            )
        )

    return metrics_list


def build_metrics_dataframe(metrics_list: Sequence[RouteMetrics]) -> pd.DataFrame:
    """Membentuk DataFrame tabel perbandingan rute dengan pembulatan wajar dan satuan jelas."""
    if not metrics_list:
        return pd.DataFrame(
            columns=[
                "ID Rute",
                "Nama Rute",
                "Jenis",
                "Jarak Jalan (m)",
                "Jarak Jalan (km)",
                "Selisih / Detour (m)",
                "Detour (%)",
                "Edge Overlap (%)",
                "Jumlah Edge",
                "Jumlah Node",
                "Snap Restoran (m)",
                "Snap Pelanggan (m)",
                "Status",
            ]
        )

    rows = [
        {
            "ID Rute": m.route_id,
            "Nama Rute": m.route_name,
            "Jenis": "Utama" if m.route_type == "utama" else "Alternatif",
            "Jarak Jalan (m)": m.network_distance_m,
            "Jarak Jalan (km)": m.network_distance_km,
            "Selisih / Detour (m)": m.detour_distance_m,
            "Detour (%)": m.detour_percentage,
            "Edge Overlap (%)": m.edge_overlap_pct,
            "Jumlah Edge": m.edge_count,
            "Jumlah Node": m.node_count,
            "Snap Restoran (m)": m.origin_snap_distance_m,
            "Snap Pelanggan (m)": m.destination_snap_distance_m,
            "Status": m.validation_status.upper(),
        }
        for m in metrics_list
    ]
    return pd.DataFrame(rows)


def build_distance_chart_dataframe(metrics_list: Sequence[RouteMetrics]) -> pd.DataFrame:
    """DataFrame ringkas untuk visualisasi batang perbandingan jarak jaringan (km)."""
    if not metrics_list:
        return pd.DataFrame(columns=["Nama Rute", "Jarak Jaringan (km)"]).set_index("Nama Rute")
    df = pd.DataFrame(
        [
            {
                "Nama Rute": m.route_name,
                "Jarak Jaringan (km)": m.network_distance_km,
            }
            for m in metrics_list
        ]
    )
    return df.set_index("Nama Rute")


def build_tradeoff_chart_dataframe(metrics_list: Sequence[RouteMetrics]) -> pd.DataFrame:
    """DataFrame ringkas untuk visualisasi Detour (%) vs Edge Overlap (%) rute alternatif."""
    alts = [m for m in metrics_list if m.route_type == "alternatif"]
    if not alts:
        return pd.DataFrame(columns=["Nama Rute", "Detour (%)", "Edge Overlap (%)"]).set_index("Nama Rute")
    df = pd.DataFrame(
        [
            {
                "Nama Rute": m.route_name,
                "Detour (%)": m.detour_percentage,
                "Edge Overlap (%)": m.edge_overlap_pct,
            }
            for m in alts
        ]
    )
    return df.set_index("Nama Rute")


def generate_neutral_summary(metrics_list: Sequence[RouteMetrics]) -> str:
    """Menyusun kesimpulan interpretasi hasil yang netral dan berbasis fakta matematis."""
    if not metrics_list:
        return "Belum ada hasil rute yang dapat dianalisis."

    primary = next((m for m in metrics_list if m.route_type == "utama"), metrics_list[0])
    alts = [m for m in metrics_list if m.route_type == "alternatif"]

    base_text = (
        f"**{primary.route_name}** merupakan lintasan terpendek pada jaringan jalan berarah "
        f"dengan jarak **{primary.network_distance_km:.3f} km** ({primary.network_distance_m:.1f} m) "
        f"melalui **{primary.edge_count} edge** dan **{primary.node_count} node**. "
        f"Secara terpisah, jarak akses snapping tercatat sebesar **{primary.origin_snap_distance_m:.1f} m** "
        f"(restoran) dan **{primary.destination_snap_distance_m:.1f} m** (pelanggan)."
    )

    if not alts:
        return (
            f"{base_text} Tidak ditemukan rute alternatif yang memenuhi batas detour dan overlap saat ini, "
            "sehingga hanya rute utama yang ditampilkan tanpa membuat rute buatan."
        )

    closest_alt = min(alts, key=lambda m: m.detour_distance_m)
    most_distinct_alt = min(alts, key=lambda m: m.edge_overlap_ratio)

    alt_text = (
        f" Ditemukan **{len(alts)} rute alternatif** yang valid secara topologi graf. "
        f"Alternatif dengan tambahan jarak terkecil adalah **{closest_alt.route_name}** "
        f"(+{closest_alt.detour_distance_m:.1f} m atau +{closest_alt.detour_percentage:.2f}%, "
        f"overlap {closest_alt.edge_overlap_pct:.1f}%), sedangkan alternatif dengan koridor paling berbeda "
        f"adalah **{most_distinct_alt.route_name}** (overlap {most_distinct_alt.edge_overlap_pct:.1f}%, "
        f"detour +{most_distinct_alt.detour_percentage:.2f}%). "
        "Secara objektif, rute utama meminimalkan panjang jaringan jalan, sementara rute alternatif "
        "memberikan opsi koridor berbeda dengan konsekuensi tambahan jarak tertentu."
    )
    return base_text + alt_text
