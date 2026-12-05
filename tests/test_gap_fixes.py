"""Unit test offline untuk 6 perbaikan celah fitur (Prompt 3, 4, 7, 9)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import geopandas as gpd
import networkx as nx
from shapely.geometry import LineString, Point, Polygon, box

from src import osm_service
from src.config import CRS_WGS84
from src.osm_service import (
    AreaNotFoundError,
    create_bbox_polygon,
    create_radius_polygon,
    geocode_location_flexible,
    load_operational_area_from_bbox,
    parse_manual_restaurants_csv,
)
from src.simulation import (
    Restaurant,
    generate_random_customers,
    validate_and_snap_customer,
)


def _build_projected_test_graph() -> tuple[nx.MultiDiGraph, Polygon]:
    """Bangun graf sintetis metrik (EPSG:32749) dan poligon WGS84 uji."""
    poly_wgs84 = box(110.365, -7.790, 110.376, -7.779)

    G = nx.MultiDiGraph(crs="EPSG:32749")
    # Koordinat metrik UTM 49S sekitar (110.370, -7.785)
    # Kita gunakan koordinat WGS84 langsung pada graf ber-CRS metrik palsu? Tidak, gunakan CRS EPSG:32749 asli via Transformer.
    from pyproj import Transformer

    tr = Transformer.from_crs(CRS_WGS84, "EPSG:32749", always_xy=True)
    p1 = tr.transform(110.368, -7.785)
    p2 = tr.transform(110.373, -7.785)
    p3 = tr.transform(110.373, -7.781)

    G.add_node(1, x=p1[0], y=p1[1])
    G.add_node(2, x=p2[0], y=p2[1])
    G.add_node(3, x=p3[0], y=p3[1])

    e12 = LineString([p1, p2])
    e23 = LineString([p2, p3])
    G.add_edge(1, 2, key=0, length=float(e12.length), geometry=e12, oneway=True, highway="residential")
    G.add_edge(2, 3, key=0, length=float(e23.length), geometry=e23, oneway=False, highway="residential")
    G.add_edge(3, 2, key=0, length=float(e23.length), geometry=LineString([p3, p2]), oneway=False, highway="residential")
    return G, poly_wgs84


class TestGapFixes(unittest.TestCase):
    def test_1_create_bbox_polygon_valid_and_invalid(self) -> None:
        poly = create_bbox_polygon(min_lat=-7.790, max_lat=-7.779, min_lon=110.365, max_lon=110.376)
        self.assertTrue(poly.is_valid)
        self.assertAlmostEqual(poly.bounds[0], 110.365)
        self.assertAlmostEqual(poly.bounds[1], -7.790)
        self.assertAlmostEqual(poly.bounds[2], 110.376)
        self.assertAlmostEqual(poly.bounds[3], -7.779)

        with self.assertRaises(AreaNotFoundError):
            create_bbox_polygon(min_lat=-7.770, max_lat=-7.790, min_lon=110.365, max_lon=110.376)

        with self.assertRaises(AreaNotFoundError):
            create_bbox_polygon(min_lat=-95.0, max_lat=-7.779, min_lon=110.365, max_lon=110.376)

    def test_2_load_bbox_populates_metadata_and_graph_summary(self) -> None:
        G, _ = _build_projected_test_graph()
        empty_pois = gpd.GeoDataFrame(columns=["name", "amenity", "geometry"], crs=CRS_WGS84)

        with (
            patch.object(osm_service, "fetch_road_graph", return_value=G),
            patch.object(osm_service, "fetch_restaurants", return_value=empty_pois),
        ):
            area = load_operational_area_from_bbox(
                min_lat=-7.790,
                max_lat=-7.779,
                min_lon=110.365,
                max_lon=110.376,
                area_label="Area Uji BBox",
                use_cache=False,
            )

        self.assertEqual(area.source_type, "bbox")
        self.assertEqual(area.place_name, "Area Uji BBox")
        self.assertTrue(bool(area.fetched_at))
        self.assertEqual(area.bounds_wgs84, (110.365, -7.79, 110.376, -7.779))
        self.assertEqual(area.graph_summary["node_count"], 3)
        self.assertEqual(area.graph_summary["edge_count"], 3)
        self.assertEqual(area.graph_summary["weakly_connected_components"], 1)
        self.assertEqual(area.graph_summary["strongly_connected_components"], 2)
        self.assertEqual(area.graph_summary["oneway_edge_count"], 1)

    def test_3_parse_manual_restaurants_csv(self) -> None:
        poly = box(110.365, -7.790, 110.376, -7.779)
        csv_text = (
            "name,latitude,longitude,amenity\n"
            "Warung Dalam,-7.785,110.370,restaurant\n"
            "Warung Dalam,-7.785,110.370,restaurant\n"  # duplikat
            "Warung Luar,-7.900,110.500,fast_food\n"    # di luar poligon
            ", -7.784, 110.371, restaurant\n"           # nama kosong
            "Koordinat Rusak,abc,110.371,restaurant\n"  # koordinat invalid
            "Resto Valid 2,-7.783,110.372,fast_food\n"
        )
        records, warnings = parse_manual_restaurants_csv(csv_text, poly)

        self.assertEqual(len(records), 2)
        self.assertEqual({r["name"] for r in records}, {"Warung Dalam", "Resto Valid 2"})
        self.assertTrue(all(r["source"] == "manual" for r in records))
        self.assertEqual(len(warnings), 4)

    def test_4_customer_restaurant_min_separation(self) -> None:
        G, poly = _build_projected_test_graph()
        rest = Restaurant(
            restaurant_id="REST_1",
            name="Warung Uji",
            x=110.368,
            y=-7.785,
            source="manual",
        )

        # Titik identik harus ditolak meski min_separation_m = 0
        same_pt = validate_and_snap_customer(
            coords=(110.368, -7.785),
            polygon=poly,
            graph=G,
            max_snap_distance_m=200.0,
            source_crs=CRS_WGS84,
            restaurant=rest,
            min_separation_m=0.0,
        )
        self.assertFalse(same_pt.is_valid)
        self.assertEqual(same_pt.status, "rejected_identical_to_restaurant")

        # Titik ~11 m dari restoran harus ditolak jika min_separation_m = 50 m
        close_pt = validate_and_snap_customer(
            coords=(110.3681, -7.785),
            polygon=poly,
            graph=G,
            max_snap_distance_m=200.0,
            source_crs=CRS_WGS84,
            restaurant=rest,
            min_separation_m=50.0,
        )
        self.assertFalse(close_pt.is_valid)
        self.assertEqual(close_pt.status, "rejected_too_close_to_restaurant")

        # Titik ~550 m dari restoran pada ruas jalan harus valid
        far_pt = validate_and_snap_customer(
            coords=(110.373, -7.785),
            polygon=poly,
            graph=G,
            max_snap_distance_m=200.0,
            source_crs=CRS_WGS84,
            restaurant=rest,
            min_separation_m=50.0,
        )
        self.assertTrue(far_pt.is_valid)
        self.assertEqual(far_pt.status, "valid")

        # Generator acak dengan min_separation_m mematuhi jarak minimum
        gen = generate_random_customers(
            polygon=poly,
            graph=G,
            count=3,
            seed=42,
            max_snap_distance_m=250.0,
            max_attempts_per_customer=100,
            source_crs=CRS_WGS84,
            restaurant=rest,
            min_separation_m=150.0,
        )
        self.assertGreaterEqual(len(gen["customers"]), 1)
        for cust in gen["customers"]:
            self.assertTrue(cust.is_valid)
            self.assertNotEqual(cust.original_coords, (rest.x, rest.y))

    def test_5_flexible_location_search_landmark_and_large_city(self) -> None:
        # a) create_radius_polygon valid & invalid
        r_poly = create_radius_polygon(center_lat=-7.7926, center_lon=110.3658, radius_km=1.5)
        self.assertTrue(r_poly.is_valid)
        self.assertFalse(r_poly.is_empty)

        with self.assertRaises(AreaNotFoundError):
            create_radius_polygon(center_lat=-7.7926, center_lon=110.3658, radius_km=0.01)

        # b) Landmark / Point fallback via ox.geocode saat geocode_to_gdf gagal mengembalikan poligon
        with (
            patch.object(osm_service.ox, "geocode_to_gdf", side_effect=TypeError("Not a polygon")),
            patch.object(osm_service.ox, "geocode", return_value=(-7.7713, 110.3775)),
        ):
            disp, poly, src_type, note = geocode_location_flexible("Kampus UGM", radius_km=1.5)
        self.assertEqual(src_type, "radius")
        self.assertIn("Radius 1.50 km", disp)
        self.assertTrue(poly.is_valid)
        self.assertIsNotNone(note)

        # c) Kota besar (> 50 km2) otomatis dikonversi menjadi poligon radius dari centroid
        huge_poly = box(110.0, -8.5, 111.0, -7.5)
        huge_gdf = gpd.GeoDataFrame(
            {"display_name": ["Kota Besar Uji"]},
            geometry=[huge_poly],
            crs=CRS_WGS84,
        )
        with patch.object(osm_service.ox, "geocode_to_gdf", return_value=huge_gdf):
            disp2, poly2, src_type2, note2 = geocode_location_flexible("Kota Besar Uji", radius_km=2.0)
        self.assertEqual(src_type2, "radius")
        self.assertIn("Radius 2.00 km", disp2)
        self.assertTrue(poly2.is_valid)
        self.assertIn("melebihi batas aman", note2 or "")

        # d) Poligon kecil (<= 50 km2) dipertahankan bila force_radius=False, dan jadi radius bila force_radius=True
        small_poly = box(110.365, -7.790, 110.376, -7.779)
        small_gdf = gpd.GeoDataFrame(
            {"display_name": ["Kecamatan Uji"]},
            geometry=[small_poly],
            crs=CRS_WGS84,
        )
        with patch.object(osm_service.ox, "geocode_to_gdf", return_value=small_gdf):
            _, _, src_type3, note3 = geocode_location_flexible("Kecamatan Uji", radius_km=1.0, force_radius=False)
            _, _, src_type4, note4 = geocode_location_flexible("Kecamatan Uji", radius_km=1.0, force_radius=True)
        self.assertEqual(src_type3, "place_name")
        self.assertIsNone(note3)
        self.assertEqual(src_type4, "radius")
        self.assertIsNotNone(note4)


if __name__ == "__main__":
    unittest.main()
