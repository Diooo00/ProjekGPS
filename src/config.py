"""Konfigurasi terpusat untuk seluruh modul aplikasi."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final


# === Identitas Aplikasi ===
APP_TITLE: Final[str] = (
    "SISTEM NAVIGASI CERDAS RUTE ALTERNATIF LAYANAN PESAN-ANTAR MAKANAN "
    "MENGGUNAKAN OPENSTREETMAP DAN ALGORITMA GRAF"
)
APP_SHORT_TITLE: Final[str] = "Navigasi Cerdas Pesan-Antar"
APP_VERSION: Final[str] = "0.2.0-integrated"
APP_DESCRIPTION: Final[str] = (
    "Simulasi sistem pengantaran makanan berbasis jaringan jalan nyata OpenStreetMap, "
    "graf berarah berbobot, edge snapping, algoritma Dijkstra, dan Yen's K-Shortest Loopless Paths."
)

# === Direktori Proyek & Cache ===
PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
DATA_DIR: Final[Path] = PROJECT_ROOT / "data"
CACHE_DIR: Final[Path] = DATA_DIR / "osm_cache"

# === Pengaturan OpenStreetMap & OSMnx ===
DEFAULT_NETWORK_TYPE: Final[str] = "drive"
OSM_USER_AGENT: Final[str] = (
    "SmartFoodDeliveryRoutingMVP/0.2 (Academic GIS Project; Streamlit+OSMnx)"
)
OSM_REQUEST_TIMEOUT_SEC: Final[int] = 120
OSM_RESTAURANT_AMENITIES: Final[tuple[str, ...]] = ("restaurant", "fast_food")
OSM_OPTIONAL_AMENITIES: Final[tuple[str, ...]] = ("cafe",)

# === Sistem Koordinat (CRS) ===
CRS_WGS84: Final[str] = "EPSG:4326"
CRS_FALLBACK_METRIC: Final[str] = "EPSG:3857"

# === Batas Wilayah Operasional ===
DEFAULT_MAX_AREA_KM2: Final[float] = 50.0
WARNING_AREA_KM2: Final[float] = 25.0
DEFAULT_SEARCH_RADIUS_KM: Final[float] = 1.5
SEARCH_RADIUS_RANGE_KM: Final[tuple[float, float]] = (0.5, 3.0)

# === Parameter Default Simulasi & Routing ===
DEFAULT_K_CANDIDATES: Final[int] = 25
DEFAULT_MAX_ALTERNATIVES: Final[int] = 2
DEFAULT_CUSTOMER_COUNT: Final[int] = 1
DEFAULT_MAX_SNAP_DISTANCE_M: Final[float] = 100.0
DEFAULT_MAX_DETOUR_RATIO: Final[float] = 1.35
DEFAULT_MAX_EDGE_OVERLAP_RATIO: Final[float] = 0.70
DEFAULT_RANDOM_SEED: Final[int] = 42
DEFAULT_MAX_SAMPLING_ATTEMPTS: Final[int] = 100
DEFAULT_MIN_SEPARATION_M: Final[float] = 50.0
SNAP_ENDPOINT_EPSILON_M: Final[float] = 0.5
REVERSE_EDGE_MATCH_TOLERANCE_M: Final[float] = 1.5

# === Rentang Parameter untuk Kontrol UI ===
K_CANDIDATES_RANGE: Final[tuple[int, int]] = (5, 50)
MAX_ALTERNATIVES_RANGE: Final[tuple[int, int]] = (1, 4)
CUSTOMER_COUNT_RANGE: Final[tuple[int, int]] = (1, 10)
SNAP_DISTANCE_RANGE_M: Final[tuple[float, float]] = (20.0, 300.0)
DETOUR_RATIO_RANGE: Final[tuple[float, float]] = (1.05, 2.00)
EDGE_OVERLAP_RANGE: Final[tuple[float, float]] = (0.10, 0.95)
MIN_SEPARATION_RANGE_M: Final[tuple[float, float]] = (0.0, 500.0)

# === Palet Warna Visualisasi Peta ===
ROUTE_COLORS: Final[dict[str, str]] = {
    "primary": "#1D4ED8",        # Biru tegas untuk rute utama
    "alternative_1": "#D97706",  # Oranye amber untuk alternatif 1
    "alternative_2": "#059669",  # Hijau zamrud untuk alternatif 2
    "alternative_3": "#7C3AED",  # Ungu untuk alternatif 3
    "alternative_4": "#DB2777",  # Magenta untuk alternatif 4
    "snap_connector": "#475569", # Abu-abu slate untuk garis akses snap
    "boundary": "#0F172A",       # Garis batas wilayah operasional
}

MAP_DEFAULT_ZOOM: Final[int] = 14
OSM_ATTRIBUTION: Final[str] = "© OpenStreetMap contributors"


@dataclass(frozen=True)
class SimulationConfig:
    """Konfigurasi parameter simulasi yang dapat diubah pengguna pada runtime."""

    network_type: str = DEFAULT_NETWORK_TYPE
    k_candidates: int = DEFAULT_K_CANDIDATES
    max_alternatives: int = DEFAULT_MAX_ALTERNATIVES
    customer_count: int = DEFAULT_CUSTOMER_COUNT
    max_snap_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M
    max_detour_ratio: float = DEFAULT_MAX_DETOUR_RATIO
    max_edge_overlap_ratio: float = DEFAULT_MAX_EDGE_OVERLAP_RATIO
    random_seed: int = DEFAULT_RANDOM_SEED
    max_sampling_attempts: int = DEFAULT_MAX_SAMPLING_ATTEMPTS
    min_separation_m: float = DEFAULT_MIN_SEPARATION_M
    include_cafes: bool = False


def ensure_directories() -> None:
    """Memastikan direktori data dan cache tersedia di filesystem."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)