# Sistem Navigasi Cerdas Rute Alternatif Layanan Pesan-Antar Makanan Menggunakan OpenStreetMap dan Algoritma Graf

Aplikasi web interaktif berbasis **Streamlit** untuk mensimulasikan penentuan **rute utama** dan **rute alternatif** layanan pesan-antar makanan pada jaringan jalan nyata **OpenStreetMap (OSM)** menggunakan pemodelan graf berarah berbobot, *edge snapping* dengan *virtual split node*, algoritma **Dijkstra**, dan **Yen's K-Shortest Loopless Paths**.

---

## 1. Deskripsi Proyek

Aplikasi ini memodelkan proses pengantaran makanan dari lokasi restoran nyata (diambil dari OpenStreetMap atau input manual/CSV) menuju titik pelanggan di dalam wilayah operasional yang dipilih pengguna. Seluruh perhitungan rute dilakukan pada topologi jaringan jalan berarah dan berbobot panjang ruas (`length` dalam meter) pada sistem koordinat metrik lokal (UTM), sehingga hasilnya mencerminkan konektivitas jalan nyata dan bukan jarak garis lurus (*Euclidean*).

---

## 2. Latar Belakang Masalah

Perhitungan jarak garis lurus tidak selalu sesuai dengan kondisi lapangan. Jaringan jalan memiliki topologi dan aturan arah yang kompleks, antara lain jalan satu arah (*one-way*), persimpangan, jalan buntu, serta ruas jalan yang saling terhubung secara tidak langsung. Selain itu, kurir pesan-antar membutuhkan opsi rute alternatif yang valid secara topologi apabila rute utama dianggap kurang sesuai.

---

## 3. Tujuan Sistem

1. Mengambil batas wilayah, jaringan jalan kendaraan (`drive`), dan titik restoran nyata dari OpenStreetMap secara bertanggung jawab dengan caching lokal.
2. Memodelkan jaringan jalan sebagai graf berarah berbobot (`MultiDiGraph`) yang mempertahankan arah jalan satu arah dan panjang ruas aktual (meter).
3. Menghubungkan koordinat restoran dan pelanggan ke ruas jalan terdekat melalui *edge snapping* dan penyisipan *virtual split node* tanpa memutasi graf utama.
4. Menghitung rute utama terpendek dengan algoritma **Dijkstra** dan kandidat rute alternatif dengan **Yen's K-Shortest Loopless Paths** yang disaring berdasarkan batas *detour* dan *edge overlap*.
5. Menyajikan peta interaktif, perbandingan metrik kuantitatif, grafik ringkas, dan interpretasi hasil yang objektif serta transparan terhadap batasan model.

---

## 4. Fitur Utama

- **Dashboard Ringkasan:** Menampilkan identitas aplikasi, status wilayah aktif, jumlah node/edge, konektivitas graf (WCC, SCC, jumlah edge satu arah), jumlah restoran, waktu pengambilan data, serta ringkasan simulasi terakhir.
- **Pemilihan Wilayah Fleksibel:**
  - Pencarian lokasi bebas (kawasan, kampus, jalan, kecamatan, atau kota) via geocoding OSM dengan konversi otomatis ke poligon radius (`0,5 - 3,0 km`) bila hasil berupa titik atau poligon melebihi 50 km2.
  - Input koordinat **Bounding Box Manual** (`EPSG:4326`).
- **Manajemen Data Restoran Jujur Sumber:** Mengambil POI OSM (`amenity=restaurant`, `amenity=fast_food`, opsional `amenity=cafe`), dilengkapi opsi **input manual satu per satu** maupun **impor daftar CSV** yang seluruhnya diberi label `MANUAL`.
- **Generator Pelanggan Terkontrol & Klik Peta:** Pembangkitan titik pelanggan acak di dalam poligon (*point-in-polygon rejection sampling*) dengan *random seed* deterministik, batas jarak snapping, dan validasi jarak minimum pelanggan-restoran (`min_separation_m`), atau penentuan langsung lewat klik peta.
- **Perhitungan Rute Utama & Alternatif:** Dijkstra untuk rute utama, Yen's K-Shortest Loopless Paths untuk kandidat alternatif dengan parameter `K`, `max_alternatives`, `max_detour_ratio`, dan `max_edge_overlap_ratio` yang dapat diatur di UI.
- **Peta Interaktif Folium:** Menampilkan poligon wilayah, marker restoran & pelanggan, garis putus-putus akses snapping, rute utama & alternatif mengikuti geometri ruas jalan OSM, legenda warna, atribusi OSM, toggle layer, serta fitur sorot/fokus rute tanpa menghitung ulang.
- **Analisis Metrik & Visualisasi Ringkas:** Tabel perbandingan metrik lengkap, grafik batang perbandingan jarak (km) dan *trade-off* Detour (%) vs Edge Overlap (%), serta kesimpulan interpretasi yang netral.
- **Halaman Metodologi:** Penjelasan graf berarah, edge snapping, Dijkstra, Yen's K-Shortest Paths, formulasi metrik, dan batasan sistem MVP.

