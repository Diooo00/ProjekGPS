"""Visualisasi peta interaktif Folium + Streamlit-Folium dengan penanganan multi-CRS."""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import folium
import networkx as nx
from branca.element import MacroElement, Template
from pyproj import CRS, Transformer
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, mapping
from shapely.ops import transform as shapely_transform
from streamlit_folium import st_folium

from src.config import CRS_WGS84, MAP_DEFAULT_ZOOM, OSM_ATTRIBUTION, ROUTE_COLORS

PolygonLike = Union[Polygon, MultiPolygon, Sequence[Tuple[float, float]]]


# ---------------------------------------------------------------------------
# Palet Warna & Konfigurasi Tampilan (sinkron dengan src/config.py)
# ---------------------------------------------------------------------------

PRIMARY_ROUTE_COLOR = ROUTE_COLORS["primary"]
ALTERNATIVE_ROUTE_COLORS: Tuple[str, ...] = (
    ROUTE_COLORS["alternative_1"],
    ROUTE_COLORS["alternative_2"],
    ROUTE_COLORS["alternative_3"],
    ROUTE_COLORS["alternative_4"],
    "#CA8A04",
)
SNAP_CONNECTOR_COLOR = ROUTE_COLORS["snap_connector"]
SNAP_NODE_FILL = "#FACC15"
SNAP_NODE_BORDER = "#0F172A"
AREA_BORDER_COLOR = ROUTE_COLORS["boundary"]
AREA_FILL_COLOR = "#64748B"
ROAD_NETWORK_COLOR = "#9CA3AF"


@dataclass
class MapLayerConfig:
    show_area: bool = True
    show_road_network: bool = False
    show_snapping: bool = True
    show_alternatives: bool = True
    show_legend: bool = True
    max_road_edges: int = 2500


# ---------------------------------------------------------------------------
# Utilitas CRS & Konversi Koordinat ke EPSG:4326 [lat, lon]
# ---------------------------------------------------------------------------

def _build_to_wgs84_transformer(source_crs: Optional[Union[str, int, CRS]]) -> Optional[Transformer]:
    """Bangun transformer ke EPSG:4326 hanya jika source_crs bukan WGS84."""
    if source_crs is None:
        return None
    crs_obj = CRS.from_user_input(source_crs)
    if crs_obj.to_epsg() == 4326:
        return None
    return Transformer.from_crs(crs_obj, CRS.from_epsg(4326), always_xy=True)


def _resolve_graph_crs(
    graph: Optional[nx.Graph],
    graph_crs: Optional[Union[str, int, CRS]] = None,
) -> Optional[Union[str, int, CRS]]:
    if graph_crs is not None:
        return graph_crs
    if graph is not None and graph.graph.get("crs") is not None:
        return graph.graph.get("crs")
    return CRS_WGS84


def _xy_to_latlon(
    x: float,
    y: float,
    transformer: Optional[Transformer] = None,
) -> List[float]:
    if transformer is not None:
        lon, lat = transformer.transform(float(x), float(y))
    else:
        lon, lat = float(x), float(y)
    return [float(lat), float(lon)]


def _normalize_polygon(polygon: PolygonLike) -> Union[Polygon, MultiPolygon]:
    if isinstance(polygon, (Polygon, MultiPolygon)):
        return polygon
    return Polygon(polygon)


def _geometry_to_wgs84(
    geom: Any,
    transformer: Optional[Transformer] = None,
) -> Any:
    if transformer is None:
        return geom
    return shapely_transform(lambda x, y, z=None: transformer.transform(x, y), geom)


