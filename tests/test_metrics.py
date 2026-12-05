"""Unit test lengkap untuk rumus metrik dan interpretasi hasil pada src/metrics.py (Prompt 10)."""

from __future__ import annotations

import unittest

from src.metrics import (
    OVERLAP_DEFINITION_NOTE,
    SNAP_SEPARATION_NOTE,
    build_distance_chart_dataframe,
    build_metrics_dataframe,
    build_tradeoff_chart_dataframe,
    calculate_detour_distance_m,
    calculate_detour_percentage,
    calculate_length_weighted_overlap_ratio,
    compute_route_metrics,
    generate_neutral_summary,
)


class TestRouteMetrics(unittest.TestCase):
    def test_detour_distance_and_percentage_standard(self) -> None:
        self.assertAlmostEqual(calculate_detour_distance_m(1250.0, 1000.0), 250.0)
        self.assertAlmostEqual(calculate_detour_percentage(1250.0, 1000.0), 25.0)

        # Rute sama dengan utama -> detour 0
        self.assertAlmostEqual(calculate_detour_distance_m(1000.0, 1000.0), 0.0)
        self.assertAlmostEqual(calculate_detour_percentage(1000.0, 1000.0), 0.0)

    def test_division_by_zero_and_invalid_inputs_protected(self) -> None:
        self.assertEqual(calculate_detour_percentage(500.0, 0.0), 0.0)
        self.assertEqual(calculate_detour_percentage(0.0, 0.0), 0.0)
        self.assertEqual(calculate_detour_percentage(500.0, -10.0), 0.0)

        self.assertEqual(calculate_length_weighted_overlap_ratio(100.0, 0.0), 0.0)
        self.assertEqual(calculate_length_weighted_overlap_ratio(0.0, 0.0), 0.0)
        self.assertEqual(calculate_length_weighted_overlap_ratio(-50.0, 200.0), 0.0)
        # Clamped maksimal 1.0
        self.assertEqual(calculate_length_weighted_overlap_ratio(500.0, 200.0), 1.0)

    def test_length_weighted_overlap_ratio_case(self) -> None:
        # Contoh kasus: 900 m jalan bersama dari 1050 m panjang alternatif -> 85.71%
        ratio = calculate_length_weighted_overlap_ratio(900.0, 1050.0)
        self.assertAlmostEqual(ratio, 900.0 / 1050.0, places=6)

    def test_compute_route_metrics_separates_snap_distance_from_road_distance(self) -> None:
        raw_routes = [
            {
                "route_id": "route_primary",
                "route_name": "Rute Utama (Dijkstra)",
                "route_type": "utama",
                "total_distance_m": 1000.0,
                "edge_count": 5,
                "node_count": 6,
                "edge_overlap_ratio": 1.0,
                "validation_status": "valid",
            },
            {
                "route_id": "route_alt_1",
                "route_name": "Alternatif #1",
                "route_type": "alternatif",
                "total_distance_m": 1200.0,
                "edge_count": 7,
                "node_count": 8,
                "edge_overlap_ratio": 0.45,
                "validation_status": "valid",
            },
            {
                "route_id": "route_alt_2",
                "route_name": "Alternatif #2",
                "route_type": "alternatif",
                "total_distance_m": 1350.0,
                "edge_count": 9,
                "node_count": 10,
                "edge_overlap_ratio": 0.20,
                "validation_status": "valid",
            },
        ]

        metrics = compute_route_metrics(
            route_results=raw_routes,
            origin_snap_distance_m=12.4,
            destination_snap_distance_m=18.6,
        )

        self.assertEqual(len(metrics), 3)

        # Rute utama: jarak jalan murni 1000 m, tidak ditambah snap 31 m
        m0 = metrics[0]
        self.assertEqual(m0.route_type, "utama")
        self.assertEqual(m0.network_distance_m, 1000.0)
        self.assertEqual(m0.network_distance_km, 1.0)
        self.assertEqual(m0.detour_distance_m, 0.0)
        self.assertEqual(m0.detour_percentage, 0.0)
        self.assertEqual(m0.edge_overlap_pct, 100.0)
        self.assertEqual(m0.origin_snap_distance_m, 12.4)
        self.assertEqual(m0.destination_snap_distance_m, 18.6)
        self.assertEqual(m0.total_access_distance_m, 31.0)

        # Alternatif #1: detour +200 m (+20%), overlap 45%
        m1 = metrics[1]
        self.assertEqual(m1.detour_distance_m, 200.0)
        self.assertEqual(m1.detour_percentage, 20.0)
        self.assertEqual(m1.edge_overlap_pct, 45.0)
        self.assertEqual(m1.origin_snap_distance_m, 12.4)
        self.assertEqual(m1.destination_snap_distance_m, 18.6)

        # DataFrame tabel & chart
        df = build_metrics_dataframe(metrics)
        self.assertEqual(len(df), 3)
        self.assertIn("Jarak Jalan (m)", df.columns)
        self.assertIn("Snap Restoran (m)", df.columns)
        self.assertIn("Snap Pelanggan (m)", df.columns)
        self.assertNotIn("ETA", " ".join(df.columns))

        dist_df = build_distance_chart_dataframe(metrics)
        self.assertEqual(len(dist_df), 3)

        trade_df = build_tradeoff_chart_dataframe(metrics)
        self.assertEqual(len(trade_df), 2)

        # Kesimpulan netral menyebut rute terpendek & koridor berbeda tanpa klaim ETA
        summary = generate_neutral_summary(metrics)
        self.assertIn("Rute Utama (Dijkstra)", summary)
        self.assertIn("Alternatif #1", summary)
        self.assertIn("Alternatif #2", summary)
        self.assertNotIn("menit", summary.lower())
        self.assertNotIn("eta", summary.lower())

    def test_single_route_neutral_summary_and_empty_handling(self) -> None:
        self.assertEqual(compute_route_metrics([]), [])
        self.assertTrue(build_metrics_dataframe([]).empty)
        self.assertIn("Belum ada hasil rute", generate_neutral_summary([]))

        only_primary = compute_route_metrics(
            [
                {
                    "route_id": "route_primary",
                    "route_type": "utama",
                    "total_distance_m": 850.0,
                    "edge_count": 4,
                    "node_count": 5,
                }
            ],
            origin_snap_distance_m=5.0,
            destination_snap_distance_m=8.0,
        )
        summary = generate_neutral_summary(only_primary)
        self.assertIn("tanpa membuat rute buatan", summary)
        self.assertTrue(bool(OVERLAP_DEFINITION_NOTE))
        self.assertTrue(bool(SNAP_SEPARATION_NOTE))


if __name__ == "__main__":
    unittest.main()