---

## 5. Teknologi yang Digunakan

Daftar dependensi inti sesuai [requirements.txt](requirements.txt):

- **Bahasa Pemrograman:** Python 3.11+ (teruji pada Python 3.13)
- **Web Framework:** `streamlit`
- **Data & Graf Jaringan Jalan:** `osmnx` (v2.x), `networkx`
- **Geospasial & Proyeksi CRS:** `geopandas`, `shapely`, `pyproj`, `scipy`
- **Visualisasi Peta Interaktif:** `folium`, `streamlit-folium`
- **Pengolahan Data Tabular:** `pandas`, `numpy`
- **Pengujian Otomatis:** `pytest`

---

## 6. Arsitektur dan Struktur Folder

Aplikasi menggunakan pola *single-entry router* pada `app.py` dengan navigasi sidebar (sebagai adaptasi teknis dari folder multipage agar `st.session_state` dan tata letak header tetap konsisten lintas halaman):

```text
ProjekGPS/
├── app.py                     # Entry point Streamlit, layout header, dan navigasi 4 halaman
├── requirements.txt           # Daftar dependensi Python
├── README.md                  # Dokumentasi proyek
├── .gitignore                 # Aturan ignore (.venv, __pycache__, data/osm_cache, dll.)
├── .streamlit/
│   └── config.toml            # Konfigurasi tema dan server Streamlit
├── data/
│   ├── .gitkeep
│   └── osm_cache/             # Cache respons OSMnx lokal (diabaikan oleh Git)
├── src/
│   ├── __init__.py
│   ├── config.py              # Konstanta, parameter default, rentang UI, palet warna
│   ├── osm_service.py         # Geocoding fleksibel/radius, bbox manual, unduh graf & POI, parser CSV
│   ├── graph_builder.py       # Validasi graf berarah, proyeksi metrik, statistik WCC/SCC, reachability
│   ├── snapping.py            # Modul mandiri edge snapping & virtual node (teruji unit test terpisah)
│   ├── route_engine.py        # Konversi MultiDiGraph->DiGraph, Dijkstra, Yen K-shortest, validasi rute
│   ├── simulation.py          # Domain order, generator pelanggan, edge snapping STRtree & virtual split node
│   ├── metrics.py             # Rumus detour, overlap berbobot panjang, pemisahan snap, tabel & kesimpulan
│   ├── map_visualization.py   # Pembuatan peta Folium, layer rute/snap/legenda, konversi EPSG:4326
│   ├── ui_state.py            # Manajemen st.session_state dan @st.cache_resource
│   └── ui_pages.py            # Tampilan 4 halaman: Dashboard, Data & Wilayah, Simulasi, Metodologi
└── tests/
    ├── test_osm_service.py
    ├── test_graph_builder.py
    ├── test_snapping.py
    ├── test_route_engine.py
    ├── test_simulation.py
    ├── test_metrics.py
    └── test_gap_fixes.py
```

*Catatan arsitektur:* `src/snapping.py` menyediakan implementasi *edge snapping* mandiri yang lulus seluruh unit test (`tests/test_snapping.py`), sedangkan alur runtime di `src/simulation.py` menjalankan implementasi `STRtree` + *virtual split node* internal yang juga terverifikasi oleh `tests/test_simulation.py` dan *smoke test* *end-to-end*.

---

## 7. Metodologi Pengambilan Data OpenStreetMap