def _extract_attr(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _format_distance(distance_m: Optional[float]) -> str:
    if distance_m is None:
        return "N/A"
    if distance_m >= 1000.0:
        return f"{distance_m / 1000.0:.2f} km ({distance_m:.0f} m)"
    return f"{distance_m:.1f} m"


def _looks_projected_xy(points: Sequence[Tuple[float, float]]) -> bool:
    for x, y in points:
        if abs(x) > 180.0 or abs(y) > 90.0:
            return True
    return False


def _extract_route_latlon_coords(
    route: Dict[str, Any],
    graph: Optional[nx.Graph] = None,
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    graph_crs: Optional[Union[str, int, CRS]] = None,
) -> List[List[float]]:
    """Ambil koordinat [lat, lon] rute secara akurat dengan deteksi CRS otomatis."""
    geom = route.get("geometry")
    xy_points: List[Tuple[float, float]] = []
    used_graph_coords = False

    # Prioritas 1: geometry langsung dari route_engine / DeliveryOrder
    if geom is not None:
        if isinstance(geom, LineString):
            xy_points = [(float(x), float(y)) for x, y in geom.coords]
        elif isinstance(geom, MultiLineString):
            for part in geom.geoms:
                for pt in part.coords:
                    xy_coord = (float(pt[0]), float(pt[1]))
                    if not xy_points or xy_points[-1] != xy_coord:
                        xy_points.append(xy_coord)
        elif isinstance(geom, (list, tuple)) and len(geom) >= 2:
            for pt in geom:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    xy_points.append((float(pt[0]), float(pt[1])))

    # Prioritas 2: rekonstruksi dari edge_path di graph
    if len(xy_points) < 2 and graph is not None and route.get("edge_path"):
        used_graph_coords = True
        for edge_item in route["edge_path"]:
            if len(edge_item) == 3:
                u, v, key = edge_item
                if not graph.has_edge(u, v, key=key):
                    continue
                edge_data = graph.get_edge_data(u, v, key) or {}
            else:
                u, v = edge_item[0], edge_item[1]
                if not graph.has_edge(u, v):
                    continue
                raw = graph.get_edge_data(u, v) or {}
                edge_data = next(iter(raw.values()), {}) if graph.is_multigraph() else raw

            edge_geom = edge_data.get("geometry")
            if isinstance(edge_geom, LineString):
                seg_pts = [(float(x), float(y)) for x, y in edge_geom.coords]
            else:
                nu = graph.nodes[u]
                nv = graph.nodes[v]
                seg_pts = [(float(nu["x"]), float(nu["y"])), (float(nv["x"]), float(nv["y"]))]

            for pt in seg_pts:
                if not xy_points or xy_points[-1] != pt:
                    xy_points.append(pt)

    # Prioritas 3: fallback node_path
    if len(xy_points) < 2 and graph is not None and route.get("node_path"):
        used_graph_coords = True
        for nid in route["node_path"]:
            if nid in graph.nodes:
                ndata = graph.nodes[nid]
                if "x" in ndata and "y" in ndata:
                    xy_points.append((float(ndata["x"]), float(ndata["y"])))

    if not xy_points:
        return []

    resolved_graph_crs = _resolve_graph_crs(graph, graph_crs)
    if used_graph_coords:
        active_crs = resolved_graph_crs
    elif route.get("crs") is not None:
        active_crs = route.get("crs")
    elif _looks_projected_xy(xy_points):
        active_crs = resolved_graph_crs
    else:
        active_crs = source_crs

    transformer = _build_to_wgs84_transformer(active_crs)
    return [_xy_to_latlon(x, y, transformer) for x, y in xy_points]


# ---------------------------------------------------------------------------
# Builder Layer Folium
# ---------------------------------------------------------------------------

def create_base_map(
    center_latlon: Tuple[float, float] = (-7.7956, 110.3695),
    zoom_start: int = MAP_DEFAULT_ZOOM,
) -> folium.Map:
    """Buat peta dasar Folium dengan attribution OpenStreetMap."""
    m = folium.Map(
        location=[float(center_latlon[0]), float(center_latlon[1])],
        zoom_start=zoom_start,
        tiles=None,
        control_scale=True,
        attribution_control=True,
    )
    folium.TileLayer(
        tiles="OpenStreetMap",
        name="OpenStreetMap",
        attr=f"© <a href='https://www.openstreetmap.org/copyright'>{OSM_ATTRIBUTION}</a>",
        control=False,
    ).add_to(m)
    return m


def add_area_layer(
    fmap: folium.Map,
    polygon: PolygonLike,
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    layer_name: str = "Wilayah Operasional",
    show: bool = True,
) -> List[List[float]]:
    """Tambahkan batas polygon wilayah operasional."""
    transformer = _build_to_wgs84_transformer(source_crs)
    poly_wgs84 = _geometry_to_wgs84(_normalize_polygon(polygon), transformer)

    group = folium.FeatureGroup(name=layer_name, show=show)
    folium.GeoJson(
        data=mapping(poly_wgs84),
        name=layer_name,
        style_function=lambda _: {
            "color": AREA_BORDER_COLOR,
            "weight": 2.5,
            "fillColor": AREA_FILL_COLOR,
            "fillOpacity": 0.08,
            "dashArray": "6, 4",
        },
        tooltip=folium.Tooltip(layer_name),
    ).add_to(group)
    group.add_to(fmap)

    minx, miny, maxx, maxy = poly_wgs84.bounds
    return [[float(miny), float(minx)], [float(maxy), float(maxx)]]


def add_road_network_layer(
    fmap: folium.Map,
    graph: nx.Graph,
    graph_crs: Optional[Union[str, int, CRS]] = None,
    layer_name: str = "Jaringan Jalan",
    show: bool = False,
    max_edges: int = 2500,
) -> None:
    """Tambahkan layer jaringan jalan opsional (menggunakan CRS graf)."""
    if graph is None or graph.number_of_edges() == 0:
        return

    resolved_crs = _resolve_graph_crs(graph, graph_crs)
    transformer = _build_to_wgs84_transformer(resolved_crs)
    group = folium.FeatureGroup(name=layer_name, show=show)

    for idx, (u, v, data) in enumerate(graph.edges(data=True)):
        if idx >= max_edges:
            break
        geom = data.get("geometry")
        if isinstance(geom, LineString):
            coords = [_xy_to_latlon(x, y, transformer) for x, y in geom.coords]
        else:
            nu = graph.nodes[u]
            nv = graph.nodes[v]
            if "x" not in nu or "y" not in nu or "x" not in nv or "y" not in nv:
                continue
            coords = [
                _xy_to_latlon(nu["x"], nu["y"], transformer),
                _xy_to_latlon(nv["x"], nv["y"], transformer),
            ]

        folium.PolyLine(
            locations=coords,
            color=ROAD_NETWORK_COLOR,
            weight=1.5,
            opacity=0.45,
        ).add_to(group)

    group.add_to(fmap)


def add_restaurant_markers(
    fmap: folium.Map,
    restaurants: Sequence[Any],
    selected_restaurant_id: Optional[str] = None,
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    layer_name: str = "Restoran",
    show: bool = True,
) -> List[List[float]]:
    """Tambahkan marker restoran (restoran terpilih dibedakan warnanya)."""
    transformer = _build_to_wgs84_transformer(source_crs)
    group = folium.FeatureGroup(name=layer_name, show=show)
    bounds_pts: List[List[float]] = []

    for rest in restaurants:
        rx = _extract_attr(rest, "x")
        if rx is None:
            rx = _extract_attr(rest, "lon")
        ry = _extract_attr(rest, "y")
        if ry is None:
            ry = _extract_attr(rest, "lat")
        if rx is None or ry is None:
            continue

        rest_id = str(_extract_attr(rest, "restaurant_id", ""))
        name = html.escape(str(_extract_attr(rest, "name", "Restoran")))
        source = html.escape(str(_extract_attr(rest, "source", "manual")).upper())
        snap_dist = _extract_attr(rest, "snap_distance_m")
        is_selected = selected_restaurant_id is not None and rest_id == str(selected_restaurant_id)

        latlon = _xy_to_latlon(rx, ry, transformer)
        bounds_pts.append(latlon)

        popup_html = (
            f"<b>{name}</b><br>"
            f"ID: <code>{html.escape(rest_id)}</code><br>"
            f"Sumber: {source}<br>"
            f"Koordinat: {latlon[0]:.5f}, {latlon[1]:.5f}<br>"
            f"Jarak snap: {_format_distance(snap_dist)}"
        )
        folium.Marker(
            location=latlon,
            tooltip=f"Restoran: {name}" + (" (Dipilih)" if is_selected else ""),
            popup=folium.Popup(popup_html, max_width=260),
            icon=folium.Icon(
                color="darkred" if is_selected else "lightred",
                icon="utensils",
                prefix="fa",
            ),
        ).add_to(group)

    group.add_to(fmap)
    return bounds_pts


def add_customer_marker(
    fmap: folium.Map,
    customers: Union[Any, Sequence[Any]],
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    layer_name: str = "Pelanggan",
    show: bool = True,
) -> List[List[float]]:
    """Tambahkan satu atau beberapa marker pelanggan (posisi asli)."""
    customer_list = list(customers) if isinstance(customers, (list, tuple)) else [customers]
    transformer = _build_to_wgs84_transformer(source_crs)
    group = folium.FeatureGroup(name=layer_name, show=show)
    bounds_pts: List[List[float]] = []

    for cust in customer_list:
        if cust is None:
            continue
        orig = _extract_attr(cust, "original_coords")
        if not orig or len(orig) < 2:
            continue

        cust_id = html.escape(str(_extract_attr(cust, "customer_id", "Pelanggan")))
        snap_dist = _extract_attr(cust, "snap_distance_m")
        status = html.escape(str(_extract_attr(cust, "status", "valid")))

        latlon = _xy_to_latlon(orig[0], orig[1], transformer)
        bounds_pts.append(latlon)

        popup_html = (
            f"<b>Pelanggan {cust_id}</b><br>"
            f"Status: {status}<br>"
            f"Koordinat asli: {latlon[0]:.5f}, {latlon[1]:.5f}<br>"
            f"Jarak snap: {_format_distance(snap_dist)}"
        )
        folium.Marker(
            location=latlon,
            tooltip=f"Pelanggan: {cust_id}",
            popup=folium.Popup(popup_html, max_width=260),
            icon=folium.Icon(color="green", icon="user", prefix="fa"),
        ).add_to(group)

    group.add_to(fmap)
    return bounds_pts


def add_snap_connectors(
    fmap: folium.Map,
    entities: Sequence[Tuple[str, Optional[Tuple[float, float]], Optional[Tuple[float, float]], Optional[float]]],
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    layer_name: str = "Titik & Garis Snapping",
    show: bool = True,
) -> List[List[float]]:
    """Tampilkan titik hasil edge snapping dan garis akses putus-putus."""
    transformer = _build_to_wgs84_transformer(source_crs)
    group = folium.FeatureGroup(name=layer_name, show=show)
    bounds_pts: List[List[float]] = []

    for label, orig_xy, snap_xy, snap_dist_m in entities:
        if not orig_xy or not snap_xy:
            continue

        orig_latlon = _xy_to_latlon(orig_xy[0], orig_xy[1], transformer)
        snap_latlon = _xy_to_latlon(snap_xy[0], snap_xy[1], transformer)
        bounds_pts.extend([orig_latlon, snap_latlon])

        safe_label = html.escape(label)
        dist_text = _format_distance(snap_dist_m)

        folium.PolyLine(
            locations=[orig_latlon, snap_latlon],
            color=SNAP_CONNECTOR_COLOR,
            weight=2.5,
            opacity=0.9,
            dash_array="4, 6",
            tooltip=f"Garis Snap ({safe_label}): {dist_text} — di luar jarak jaringan jalan",
        ).add_to(group)

        folium.CircleMarker(
            location=snap_latlon,
            radius=5,
            color=SNAP_NODE_BORDER,
            weight=1.5,
            fill=True,
            fill_color=SNAP_NODE_FILL,
            fill_opacity=0.95,
            tooltip=f"Titik Snapped ({safe_label})",
            popup=folium.Popup(
                f"<b>Titik Snapped: {safe_label}</b><br>"
                f"Koordinat jalan: {snap_latlon[0]:.5f}, {snap_latlon[1]:.5f}<br>"
                f"Offset snap: {dist_text}<br>"
                f"<i>Tidak termasuk panjang rute jalan.</i>",
                max_width=260,
            ),
        ).add_to(group)

    group.add_to(fmap)
    return bounds_pts


def add_route_layers(
    fmap: folium.Map,
    primary_route: Optional[Dict[str, Any]],
    alternative_routes: Sequence[Dict[str, Any]] = (),
    graph: Optional[nx.Graph] = None,
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    graph_crs: Optional[Union[str, int, CRS]] = None,
    show_alternatives: bool = True,
    focused_route_id: Optional[str] = None,
) -> Tuple[List[List[float]], List[Dict[str, Any]]]:
    """Gambar rute alternatif dan rute utama dengan dukungan sorotan fokus."""
    bounds_pts: List[List[float]] = []
    legend_entries: List[Dict[str, Any]] = []
    has_focus = focused_route_id not in (None, "", "ALL")

    # 1. Rute Alternatif
    if alternative_routes:
        alt_group = folium.FeatureGroup(name="Rute Alternatif", show=show_alternatives)
        for idx, route in enumerate(alternative_routes, start=1):
            coords = _extract_route_latlon_coords(
                route, graph=graph, source_crs=source_crs, graph_crs=graph_crs
            )
            if len(coords) < 2:
                continue
            bounds_pts.extend(coords)

            color = ALTERNATIVE_ROUTE_COLORS[(idx - 1) % len(ALTERNATIVE_ROUTE_COLORS)]
            route_id = str(route.get("route_id") or f"route_alt_{idx}")
            route_name = str(route.get("route_name") or f"Alternatif #{idx}")
            dist_m = route.get("total_distance_m")
            detour_m = route.get("detour_distance_m")
            detour_pct = route.get("detour_percentage")

            dist_label = _format_distance(dist_m)
            detour_info = ""
            if detour_m is not None and detour_pct is not None:
                detour_info = f"<br>Detour: +{detour_m:.0f} m (+{detour_pct:.1f}%)"

            is_focused = has_focus and focused_route_id == route_id
            weight = 7.0 if is_focused else (3.0 if has_focus else 4.5)
            opacity = 0.98 if is_focused else (0.35 if has_focus else 0.85)
            dash_array = None if is_focused else "8, 6"

            popup_html = (
                f"<b>{html.escape(route_name)}</b><br>"
                f"Jarak jaringan jalan: <b>{dist_label}</b>"
                f"{detour_info}"
            )
            folium.PolyLine(
                locations=coords,
                color=color,
                weight=weight,
                opacity=opacity,
                dash_array=dash_array,
                tooltip=f"{route_name} — {dist_label}",
                popup=folium.Popup(popup_html, max_width=280),
            ).add_to(alt_group)

            if show_alternatives:
                legend_entries.append(
                    {
                        "label": f"{route_name} ({dist_label})",
                        "color": color,
                        "dashed": not is_focused,
                    }
                )
        alt_group.add_to(fmap)

    # 2. Rute Utama
    if primary_route:
        primary_coords = _extract_route_latlon_coords(
            primary_route, graph=graph, source_crs=source_crs, graph_crs=graph_crs
        )
        if len(primary_coords) >= 2:
            bounds_pts.extend(primary_coords)
            primary_group = folium.FeatureGroup(name="Rute Utama", show=True)
            route_id = str(primary_route.get("route_id") or "route_primary")
            route_name = str(primary_route.get("route_name") or "Rute Utama")
            dist_label = _format_distance(primary_route.get("total_distance_m"))

            is_focused = (not has_focus) or (focused_route_id == route_id)
            weight = 7.0 if (has_focus and is_focused) else (6.5 if not has_focus else 3.5)
            opacity = 0.98 if is_focused else 0.35

            popup_html = (
                f"<b>{html.escape(route_name)}</b><br>"
                f"Jarak jaringan jalan: <b>{dist_label}</b>"
            )
            folium.PolyLine(
                locations=primary_coords,
                color=PRIMARY_ROUTE_COLOR,
                weight=weight,
                opacity=opacity,
                tooltip=f"{route_name} — {dist_label}",
                popup=folium.Popup(popup_html, max_width=280),
            ).add_to(primary_group)
            primary_group.add_to(fmap)

            legend_entries.insert(
                0,
                {
                    "label": f"Rute Utama ({dist_label})",
                    "color": PRIMARY_ROUTE_COLOR,
                    "dashed": False,
                },
            )

    return bounds_pts, legend_entries


def add_route_legend(
    fmap: folium.Map,
    route_legend_entries: Sequence[Dict[str, Any]],
    show_snapping: bool = True,
) -> None:
    """Tambahkan legenda ringkas di sudut kiri bawah peta."""
    items_html = []
    for entry in route_legend_entries:
        border_style = "dashed" if entry.get("dashed") else "solid"
        color = entry["color"]
        label = html.escape(entry["label"])
        items_html.append(
            f"<div style='display:flex;align-items:center;margin-bottom:4px;'>"
            f"<span style='width:22px;border-top:3px {border_style} {color};"
            f"display:inline-block;margin-right:8px;'></span>"
            f"<span>{label}</span></div>"
        )

    if show_snapping:
        items_html.append(
            f"<div style='display:flex;align-items:center;margin-bottom:4px;'>"
            f"<span style='width:22px;border-top:2px dotted {SNAP_CONNECTOR_COLOR};"
            f"display:inline-block;margin-right:8px;'></span>"
            f"<span>Garis Snap (di luar jarak jalan)</span></div>"
        )

    items_html.append(
        f"<div style='display:flex;align-items:center;margin-bottom:4px;'>"
        f"<span style='width:22px;border-top:2px dashed {AREA_BORDER_COLOR};"
        f"display:inline-block;margin-right:8px;'></span>"
        f"<span>Batas Wilayah Operasional</span></div>"
    )
    items_html.append(
        "<div style='margin-top:6px;border-top:1px solid #E2E8F0;padding-top:4px;font-size:11px;color:#334155;'>"
        "<b>Marker:</b> Merah = Restoran  |  Hijau = Pelanggan  |  Kuning = Titik Snap"
        "</div>"
    )

    legend_template = f"""
    {{% macro html(this, kwargs) %}}
    <div style="
        position: fixed;
        bottom: 24px;
        left: 16px;
        z-index: 9999;
        background: rgba(255, 255, 255, 0.93);
        border: 1px solid #CBD5E1;
        border-radius: 8px;
        padding: 10px 12px;
        font-family: sans-serif;
        font-size: 12px;
        color: #0F172A;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.15);
        max-width: 280px;
    ">
        <div style="font-weight:700;margin-bottom:6px;font-size:13px;">Legenda Peta</div>
        {''.join(items_html)}
    </div>
    {{% endmacro %}}
    """
    macro = MacroElement()
    macro._template = Template(legend_template)
    fmap.get_root().add_child(macro)


# ---------------------------------------------------------------------------
# Utilitas Validasi Klik Peta (Streamlit-Folium)
# ---------------------------------------------------------------------------

def extract_validated_map_click(
    map_output: Optional[Dict[str, Any]],
    polygon: Optional[PolygonLike] = None,
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    last_processed_click: Optional[Tuple[float, float]] = None,
) -> Dict[str, Any]:
    """Proses hasil klik `st_folium` dengan pencegahan loop & validasi polygon."""
    if not map_output or not map_output.get("last_clicked"):
        return {"has_new_click": False, "is_valid": False, "coords_xy": None, "reason": None}

    lat = round(float(map_output["last_clicked"]["lat"]), 6)
    lon = round(float(map_output["last_clicked"]["lng"]), 6)
    current_click = (lon, lat)

    if last_processed_click is not None and current_click == last_processed_click:
        return {"has_new_click": False, "is_valid": False, "coords_xy": current_click, "reason": None}

    if polygon is not None:
        transformer = _build_to_wgs84_transformer(source_crs)
        poly_wgs84 = _geometry_to_wgs84(_normalize_polygon(polygon), transformer)
        if not poly_wgs84.covers(Point(lon, lat)):
            return {
                "has_new_click": True,
                "is_valid": False,
                "coords_xy": current_click,
                "reason": "Titik klik berada di luar polygon wilayah operasional.",
            }

    return {
        "has_new_click": True,
        "is_valid": True,
        "coords_xy": current_click,
        "reason": None,
    }


# ---------------------------------------------------------------------------
# Orkestrator & Renderer Streamlit-Folium
# ---------------------------------------------------------------------------

def build_delivery_map(
    polygon: Optional[PolygonLike] = None,
    graph: Optional[nx.Graph] = None,
    restaurants: Sequence[Any] = (),
    selected_restaurant: Optional[Any] = None,
    customer: Optional[Any] = None,
    order: Optional[Any] = None,
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    graph_crs: Optional[Union[str, int, CRS]] = None,
    layer_config: Optional[MapLayerConfig] = None,
    default_center_latlon: Tuple[float, float] = (-7.7956, 110.3695),
    focused_route_id: Optional[str] = None,
) -> folium.Map:
    """Bangun objek `folium.Map` lengkap dengan layer, fokus bounds, dan legenda."""
    cfg = layer_config or MapLayerConfig()
    fmap = create_base_map(center_latlon=default_center_latlon)
    resolved_graph_crs = _resolve_graph_crs(graph, graph_crs)

    area_fit_points: List[List[float]] = []
    focus_fit_points: List[List[float]] = []

    if polygon is not None:
        area_bounds = add_area_layer(
            fmap,
            polygon=polygon,
            source_crs=source_crs,
            show=cfg.show_area,
        )
        area_fit_points.extend(area_bounds)

    if graph is not None and cfg.show_road_network:
        add_road_network_layer(
            fmap,
            graph=graph,
            graph_crs=resolved_graph_crs,
            show=True,
            max_edges=cfg.max_road_edges,
        )

    active_rest = selected_restaurant or (_extract_attr(order, "restaurant") if order else None)
    active_cust = customer or (_extract_attr(order, "customer") if order else None)
    primary_route = _extract_attr(order, "primary_route") if order else None
    alternative_routes = _extract_attr(order, "alternative_routes", []) if order else []

    route_bounds, legend_entries = add_route_layers(
        fmap,
        primary_route=primary_route,
        alternative_routes=alternative_routes,
        graph=graph,
        source_crs=source_crs,
        graph_crs=resolved_graph_crs,
        show_alternatives=cfg.show_alternatives,
        focused_route_id=focused_route_id,
    )
    focus_fit_points.extend(route_bounds)

    if cfg.show_snapping:
        snap_entities: List[
            Tuple[str, Optional[Tuple[float, float]], Optional[Tuple[float, float]], Optional[float]]
        ] = []
        if active_rest is not None:
            rx = _extract_attr(active_rest, "x")
            if rx is None:
                rx = _extract_attr(active_rest, "lon")
            ry = _extract_attr(active_rest, "y")
            if ry is None:
                ry = _extract_attr(active_rest, "lat")
            r_snap = _extract_attr(active_rest, "snapped_coords")
            r_dist = _extract_attr(active_rest, "snap_distance_m")
            if rx is not None and ry is not None and r_snap is not None:
                snap_entities.append(
                    (f"Restoran {_extract_attr(active_rest, 'name', '')}", (rx, ry), r_snap, r_dist)
                )
        if active_cust is not None:
            c_orig = _extract_attr(active_cust, "original_coords")
            c_snap = _extract_attr(active_cust, "snapped_coords")
            c_dist = _extract_attr(active_cust, "snap_distance_m")
            if c_orig is not None and c_snap is not None:
                snap_entities.append(
                    (f"Pelanggan {_extract_attr(active_cust, 'customer_id', '')}", c_orig, c_snap, c_dist)
                )
        if snap_entities:
            snap_bounds = add_snap_connectors(
                fmap,
                entities=snap_entities,
                source_crs=source_crs,
                show=True,
            )
            if route_bounds:
                focus_fit_points.extend(snap_bounds)
            else:
                area_fit_points.extend(snap_bounds)

    all_restaurants = list(restaurants)
    if active_rest is not None:
        active_rest_id = str(_extract_attr(active_rest, "restaurant_id", ""))
        if not any(str(_extract_attr(r, "restaurant_id", "")) == active_rest_id for r in all_restaurants):
            all_restaurants.append(active_rest)
    else:
        active_rest_id = None

    if all_restaurants:
        rest_bounds = add_restaurant_markers(
            fmap,
            restaurants=all_restaurants,
            selected_restaurant_id=active_rest_id,
            source_crs=source_crs,
        )
        area_fit_points.extend(rest_bounds)

    if active_cust is not None:
        cust_bounds = add_customer_marker(
            fmap,
            customers=active_cust,
            source_crs=source_crs,
        )
        area_fit_points.extend(cust_bounds)
        if route_bounds:
            focus_fit_points.extend(cust_bounds)

    folium.LayerControl(collapsed=True).add_to(fmap)
    if cfg.show_legend:
        add_route_legend(fmap, legend_entries, show_snapping=cfg.show_snapping)

    # Jika rute sudah ada, fokuskan zoom ke rute aktif; jika belum, ke seluruh wilayah
    fit_points = focus_fit_points if focus_fit_points else area_fit_points
    if fit_points:
        lats = [p[0] for p in fit_points]
        lons = [p[1] for p in fit_points]
        sw = [min(lats), min(lons)]
        ne = [max(lats), max(lons)]
        if sw != ne:
            fmap.fit_bounds([sw, ne], padding=(35, 35))
        else:
            fmap.location = sw

    return fmap


def render_delivery_map(
    polygon: Optional[PolygonLike] = None,
    graph: Optional[nx.Graph] = None,
    restaurants: Sequence[Any] = (),
    selected_restaurant: Optional[Any] = None,
    customer: Optional[Any] = None,
    order: Optional[Any] = None,
    source_crs: Optional[Union[str, int, CRS]] = CRS_WGS84,
    graph_crs: Optional[Union[str, int, CRS]] = None,
    layer_config: Optional[MapLayerConfig] = None,
    enable_click_input: bool = False,
    map_key: str = "delivery_main_map",
    height: int = 620,
    focused_route_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    fmap = build_delivery_map(
        polygon=polygon,
        graph=graph,
        restaurants=restaurants,
        selected_restaurant=selected_restaurant,
        customer=customer,
        order=order,
        source_crs=source_crs,
        graph_crs=graph_crs,
        layer_config=layer_config,
        focused_route_id=focused_route_id,
    )

    returned_objects = ["last_clicked"] if enable_click_input else []
    return st_folium(
        fmap,
        key=map_key,
        height=height,
        use_container_width=True,
        returned_objects=returned_objects,
    )