1. **Penentuan Batas Wilayah:** Pengguna dapat mencari nama lokasi bebas (kawasan, kampus, jalan, kecamatan, kota) atau memasukkan koordinat bounding box manual (`EPSG:4326`). Jika hasil geocoding berupa titik atau poligon melebihi batas aman 50 km2, sistem membentuk poligon radius dari titik pusat lokasi.
2. **Pengunduhan Jaringan Jalan:** Menggunakan `osmnx.graph_from_polygon` dengan `network_type="drive"` sebagai default, lalu diproyeksikan ke CRS metrik UTM lokal.
3. **Pengunduhan POI Restoran:** Menggunakan `osmnx.features_from_polygon` untuk tag `amenity=restaurant` dan `amenity=fast_food` (opsional `amenity=cafe`). Bangunan poligon dikonversi ke centroid pada CRS metrik, disaring agar berada di dalam batas wilayah, dan dideduplikasi.
4. **Fallback Manual & CSV:** Bila POI OSM tidak mencukupi, pengguna dapat menambah restoran manual atau mengunggah file CSV (`name`, `latitude`, `longitude`, opsional `amenity`). Seluruh data tambahan diberi label `source="manual"` tanpa mengarang data fiktif.
5. **Kepatuhan Layanan OSM:** Menggunakan cache lokal (`data/osm_cache/`), `@st.cache_resource`, dan identifikasi `User-Agent` aplikasi.

---

## 8. Pemodelan Graf Berarah Berbobot

- Jaringan jalan dipertahankan sebagai `networkx.MultiDiGraph` berarah $G = (V, E)$.
- Node $v \in V$ merepresentasikan persimpangan jalan; edge $(u, v, k) \in E$ merepresentasikan ruas jalan berarah sesuai informasi `oneway` dari OpenStreetMap.
- Bobot utama setiap edge adalah panjang ruas jalan aktual $w(u, v, k) = \text{length}$ (meter) pada proyeksi metrik.
- Statistik konektivitas graf (*Weakly Connected Components*, *Strongly Connected Components*, dan jumlah edge satu arah) dihitung melalui `src/graph_builder.py` untuk membantu interpretasi keterjangkauan rute.

---

## 9. Edge Snapping dan Virtual Node

Koordinat restoran dan pelanggan umumnya berada di bangunan (tidak tepat di atas node persimpangan). Sistem melakukan:

1. Transformasi koordinat dari `EPSG:4326` ke CRS metrik milik graf.
2. Pencarian segmen jalan (`LineString`) terdekat menggunakan indeks spasial `STRtree` dan proyeksi ortogonal Shapely.
3. Validasi jarak snapping terhadap ambang `max_snap_distance_m` (titik di luar ambang ditolak).
4. Pembuatan salinan graf kerja (`graph.copy()`, sehingga graf cache global tidak pernah termutasi) lalu penyisipan *virtual split node* pada posisi proyeksi dengan panjang segmen proporsional, termasuk membelah *reverse edge* untuk jalan dua arah tanpa membuat arah balik pada jalan satu arah.

---

## 10. Algoritma Dijkstra dan Yen's K-Shortest Loopless Paths

1. **Konversi `MultiDiGraph` ke `DiGraph`:** Karena `networkx.shortest_simple_paths` tidak mendukung `MultiDiGraph` secara langsung, `build_routing_digraph` membangun `DiGraph` berarah dengan memilih edge paralel berbobot `length` terkecil untuk setiap pasangan $(u, v)$ dan menyimpan `original_key` guna memetakan kembali ke geometri edge asli.
2. **Rute Utama (Dijkstra):** Menghitung lintasan berarah dengan total bobot `length` minimum.
3. **Rute Alternatif (Yen's K-Shortest Loopless Paths):** Membangkitkan hingga `K` kandidat lintasan tanpa siklus (*loopless*), lalu menyaring kandidat terhadap rute utama menggunakan:
   - Batas `max_detour_ratio` (misal <= 1,35x jarak rute utama).
   - Batas `max_edge_overlap_ratio` berbobot panjang jalan.
4. **Penanganan *No Path*:** Jika graf terputus atau terhalang aturan satu arah, sistem melaporkan status rute tidak ditemukan dan tidak pernah membuat rute garis lurus palsu.

---

## 11. Metrik Evaluasi Rute

Perhitungan terpusat pada `src/metrics.py` dengan proteksi pembagian nol:

- **Jarak Jaringan Jalan:** Total penjumlahan bobot `length` edge yang dilalui (meter dan kilometer).
- **Jumlah Edge dan Node:** Banyaknya ruas jalan dan simpul pada lintasan.
- **Selisih Jarak (Detour):**
  $$\text{Detour (m)} = d(P_{\text{alt}}) - d(P^*)$$
- **Persentase Tambahan Jarak (Detour %):**
  $$\text{Detour (\%)} = \frac{d(P_{\text{alt}}) - d(P^*)}{d(P^*)} \times 100\%$$
- **Edge Overlap Ratio (Berbobot Panjang):** Denominator menggunakan total panjang (meter) rute alternatif yang dibandingkan:
  $$\text{Overlap}(P_{\text{alt}}, P^*) = \frac{\sum_{e \in P_{\text{alt}} \cap P^*} \text{length}(e)}{\sum_{e \in P_{\text{alt}}} \text{length}(e)} \times 100\%$$
- **Pemisahan Jarak Akses Snapping:** Jarak akses dari titik bangunan ke ruas jalan terdekat (`Snap Restoran` dan `Snap Pelanggan`) ditampilkan terpisah dan tidak dicampurkan ke dalam panjang jalan rute.

---

## 12. Instalasi dan Cara Menjalankan

### Prasyarat
- Python 3.11+ (direkomendasikan menggunakan virtual environment `.venv`).
- Koneksi internet untuk pengunduhan awal data OpenStreetMap (Nominatim & Overpass API).

### Langkah Instalasi (Windows PowerShell)

```powershell
# 1. Masuk ke folder proyek
cd "D:\SMT 5\GPS\ProjekGPS"

# 2. Buat dan aktifkan virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Jika PowerShell memblokir aktivasi untuk sesi saat ini:
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1

# 3. Upgrade pip dan pasang seluruh dependensi
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Menjalankan Aplikasi Streamlit

```powershell
streamlit run app.py
```

### Menjalankan Unit Test

```powershell
python -m pytest tests -v
```

*(Verifikasi terakhir: **65/65 unit test lulus** pada seluruh 7 file tes di folder `tests/`.)*

---

## 13. Cara Menggunakan Aplikasi

1. **Dashboard:** Cek status wilayah aktif dan ringkasan simulasi terakhir.
2. **Data dan Wilayah:**
   - Pilih mode **Pencarian Lokasi Bebas (OSM + Radius)** atau **Bounding Box Manual**.
   - Klik **Muat Wilayah & Jaringan Jalan**, lalu periksa statistik graf, konektivitas (WCC/SCC), dan daftar restoran.
   - Tambahkan restoran manual atau unggah CSV bila diperlukan.
3. **Simulasi Pengantaran:**
   - Pilih restoran asal.
   - Tentukan pelanggan melalui **Generate Pelanggan Acak** atau **Klik Peta (Manual)**.
   - Sesuaikan parameter routing (jumlah alternatif, kandidat `K`, detour ratio, edge overlap, batas snap, jarak minimum restoran-pelanggan) lalu klik **Hitung Rute**.
   - Inspeksi peta interaktif, ganti fokus rute tanpa menghitung ulang, serta tinjau tabel metrik, grafik batang, dan interpretasi hasil.
4. **Metodologi:** Pelajari formulasi matematis algoritma dan batasan sistem MVP.

---

## 14. Batasan Sistem

- **Bukan navigasi komersial real-time:** Sistem ini adalah simulasi pemodelan rute berbasis jaringan jalan OpenStreetMap, bukan aplikasi navigasi langsung di lapangan.
- **Tidak ada data lalu lintas dan ETA aktual:** Sistem tidak memodelkan kemacetan, penutupan jalan sementara, cuaca, kecepatan kendaraan, maupun estimasi waktu tempuh (ETA).
- **Fokus pada panjang jalan:** Optimasi dilakukan murni berdasarkan panjang segmen jalan (`length` dalam meter).
- **Keterbatasan data OpenStreetMap:** Kelengkapan atribut arah jalan dan POI restoran bergantung pada kontributor sukarela OSM dan dapat berubah sewaktu-waktu.
- **Aturan lalu lintas kompleks:** Pembatasan belok (*turn restriction*) kompleks, akses jalan privat/terbatas, dan kondisi fisik jalan lapangan belum seluruhnya terwakili pada model MVP.

---

## 15. Atribusi dan Sumber Data

- Data peta, batas wilayah, jaringan jalan, dan POI restoran bersumber dari **OpenStreetMap** (`© OpenStreetMap contributors`), tersedia di bawah lisensi Open Database License (ODbL).
- Pengambilan data menggunakan layanan **Nominatim** dan **Overpass API** melalui library **OSMnx** dengan kebijakan caching lokal dan identifikasi `User-Agent`.
