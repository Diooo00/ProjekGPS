# Paket Prompt Pengembangan
# Sistem Navigasi Cerdas Rute Alternatif Layanan Pesan-Antar Makanan

Paket ini berisi master prompt dan prompt implementasi bertahap untuk membangun web app berbasis Streamlit. Prompt dapat digunakan pada Gemini, Claude, ChatGPT, atau AI coding assistant lain. Ganti placeholder yang ditandai `[ ... ]` bila diperlukan.

---

## 1. Cara menggunakan paket prompt

1. Gunakan folder proyek yang sudah ditentukan: `D:\Coolyeah\Semester 5\GPS\Projek`. Buka folder `Projek` tersebut langsung menggunakan VS Code atau AI coding assistant yang bisa membaca dan mengubah file proyek. Jangan membuat subfolder proyek kedua kecuali memang diminta.
2. Kirim **Prompt 0 — Master Prompt** terlebih dahulu. Master prompt menjadi konteks dan aturan tetap proyek.
3. Kirim **Prompt 1 sampai Prompt 12 secara berurutan**, satu per satu. Jangan mengirim semuanya sekaligus. Minta AI menyelesaikan dan memeriksa satu fase sebelum lanjut.
4. Jika AI bekerja langsung di workspace, minta AI mengubah file di workspace. Jika AI hanya berbasis chat, minta isi file secara lengkap beserta nama/path setiap file.
5. Setelah setiap fase, jalankan aplikasi atau tes yang diminta. Jangan lanjut dengan mengabaikan error yang belum diselesaikan.
6. Simpan master prompt di percakapan yang sama. Untuk percakapan baru, kirim ulang Master Prompt dan ringkasan struktur proyek terbaru.

**Prinsip penting:** bangun sistem secara bertahap. Jangan meminta AI menghasilkan seluruh aplikasi dalam satu jawaban karena risiko kode tidak konsisten, file tertinggal, dan bug integrasi akan lebih besar.

---

# BAGIAN A — MASTER PROMPT

## Prompt 0 — Master Prompt / Konteks Utama Proyek

Salin seluruh prompt berikut ke AI coding assistant.

```text
Bertindaklah sebagai Senior Python Developer, Geospatial Engineer, GIS Analyst, dan Software Architect yang berpengalaman membangun aplikasi Location-Based Service (LBS), pemrosesan data OpenStreetMap, algoritma graf, serta dashboard interaktif menggunakan Streamlit.

Saya ingin membangun sebuah web application dengan judul:

"SISTEM NAVIGASI CERDAS RUTE ALTERNATIF LAYANAN PESAN-ANTAR MAKANAN MENGGUNAKAN OPENSTREETMAP DAN ALGORITMA GRAF"

LOKASI WORKSPACE PROYEK
Gunakan folder berikut sebagai root workspace proyek pada komputer pengguna:
D:\Coolyeah\Semester 5\GPS\Projek

Jika kamu memiliki akses langsung ke workspace/IDE, kerjakan seluruh file di dalam folder tersebut. Jangan membuat folder proyek bersarang dengan nama lain dan jangan menaruh file proyek di luar folder tersebut. Jika folder sudah berisi file, periksa dan pertahankan file yang masih relevan sebelum membuat atau mengubah apa pun. Jika kamu tidak memiliki akses filesystem, berikan setiap file dengan path relatif terhadap root workspace tersebut.

TUJUAN PROYEK
Aplikasi merupakan simulasi sistem pengantaran makanan. Sistem menggunakan lokasi restoran nyata dari OpenStreetMap dan titik pelanggan yang dibangkitkan secara acak dalam wilayah operasional yang dipilih pengguna. Jaringan jalan diekstraksi dari OpenStreetMap, dimodelkan menjadi graf berbobot dan berarah, kemudian digunakan untuk menghitung rute utama serta beberapa rute alternatif.

LATAR BELAKANG MASALAH
Perhitungan jarak garis lurus tidak selalu sesuai dengan kondisi lapangan. Jaringan jalan memiliki topologi dan aturan arah yang berbeda, antara lain jalan satu arah, persimpangan, jalan buntu, serta ruas yang saling terhubung secara tidak langsung. Kurir juga membutuhkan opsi rute alternatif ketika rute utama tidak dipilih atau dianggap kurang sesuai.

Sistem harus menghitung jarak berdasarkan panjang ruas jaringan jalan nyata, bukan berdasarkan jarak Euclidean antara restoran dan pelanggan. Hasil rute harus mengikuti arah graf dan konektivitas jaringan jalan.

KONSEP SOLUSI
1. Pengguna memilih wilayah operasional menggunakan pencarian nama wilayah atau area/bounding box yang disediakan antarmuka.
2. Aplikasi mengambil batas wilayah dan data jaringan jalan dari OpenStreetMap.
3. Aplikasi mengambil lokasi restoran/fast food yang tersedia pada data OpenStreetMap. Sediakan juga opsi input koordinat restoran manual sebagai fallback, tetapi jangan mengarang restoran atau koordinat.
4. Sistem membuat graf jaringan jalan berarah dan berbobot. Gunakan OSMnx dengan network_type="drive" sebagai default untuk simulasi kendaraan/kurir bermotor.
5. Titik restoran dan pelanggan dihubungkan ke jaringan jalan melalui proses map matching/snapping ke ruas jalan terdekat. Utamakan snapping ke edge dan penanganan arah edge; jangan hanya mengandalkan jarak garis lurus atau nearest node tanpa menjelaskan keterbatasannya.
6. Titik pelanggan dibuat secara acak tetapi harus berada di dalam wilayah operasional. Titik yang terlalu jauh dari jaringan jalan atau tidak dapat dijangkau harus ditolak dan dibangkitkan ulang.
7. Gunakan algoritma Dijkstra untuk memperoleh rute utama dengan total panjang jalan terendah.
8. Gunakan algoritma Yen's K-Shortest Loopless Paths atau implementasi setara yang benar untuk menghasilkan kandidat rute alternatif. Jaga agar rute alternatif tidak hanya berupa salinan rute utama. Terapkan filter kemiripan/overlap dan batas detour yang dapat diatur.
9. Tampilkan seluruh rute yang valid pada peta interaktif, dengan warna berbeda, titik restoran, titik pelanggan, titik hasil snapping, dan informasi jarak.
10. Tampilkan perbandingan jarak, selisih jarak, persentase tambahan jarak, jumlah edge/node, serta tingkat kemiripan rute jika dapat dihitung dengan benar.

TEKNOLOGI UTAMA
- Python sebagai bahasa pemrograman.
- Streamlit sebagai framework web app.
- OpenStreetMap sebagai sumber data geografis.
- OSMnx untuk ekstraksi, pembentukan, proyeksi, dan analisis jaringan jalan.
- NetworkX untuk representasi graf dan pencarian rute.
- Folium + streamlit-folium untuk peta interaktif di Streamlit.
- GeoPandas, Shapely, dan PyProj untuk operasi geospasial/geometri/CRS.
- Pandas dan NumPy untuk pengolahan data.
- Pytest untuk pengujian.
- Tidak membutuhkan database pada MVP. Gunakan Streamlit Session State, cache, dan file lokal seperlunya.

KEPUTUSAN TEKNIS WAJIB
A. Representasi jaringan jalan
- Pertahankan graf OSMnx sebagai directed weighted MultiDiGraph selama penyimpanan dan pemrosesan jaringan jalan.
- Arah edge harus mengikuti informasi arah pada OpenStreetMap. Jangan mengubah semua edge menjadi dua arah.
- Gunakan atribut length (meter) sebagai bobot jarak utama. Jangan menggunakan jumlah node atau jarak Euclidean untuk biaya rute.
- Pertahankan atribut geometry, osmid, highway, dan atribut relevan lain jika tersedia.
- Periksa connected component dan tangani kasus no path secara eksplisit.

B. Rute alternatif
- NetworkX shortest_simple_paths menggunakan algoritma Yen, tetapi tidak mendukung MultiGraph/MultiDiGraph secara langsung. Oleh karena itu, siapkan representasi DiGraph untuk pencarian kandidat: untuk setiap pasangan node berarah (u,v), pilih edge paralel dengan bobot length terkecil dan simpan referensi edge/key asalnya.
- Jangan mengubahnya menjadi graf tidak berarah.
- Gunakan Dijkstra untuk rute utama atau kandidat pertama dari algoritma K-shortest.
- Ambil sejumlah kandidat K yang terbatas, lalu pilih alternatif yang cukup berbeda dari rute utama berdasarkan rasio edge overlap dan batas detour.
- Jika rute berbeda yang memenuhi syarat hanya satu atau dua, tampilkan jumlah aktual. Jangan membuat rute alternatif palsu.
- Pastikan seluruh bobot non-negatif.

C. Snapping / map matching
- Proyeksikan graf ke CRS metrik yang sesuai sebelum menghitung jarak terdekat antar geometri.
- Gunakan OSMnx nearest_edges pada graf terproyeksi untuk menemukan ruas jalan terdekat.
- Hitung titik proyeksi pada geometry edge menggunakan Shapely.
- Untuk perhitungan rute yang akurat, upayakan membuat virtual node pada posisi hasil snapping dan memecah edge menjadi segmen dengan panjang proporsional, sambil mempertahankan arah setiap edge. Bila edge dua arah memiliki pasangan reverse edge, penanganannya harus mempertahankan kedua arah yang memang tersedia pada graf.
- Hindari mutasi graf global yang tersimpan di cache. Buat salinan graf untuk setiap simulasi/augmentasi.
- Catat snap_distance_m dan koordinat snap. Tolak atau minta regenerasi titik jika jaraknya melebihi batas konfigurasi.
- Jika implementasi split-edge penuh memiliki keterbatasan teknis, jelaskan secara jujur, buat tes untuk pendekatan yang dipilih, dan jangan menyebut nearest-node approximation sebagai exact edge snapping.

D. Titik pelanggan
- Hasilkan titik random di dalam polygon wilayah, bukan hanya di bounding box apabila wilayah memiliki bentuk tidak beraturan.
- Gunakan point-in-polygon/rejection sampling.
- Validasi jarak ke jaringan jalan menggunakan batas configurable, misalnya MAX_SNAP_DISTANCE_M.
- Batasi jumlah percobaan agar tidak terjadi infinite loop.
- Gunakan random seed yang dapat diatur agar simulasi bisa direproduksi.

E. Data restoran
- Ambil POI yang benar-benar tersedia di OSM, misalnya amenity=restaurant dan amenity=fast_food. amenity=cafe dapat dijadikan opsi, bukan wajib.
- Simpan nama, koordinat, tag kategori, dan sumber data apabila tersedia.
- Jika OSM tidak menyediakan cukup restoran, tampilkan peringatan dan izinkan input manual/CSV. Jangan mengisi data fiktif seolah-olah berasal dari OSM.

F. Geospasial dan visualisasi
- Konsisten membedakan urutan koordinat: Shapely/GeoJSON lazimnya (longitude, latitude), sedangkan Folium marker menggunakan [latitude, longitude].
- Simpan CRS setiap GeoDataFrame dengan jelas.
- Konversi hasil geometri rute ke EPSG:4326 sebelum dirender di Folium.
- Gambar geometri edge jalan, bukan hanya menghubungkan node dengan garis lurus, apabila geometry tersedia.
- Tampilkan atribusi OpenStreetMap pada peta.

G. Arsitektur Streamlit
- Pisahkan UI, pengambilan data, pemrosesan graf, snapping, algoritma rute, simulasi, dan visualisasi peta ke modul berbeda.
- Gunakan st.cache_data untuk hasil data yang sesuai dan st.cache_resource untuk resource graf yang dapat dipakai ulang. Jangan menyimpan hasil simulasi antar-pengguna secara global tanpa alasan.
- Gunakan st.session_state untuk mempertahankan state order, pilihan restoran, wilayah, dan hasil simulasi antar-rerun.
- Jangan melakukan download jaringan jalan berulang pada setiap interaksi UI. Gunakan cache dan indikator loading.
- Tangani Streamlit rerun dengan benar. Hindari state widget yang di-reset tanpa sengaja.

FITUR MVP YANG HARUS ADA
1. Dashboard ringkasan aplikasi.
2. Pemilihan wilayah operasional.
3. Pengambilan data jaringan jalan OSM.
4. Pengambilan daftar restoran nyata dari OSM dan opsi input manual.
5. Pembuatan titik pelanggan acak.
6. Simulasi pemesanan: pilih restoran, buat pelanggan/order, dan hitung rute.
7. Rute utama dan minimal satu rute alternatif jika memang tersedia.
8. Peta interaktif dengan layer rute utama dan alternatif.
9. Perbandingan metrik efisiensi rute.
10. Tabel/list detail setiap opsi rute.
11. Status proses, loading, error message, dan validasi input.
12. Halaman atau bagian metodologi yang menjelaskan data, graf, snapping, Dijkstra, dan Yen K-shortest paths.

DESAIN ANTARMUKA
Gunakan tampilan dashboard modern, rapi, dan akademis. Hindari tampilan yang terlalu ramai.
- Sidebar: identitas aplikasi, navigasi, pengaturan wilayah, dan parameter simulasi.
- Area utama: judul, status data, peta, panel ringkasan, dan tabel perbandingan.
- Gunakan metrik KPI seperti jumlah node, jumlah edge, jumlah restoran, jarak rute utama, jarak alternatif, dan persentase detour.
- Peta adalah komponen utama. Beri legenda yang menjelaskan warna rute.
- Pastikan peta tetap terbaca pada layar laptop.
- Gunakan bahasa Indonesia untuk antarmuka.

BATASAN DAN KEJUJURAN SISTEM
- Sistem ini merupakan simulasi berbasis jaringan jalan OSM, bukan aplikasi navigasi komersial real-time.
- Jangan mengklaim data kemacetan, penutupan jalan, kondisi lalu lintas, atau ETA aktual jika tidak ada sumber datanya.
- Fokus MVP adalah optimasi jarak jaringan jalan.
- Data OSM dapat tidak lengkap atau berubah. Tampilkan sumber data dan waktu pengambilan data jika memungkinkan.
- Jelaskan bahwa pembatasan belok/turn-restriction kompleks, kondisi lapangan, akses privat, dan kondisi lalu lintas belum tentu seluruhnya terwakili oleh model MVP.
- Patuhi kebijakan layanan OSM. Gunakan cache, identifikasi aplikasi pada request bila relevan, jangan melakukan scraping/bulk tile download, dan tampilkan atribusi OSM.

STRUKTUR PROYEK YANG DIUTAMAKAN
Boleh disesuaikan jika ada alasan teknis, tetapi pisahkan tanggung jawab modul.

project_root/
├── app.py
├── requirements.txt
├── README.md
├── .gitignore
├── .streamlit/
│   └── config.toml
├── src/
│   ├── __init__.py
│   ├── config.py
│   ├── osm_service.py
│   ├── graph_builder.py
│   ├── snapping.py
│   ├── route_engine.py
│   ├── simulation.py
│   ├── metrics.py
│   ├── map_visualization.py
│   ├── validators.py
│   └── ui_components.py
├── pages/
│   ├── 1_Dashboard.py
│   ├── 2_Simulasi_Pengantaran.py
│   ├── 3_Data_dan_Wilayah.py
│   └── 4_Metodologi.py
├── data/
│   └── .gitkeep
└── tests/
    ├── test_graph_builder.py
    ├── test_snapping.py
    ├── test_route_engine.py
    └── test_simulation.py

ATURAN KERJA AI CODING ASSISTANT
1. Sebelum mengubah kode, periksa struktur folder dan file yang sudah ada. Jangan menghapus atau menimpa file yang masih relevan.
2. Jika repository masih kosong, buat struktur proyek yang disepakati.
3. Kerjakan satu fase dalam satu waktu sesuai prompt lanjutan. Jangan melompat ke UI sebelum logic inti siap.
4. Jangan memberi pseudocode untuk bagian yang diminta diimplementasikan. Berikan kode lengkap dan dapat dijalankan.
5. Jika mengubah file, tampilkan ringkasan file yang dibuat/diubah dan isi lengkap file tersebut jika tidak memiliki akses langsung ke workspace.
6. Jangan mengklaim kode sudah dijalankan atau tes sudah lulus jika kamu belum benar-benar menjalankannya.
7. Setelah setiap fase, berikan perintah terminal yang harus dijalankan, hasil yang diharapkan, dan checklist verifikasi.
8. Gunakan dependency yang saling kompatibel. Periksa dokumentasi API versi yang dipakai; jangan mengarang nama fungsi atau parameter.
9. Hindari membuat abstraksi berlebihan. Kode harus modular, mudah dipahami mahasiswa, tetapi tetap memiliki validasi dan error handling.
10. Jangan mengubah tujuan inti proyek atau mengganti Streamlit dengan framework lain.
11. Jika informasi wilayah belum ditentukan, buat input wilayah yang dapat diisi pengguna. Jangan mengunci aplikasi pada kota tertentu.
12. Jika ada keputusan yang belum ditentukan, gunakan default yang masuk akal dan buat parameter configurable daripada menghentikan pekerjaan dengan banyak pertanyaan.

KRITERIA KEBERHASILAN AKHIR
- Aplikasi dapat dijalankan dengan `streamlit run app.py`.
- Pengguna dapat memilih area operasional.
- Jaringan jalan OSM berhasil dimuat dan divisualisasikan.
- Restoran yang tampil berasal dari OSM atau input manual yang diberi label sumber secara jelas.
- Pelanggan acak berada di dalam wilayah operasional dan dapat di-snap ke jaringan.
- Rute utama dihitung pada graf berarah dengan bobot panjang jalan.
- Rute alternatif benar-benar berbeda dan mengikuti arah jalan.
- Jarak pada tabel sesuai dengan penjumlahan panjang edge yang dilalui, ditambah komponen akses snap jika dimasukkan.
- Tidak ada rute palsu yang digambar sebagai hasil algoritma.
- Aplikasi memiliki penanganan error untuk data kosong, konektivitas terputus, geocoding gagal, Overpass timeout, dan tidak ada jalur.
- README menjelaskan instalasi, cara menjalankan, metodologi, sumber data, batasan, dan struktur proyek.

Untuk sekarang, pahami semua konteks ini dan gunakan sebagai spesifikasi utama. Tunggu prompt fase berikutnya sebelum melakukan implementasi besar.
```

---

# BAGIAN B — PROMPT PENGEMBANGAN BERTAHAP

## Prompt 1 — Analisis Kebutuhan dan Blueprint Arsitektur

**Tujuan:** memastikan AI memahami alur sistem sebelum menulis kode.

```text
Berdasarkan Master Prompt proyek Sistem Navigasi Cerdas Rute Alternatif Layanan Pesan-Antar Makanan, buat blueprint teknis lengkap sebelum melakukan coding.

Tugas:
1. Uraikan alur data dari pemilihan wilayah sampai rute ditampilkan.
2. Buat diagram arsitektur menggunakan Mermaid flowchart.
3. Jelaskan fungsi dan tanggung jawab setiap modul dalam struktur proyek.
4. Tentukan format data untuk:
   - polygon/batas wilayah,
   - daftar restoran,
   - titik pelanggan,
   - graph jalan,
   - hasil snapping,
   - hasil rute utama dan alternatif,
   - metrik perbandingan rute.
5. Jelaskan bagaimana koordinat restoran/pelanggan diproses menjadi virtual node pada graf.
6. Jelaskan strategi mengubah MultiDiGraph menjadi DiGraph untuk pencarian K-shortest paths tanpa menghilangkan arah jalan atau salah memilih edge paralel.
7. Tentukan aturan filter rute alternatif, misalnya maksimum detour ratio dan maksimum edge overlap. Jadikan parameter configurable.
8. Buat daftar risiko teknis dan cara mitigasinya.
9. Buat acceptance criteria yang bisa diuji.

Jangan menulis kode implementasi dulu. Jangan bertanya hal-hal yang belum diperlukan. Bila wilayah belum ditentukan, gunakan konfigurasi wilayah yang dapat diisi pengguna.

Output harus ringkas tetapi cukup teknis agar bisa dijadikan patokan seluruh implementasi. Setelah blueprint selesai, tunggu instruksi fase berikutnya.
```

## Prompt 2 — Setup Project, Dependency, dan Kerangka Streamlit

**Tujuan:** membuat fondasi proyek yang dapat dijalankan.

```text
Lanjutkan proyek berdasarkan Master Prompt dan blueprint yang telah dibuat.

Sekarang kerjakan fase setup project.

Tugas:
1. Periksa workspace dan struktur file yang sudah ada.
2. Buat struktur folder modular yang telah disepakati. Jangan hapus file lama yang masih relevan.
3. Buat requirements.txt berisi dependency inti yang kompatibel: streamlit, osmnx, networkx, folium, streamlit-folium, geopandas, shapely, pyproj, pandas, numpy, dan pytest. Tambahkan dependency lain hanya jika benar-benar diperlukan.
4. Gunakan versi API yang kompatibel dan jangan memasang versi yang saling bertentangan. Berikan versi yang dipakai atau batas versi yang masuk akal.
5. Buat src/config.py untuk konfigurasi terpusat, antara lain:
   - nama aplikasi,
   - network_type default drive,
   - CRS kerja,
   - jumlah kandidat rute K,
   - jumlah pelanggan,
   - batas jarak snapping,
   - batas detour ratio,
   - batas edge overlap,
   - random seed,
   - cache directory.
6. Buat app.py sebagai entry point Streamlit.
7. Buat halaman awal dengan identitas proyek, deskripsi singkat, status kesiapan sistem, dan navigasi ke halaman lain.
8. Buat .gitignore dan .streamlit/config.toml jika diperlukan.
9. Pastikan import antar-modul konsisten dan gunakan __init__.py.
10. Jangan memasukkan logic geospasial besar ke app.py.

Buat semua file secara lengkap, bukan pseudocode. Jika bisa mengedit workspace langsung, lakukan. Jika tidak, tampilkan isi setiap file beserta path-nya.

Setelah selesai:
- berikan struktur folder terbaru,
- berikan perintah instalasi dan menjalankan aplikasi,
- jalankan pemeriksaan import/sintaks jika tool tersedia,
- jangan mengklaim berhasil dijalankan jika belum diuji.
```

## Prompt 3 — Pemilihan Wilayah dan Pengambilan Data OpenStreetMap

**Tujuan:** mengambil batas wilayah, jaringan jalan, dan POI restoran.

```text
Lanjutkan implementasi. Sekarang fokus pada modul src/osm_service.py dan halaman Data dan Wilayah.

Kebutuhan:
1. Pengguna dapat memasukkan nama wilayah/lokasi untuk geocoding atau memasukkan bounding box/koordinat batas wilayah secara manual.
2. Jika memakai geocoding OSM/Nominatim, buat request yang bertanggung jawab: identifikasi aplikasi/User-Agent yang sesuai, jangan melakukan request berulang tanpa cache, dan tangani rate limit/error.
3. Dapatkan polygon wilayah dalam EPSG:4326. Validasi geometri dan tampilkan batas wilayah di peta.
4. Download jaringan jalan menggunakan OSMnx berdasarkan polygon wilayah, dengan network_type="drive" sebagai default. Gunakan parameter graph_from_polygon yang sesuai.
5. Ambil POI restoran dari OSM dengan tag amenity=restaurant dan amenity=fast_food. Jadikan cafe sebagai kategori opsional. Simpan nama, kategori, latitude, longitude, dan tag penting jika tersedia.
6. Sediakan opsi input restoran secara manual dengan nama dan koordinat. Beri label source="manual" agar tidak tercampur dengan data OSM.
7. Pastikan data restoran berada dalam area yang dipilih dan bersihkan data duplikat.
8. Tambahkan caching yang tepat. Jangan mengunduh data OSM setiap kali widget berubah.
9. Simpan metadata wilayah: nama, bounding area, CRS, waktu pengambilan data, jumlah POI, dan status download.
10. Buat pesan error yang jelas untuk geocoding gagal, polygon tidak valid, area terlalu luas, Overpass timeout, jaringan kosong, dan POI kosong.
11. Tampilkan atribusi OpenStreetMap pada peta dan jangan membuat data restoran fiktif sebagai fallback.

Implementasikan fungsi modular, misalnya:
- geocode_area(...)
- validate_boundary(...)
- fetch_road_graph(...)
- fetch_restaurant_pois(...)
- normalize_restaurant_data(...)

Sesuaikan signature fungsi dengan arsitektur yang sudah dibuat.

Uji dengan data kecil atau fixture jika akses internet tidak tersedia. Jangan mengandalkan API live untuk semua unit test. Setelah selesai, tunjukkan file yang berubah dan langkah pengujiannya.
```

## Prompt 4 — Membangun dan Memvalidasi Graf Jaringan Jalan

**Tujuan:** membangun graph berbobot dan berarah dengan atribut yang benar.

```text
Sekarang kerjakan modul src/graph_builder.py.

Fokus pada konversi data jaringan OpenStreetMap menjadi graf yang siap digunakan algoritma rute.

Persyaratan:
1. Terima graph OSMnx bertipe MultiDiGraph.
2. Pertahankan arah edge. Jangan mengubah menjadi undirected graph.
3. Pastikan setiap edge yang digunakan memiliki atribut length dalam meter. Tangani edge yang length-nya hilang/tidak valid secara aman.
4. Pertahankan geometry dan atribut penting seperti osmid, highway, name, maxspeed jika tersedia.
5. Buat fungsi untuk memproyeksikan graph ke CRS metrik yang sesuai menggunakan OSMnx/PyProj.
6. Buat pemeriksaan statistik graph: jumlah node, edge, weakly connected components, strongly connected components, serta rentang koordinat.
7. Buat fungsi untuk menguji apakah node asal dapat mencapai node tujuan pada graf berarah.
8. Tangani graph kosong, node tanpa koordinat, edge tanpa panjang, serta komponen graf yang terpisah.
9. Jangan menghapus arah jalan satu arah dari OSM.
10. Jangan mengubah graph yang tersimpan di cache secara langsung.

Buat fungsi yang dibutuhkan, minimal:
- prepare_road_graph(...)
- project_road_graph(...)
- validate_road_graph(...)
- get_graph_summary(...)
- check_reachability(...)

Tambahkan unit test menggunakan graf sintetis NetworkX untuk memeriksa:
- edge satu arah,
- edge dua arah,
- graph kosong,
- komponen terpisah,
- panjang edge.

Berikan kode lengkap dan jelaskan output fungsi. Jangan mulai membuat algoritma alternatif dulu.
```

## Prompt 5 — Snapping Koordinat ke Ruas Jalan (Edge Snapping)

**Tujuan:** menghubungkan titik restoran dan pelanggan ke posisi yang benar pada jaringan jalan.

```text
Sekarang implementasikan modul src/snapping.py. Ini adalah salah satu bagian paling penting dalam proyek.

Tujuan:
Koordinat restoran dan pelanggan biasanya tidak tepat berada di atas node jaringan jalan. Sistem harus mencari ruas jalan terdekat, menghitung titik proyeksinya, lalu membuat titik tersebut dapat digunakan sebagai asal/tujuan routing.

Persyaratan:
1. Gunakan graph yang sudah diproyeksikan ke CRS metrik.
2. Gunakan OSMnx nearest_edges untuk menemukan edge terdekat. Berikan X dan Y dalam urutan serta CRS yang benar.
3. Gunakan Shapely untuk memperoleh titik proyeksi terdekat pada geometry edge. Jika geometry tidak tersedia, bentuk garis dari koordinat node u dan v.
4. Simpan informasi:
   - original_latitude,
   - original_longitude,
   - snapped_x,
   - snapped_y,
   - snapped_latitude,
   - snapped_longitude,
   - nearest_edge_id (u,v,key),
   - snap_distance_m,
   - status snapping.
5. Buat virtual node untuk titik hasil snapping. Edge yang dilalui harus dipecah menjadi segmen masuk/keluar dengan bobot length proporsional terhadap posisi proyeksi.
6. Penanganan edge harus mempertahankan arah. Untuk jalan dua arah, pastikan pasangan edge berlawanan arah juga dapat digunakan sesuai edge yang memang ada. Untuk jalan satu arah, jangan membuat koneksi arah balik yang tidak tersedia.
7. Perhatikan bila beberapa titik snapping jatuh pada ruas/way yang sama. Pastikan pemecahan edge tidak menghasilkan edge duplikat, jarak negatif, geometri terbalik, atau segmen yang hilang.
8. Gunakan salinan graph untuk proses augmentasi, bukan memodifikasi graph cache global.
9. Jika snap_distance_m lebih besar dari konfigurasi maksimum, tandai sebagai invalid dan minta titik dibuat ulang atau dipilih ulang.
10. Sediakan fallback terkontrol untuk geometry edge yang tidak tersedia. Jangan diam-diam mengganti edge snapping menjadi nearest-node snapping.
11. Sediakan cara mengembalikan geometri rute dan panjang akses dari koordinat asli ke titik snapped. Jika jarak akses dimasukkan ke total perjalanan, masukkan komponen yang sama secara konsisten untuk semua kandidat rute pada order tersebut.

Rancang fungsi modular, contohnya:
- snap_point_to_nearest_edge(...)
- split_directed_edge_at_point(...)
- attach_virtual_node(...)
- snap_multiple_points(...)
- validate_snap_result(...)

Tambahkan unit test untuk:
- titik tepat di atas edge,
- titik dekat edge,
- titik di luar batas jarak snapping,
- edge tanpa geometry,
- edge satu arah,
- jalan dua arah dengan reverse edge,
- dua titik yang jatuh pada edge yang sama,
- jarak segmen hasil split jika dijumlahkan harus mendekati panjang edge asli.

Penting: sebelum menulis kode, jelaskan strategi splitting edge yang akan dipakai dan potensi edge case. Setelah itu implementasikan. Jangan mengklaim exact edge snapping apabila yang dilakukan hanya menghubungkan titik ke node terdekat.
```

## Prompt 6 — Algoritma Rute Utama dan Rute Alternatif

**Tujuan:** membangun mesin pencarian rute berbasis graf.

```text
Sekarang implementasikan modul src/route_engine.py.

Fitur inti:
A. Rute utama
- Gunakan Dijkstra dengan bobot length (meter) untuk menemukan rute terpendek pada directed graph.
- Rute harus mengikuti arah edge.
- Hitung jarak total dari penjumlahan panjang edge, bukan garis lurus.

B. Rute alternatif
- Gunakan Yen's K-Shortest Loopless Paths atau implementasi yang benar dan teruji.
- Karena NetworkX shortest_simple_paths tidak mendukung MultiDiGraph secara langsung, bangun DiGraph turunan yang mempertahankan edge berarah. Untuk setiap pasangan (u,v), pilih edge paralel dengan length minimum dan simpan key/atribut edge asli yang dipilih.
- Jangan membuat graf tidak berarah.
- Ambil K kandidat terpendek secara terbatas.
- Filter kandidat agar tidak identik dengan rute utama.
- Hitung edge overlap terhadap rute utama. Pilih alternatif berdasarkan threshold configurable.
- Terapkan max_detour_ratio configurable. Alternatif yang terlalu jauh dapat ditolak.
- Jika tidak ada alternatif yang memenuhi syarat, kembalikan hanya rute yang benar-benar ditemukan.

C. Output terstruktur
Setiap rute setidaknya berisi:
- route_id,
- route_type (utama/alternatif),
- node_path,
- edge_path atau referensi edge asli,
- geometry/koordinat polyline,
- total_distance_m,
- total_distance_km,
- jumlah edge,
- jumlah node,
- detour_distance_m terhadap rute utama,
- detour_percentage,
- edge_overlap_ratio,
- status validasi.

D. Validasi
- Pastikan setiap edge berurutan benar-benar tersedia pada directed graph.
- Pastikan tidak ada node berulang pada kandidat loopless path.
- Pastikan jarak hasil agregasi sama dengan penjumlahan weight edge yang digunakan.
- Tangani NetworkXNoPath, node tidak ada, graph kosong, dan rute tidak cukup.
- Jangan mengembalikan rute hasil garis lurus sebagai fallback.

Buat fungsi utama, contohnya:
- build_routing_digraph(...)
- calculate_shortest_route(...)
- calculate_alternative_routes(...)
- calculate_route_distance(...)
- calculate_edge_overlap(...)
- validate_route(...)

Pastikan path pada DiGraph tetap dapat dipetakan kembali ke geometry edge MultiDiGraph untuk visualisasi. Jika terdapat beberapa edge paralel, gunakan key edge yang dipilih saat perhitungan bobot, bukan memilih edge secara acak saat menggambar.

Tambahkan unit test graf sintetis dengan skenario:
1. Rute utama lebih pendek daripada rute alternatif.
2. Ada dua jalur alternatif yang berbeda.
3. Ada edge satu arah dan rute balik tidak boleh ditemukan jika memang tidak tersedia.
4. Ada jalan buntu.
5. Tidak ada path.
6. Multi-edge antara dua node dengan length berbeda.
7. Alternatif yang terlalu mirip ditolak.
8. Jarak yang dikembalikan sesuai jumlah panjang edge.

Setelah selesai, berikan contoh input graf sintetis dan contoh output route result.
```

## Prompt 7 — Generator Pelanggan dan Simulasi Pesanan

**Tujuan:** membangkitkan pelanggan acak dan membuat satu simulasi order.

```text
Sekarang implementasikan modul src/simulation.py.

Konsep simulasi:
- Restoran diambil dari POI OpenStreetMap atau daftar input manual.
- Pelanggan dibangkitkan secara acak dalam polygon wilayah operasional.
- Setiap pelanggan harus dapat di-snap ke jaringan jalan dengan jarak snap yang masih dalam batas.
- Pengguna memilih satu restoran, membuat order/pelanggan, lalu sistem menghitung rute utama dan alternatif.

Persyaratan:
1. Buat generator titik acak yang benar-benar berada di dalam polygon, bukan hanya di dalam bounding box.
2. Gunakan random seed agar simulasi dapat direproduksi.
3. Terapkan batas percobaan maksimum. Jangan membuat infinite loop jika wilayah tidak memiliki cukup area yang dekat jaringan jalan.
4. Setelah titik dibuat, lakukan validasi batas wilayah dan snapping.
5. Tolak dan regenerasi titik yang gagal snapping atau terlalu jauh dari jalan.
6. Pastikan titik pelanggan tidak identik dengan titik restoran dan tidak terlalu berdekatan bila parameter minimum separation diaktifkan.
7. Simpan ID pelanggan/order, koordinat asli, koordinat snapped, jarak snapping, timestamp simulasi, dan status.
8. Buat fungsi untuk menghasilkan beberapa calon pelanggan sekaligus dan fungsi membuat satu order.
9. Buat integrasi dengan route_engine sehingga satu order menghasilkan rute utama dan daftar alternatif.
10. Tangani restoran tanpa koordinat, tidak ada pelanggan valid, dan tidak ada rute yang dapat dicapai.

Fungsi yang diharapkan, minimal:
- generate_random_customers(...)
- validate_customer_point(...)
- create_delivery_order(...)
- run_delivery_simulation(...)

Gunakan struktur data konsisten (dataclass atau dictionary bertipe jelas). Hindari menyimpan object geometri berat ke Session State jika tidak diperlukan.

Tambahkan tes untuk memastikan titik berada dalam polygon, random seed konsisten, batas percobaan dipatuhi, dan order gagal secara aman ketika tidak ada path.
```

## Prompt 8 — Peta Interaktif dan Visualisasi Rute

**Tujuan:** menampilkan jaringan jalan, lokasi, dan beberapa opsi rute pada peta.

```text
Sekarang implementasikan modul src/map_visualization.py dan integrasikan dengan Streamlit-Folium.

Peta menjadi elemen utama aplikasi.

Komponen visual yang wajib:
1. Batas wilayah operasional (polygon).
2. Titik restoran sebagai marker khusus.
3. Titik pelanggan sebagai marker khusus.
4. Titik hasil snapping, jika layer ini diaktifkan.
5. Garis penghubung titik asli ke titik snapped, gunakan style berbeda dan jangan campurkan dengan panjang jaringan jalan.
6. Rute utama dengan warna yang paling menonjol.
7. Rute alternatif dengan warna berbeda.
8. Popup/tooltip yang menunjukkan nama rute dan jarak.
9. Legenda rute.
10. Attribution OpenStreetMap yang terlihat.

Persyaratan teknis:
- Gunakan Folium untuk membuat map dan PolyLine.
- Gunakan st_folium dari streamlit-folium untuk menampilkan map secara interaktif.
- Pastikan koordinat Folium menggunakan [latitude, longitude].
- Pastikan geometri yang dirender telah dikonversi ke EPSG:4326.
- Gunakan geometry edge jalan yang dipilih route_engine, bukan menghubungkan node dengan garis lurus jika geometry edge tersedia.
- Hindari mengulang render peta atau mengunduh graph karena rerun Streamlit.
- Berikan pilihan layer, misalnya toggle tampilkan jaringan jalan, titik snapping, atau alternatif.
- Berikan fit bounds agar semua titik dan rute terlihat.
- Jangan memakai marker/warna yang sama untuk rute utama dan alternatif.
- Pastikan peta tetap terbaca dan tidak terlalu penuh.

Jika st_folium mengembalikan data interaksi seperti klik peta, gunakan data tersebut secara terkontrol untuk input koordinat, bukan mengubah state tanpa validasi.

Buat fungsi, misalnya:
- create_base_map(...)
- add_area_layer(...)
- add_restaurant_markers(...)
- add_customer_marker(...)
- add_snap_connectors(...)
- add_route_layers(...)
- render_delivery_map(...)

Setelah implementasi, berikan contoh pemanggilan dari halaman simulasi.
```

## Prompt 9 — UI Streamlit, Alur Pemesanan, dan Dashboard

**Tujuan:** mengintegrasikan modul menjadi web app yang dapat digunakan.

```text
Sekarang integrasikan seluruh modul ke UI Streamlit.

Halaman/fitur:

A. Dashboard
- Nama dan deskripsi aplikasi.
- Ringkasan wilayah aktif.
- Jumlah node dan edge jaringan.
- Jumlah restoran yang tersedia.
- Status jaringan/data.
- Ringkasan simulasi terakhir jika ada.

B. Data dan Wilayah
- Input/pencarian wilayah.
- Tombol muat data OSM.
- Tampilkan polygon dan jaringan pada peta.
- Tampilkan daftar restoran dalam tabel.
- Opsi input restoran manual.
- Tampilkan status sumber data OSM/manual.

C. Simulasi Pengantaran
- Pilih restoran dari daftar.
- Tombol generate pelanggan/order.
- Opsi jumlah pelanggan yang akan dibangkitkan.
- Tampilkan koordinat pelanggan yang dipilih.
- Tombol hitung rute.
- Tampilkan peta rute utama dan alternatif.
- Tampilkan kartu metrik dan tabel pembanding.
- Pengguna dapat mengganti rute yang sedang dilihat tanpa menghitung ulang bila hasil sudah tersedia.

D. Metodologi
- Penjelasan OpenStreetMap/OSMnx.
- Konsep graf berarah dan berbobot.
- Konsep edge snapping.
- Dijkstra untuk shortest path.
- Yen K-shortest loopless paths untuk alternatif.
- Rumus perhitungan jarak dan detour.
- Batasan sistem.

ATURAN STREAMLIT
1. Gunakan st.session_state untuk menyimpan wilayah aktif, graph status, daftar restoran, order aktif, route results, dan pilihan rute.
2. Inisialisasi state dengan aman.
3. Gunakan key widget yang unik.
4. Jangan menghapus hasil rute setiap kali pengguna mengubah widget yang tidak relevan.
5. Gunakan st.cache_data/st.cache_resource secara tepat. Jangan cache object yang telah dimutasi.
6. Gunakan st.spinner atau status/progress saat memuat data OSM dan menghitung rute.
7. Berikan st.error/st.warning/st.info yang jelas.
8. Jangan menampilkan exception mentah kepada pengguna. Simpan detail teknis di log/console dan tampilkan pesan yang bisa dipahami.
9. Hindari menjalankan proses download graph saat halaman hanya melakukan rerun untuk perubahan tampilan.
10. Pastikan navigasi antarpages tidak mereset data yang dibutuhkan.

DESAIN
Gunakan layout modern dan akademis. Komposisi yang diutamakan:
- sidebar untuk pengaturan dan navigasi,
- header utama dengan status,
- peta besar sebagai area utama,
- KPI di bagian atas/bawah peta,
- tabel perbandingan rute di bawahnya.

Terapkan tema warna konsisten dan kontras. Jangan berlebihan memakai emoji atau dekorasi. Semua label UI dalam Bahasa Indonesia.

Jangan membuat fitur login, database, pembayaran, atau integrasi kurir real-time karena bukan bagian MVP.

Integrasikan kode dan pastikan `streamlit run app.py` menjadi entry point yang benar. Tampilkan semua file yang diubah dan cara menguji seluruh alur.
```

## Prompt 10 — Metrik, Analisis Efisiensi, dan Interpretasi Hasil

**Tujuan:** memastikan perbandingan rute bermakna secara matematis.

```text
Sekarang audit dan lengkapi modul src/metrics.py serta tampilan hasil analisis.

Metrik minimum per rute:
1. Jarak total jaringan jalan dalam meter dan kilometer.
2. Jumlah edge yang dilalui.
3. Jumlah node pada path.
4. Selisih jarak terhadap rute utama.
5. Persentase tambahan jarak (detour percentage).
6. Edge overlap ratio terhadap rute utama.
7. Snap distance dari titik awal dan titik tujuan, ditampilkan terpisah dari jarak jalan.

Rumus:
- Selisih jarak = jarak alternatif - jarak utama.
- Detour (%) = ((jarak alternatif - jarak utama) / jarak utama) × 100%.
- Edge overlap ratio = jumlah edge yang sama antara dua rute / jumlah edge rute yang dibandingkan. Jelaskan definisi denominator yang digunakan dan konsistenkan pada UI.

Persyaratan:
- Lindungi pembagian dengan nol.
- Jangan menghitung jarak dengan koordinat garis lurus.
- Pisahkan jarak akses dari titik asli ke hasil snapping dan jarak pada jaringan graf.
- Jika jarak akses ditambahkan pada total perjalanan, jelaskan cara penjumlahannya dan gunakan aturan yang sama untuk semua rute dalam order yang sama.
- Jangan menampilkan estimasi waktu tempuh kecuali ada model kecepatan yang jelas dan diberi label estimasi, bukan waktu real-time.
- Tampilkan kesimpulan yang netral: rute terpendek adalah yang memiliki jarak jaringan paling kecil; rute alternatif dapat lebih panjang tetapi memberikan pilihan koridor berbeda.

Tambahkan tabel perbandingan dan visual ringkas yang mudah dipahami. Gunakan angka dengan pembulatan yang wajar dan satuan yang jelas.

Tambahkan tes untuk semua rumus metrik.
```

## Prompt 11 — Pengujian Menyeluruh dan Audit Kebenaran Algoritma

**Tujuan:** memastikan hasil tidak hanya terlihat benar, tetapi juga benar secara logika.

```text
Lakukan audit teknis menyeluruh terhadap proyek. Jangan menambah fitur baru sebelum masalah inti ditemukan dan diperbaiki.

Periksa:
1. Apakah graph yang digunakan benar-benar directed MultiDiGraph?
2. Apakah jalan satu arah dipertahankan?
3. Apakah bobot rute menggunakan length meter?
4. Apakah proses snapping benar-benar mencari edge terdekat dan menangani posisi virtual node?
5. Apakah edge splitting mempertahankan arah dan panjang total edge?
6. Apakah rute alternatif dihitung pada topologi graf, bukan digambar secara manual?
7. Apakah konversi MultiDiGraph ke DiGraph tetap mempertahankan edge berarah dan referensi edge asli?
8. Apakah hasil jarak sama dengan jumlah bobot edge yang dilewati?
9. Apakah geometri visualisasi mengikuti geometry edge OSM?
10. Apakah urutan koordinat konsisten untuk Shapely, GeoPandas, OSMnx, dan Folium?
11. Apakah cache atau Session State menyebabkan graph termutasi antarorder?
12. Apakah Streamlit rerun menyebabkan data hilang atau download ulang?
13. Apakah error no path, graph kosong, titik di luar area, dan OSM timeout ditangani?
14. Apakah aplikasi pernah membuat rute palsu sebagai fallback?

Jalankan:
- pemeriksaan sintaks/import,
- seluruh pytest,
- uji graf sintetis,
- smoke test aplikasi jika lingkungan memungkinkan.

Jika terdapat bug:
1. Jelaskan akar masalah.
2. Sebutkan file yang perlu diubah.
3. Perbaiki tanpa merusak modul lain.
4. Jalankan ulang tes terkait.
5. Tampilkan hasil tes sebenarnya.

Buat checklist pass/fail. Jangan menyatakan semua benar jika belum diuji. Bedakan bug yang sudah diperbaiki, risiko yang belum dapat diverifikasi, dan keterbatasan desain.
```

## Prompt 12 — UI Polish, README, Dokumentasi, dan Persiapan Presentasi

**Tujuan:** menyiapkan proyek agar rapi untuk demo dan penilaian akademik.

```text
Sekarang lakukan tahap finalisasi proyek. Pertahankan seluruh fungsi yang sudah benar.

A. UI polish
- Rapikan hierarki judul, sidebar, spacing, tabel, KPI, dan peta.
- Pastikan peta menjadi fokus utama.
- Tampilkan status loading dan pesan error yang konsisten.
- Pastikan tampilan responsif pada laptop.
- Gunakan Bahasa Indonesia yang baku dan konsisten.
- Jangan menghapus metrik atau informasi teknis yang dibutuhkan untuk menjelaskan algoritma.

B. README.md
Buat dokumentasi dengan bagian:
1. Judul dan deskripsi proyek.
2. Latar belakang masalah.
3. Tujuan sistem.
4. Fitur utama.
5. Teknologi yang digunakan.
6. Arsitektur dan struktur folder.
7. Metodologi pengambilan data OpenStreetMap.
8. Pemodelan graf berarah berbobot.
9. Edge snapping dan virtual node.
10. Dijkstra dan Yen K-shortest paths.
11. Metrik evaluasi rute.
12. Instalasi dan cara menjalankan.
13. Cara menggunakan aplikasi.
14. Batasan sistem.
15. Atribusi dan sumber data.

C. Persiapan demo
Buat skenario demo singkat:
1. Memilih wilayah.
2. Memuat data jalan dan restoran.
3. Memilih restoran.
4. Membuat pelanggan acak.
5. Menjalankan simulasi.
6. Membandingkan rute utama dan alternatif.
7. Menjelaskan kenapa jarak graf berbeda dengan jarak garis lurus.

D. Persiapan presentasi akademik
Buat ringkasan yang menjelaskan:
- masalah yang diselesaikan,
- input dan output sistem,
- alasan menggunakan OSM,
- alasan menggunakan directed weighted graph,
- alasan memilih Dijkstra dan Yen,
- fungsi edge snapping,
- metrik hasil,
- keterbatasan sistem.

Jangan mengklaim aplikasi sudah mendukung traffic real-time, turn restriction lengkap, atau ETA akurat apabila memang belum diimplementasikan.

Pastikan README sesuai implementasi yang benar-benar ada, bukan fitur yang baru direncanakan.
```

---

# BAGIAN C — PROMPT TAMBAHAN

## Prompt 13 — Debugging Error Tanpa Merusak Proyek

Gunakan prompt ini setiap kali menemukan error. Sertakan traceback, screenshot, atau log terminal setelah prompt.

```text
Saya menemukan error pada proyek Sistem Navigasi Cerdas Rute Alternatif Layanan Pesan-Antar Makanan.

Tugasmu adalah melakukan debugging secara terarah, bukan menulis ulang seluruh proyek.

Aturan:
1. Baca traceback/log lengkap terlebih dahulu.
2. Periksa file yang disebut dalam error dan modul yang berhubungan dengannya.
3. Identifikasi akar masalah, bukan hanya menyembunyikan pesan error.
4. Periksa kemungkinan masalah kompatibilitas versi library, CRS, urutan koordinat, tipe graf, Session State, caching, atau Streamlit rerun.
5. Ubah file sesedikit mungkin.
6. Jangan menghapus fitur yang telah berjalan.
7. Jangan menggunakan try/except kosong untuk menutupi error.
8. Jangan mengganti algoritma graf dengan garis lurus atau data dummy agar tampak berjalan.
9. Setelah memperbaiki, jalankan tes yang relevan atau berikan perintah uji yang spesifik.

Format jawaban:
- Akar masalah.
- File/baris yang terdampak.
- Perbaikan yang dilakukan.
- Kode final lengkap untuk file yang diubah (jika tidak bisa mengedit workspace).
- Perintah pengujian.
- Hasil pengujian atau hal yang belum dapat diverifikasi.

Berikut error/log saya:
[TEMPEL ERROR DI SINI]
```

## Prompt 14 — Optimasi Performa

```text
Audit performa aplikasi tanpa mengubah hasil perhitungan algoritma.

Fokus pada:
1. Hindari download ulang data OSM untuk wilayah yang sama.
2. Terapkan cache dengan key berdasarkan wilayah, network_type, dan parameter relevan.
3. Hindari memproses ulang graph ketika hanya UI yang berubah.
4. Jangan menyimpan banyak salinan graph besar tanpa kebutuhan.
5. Batasi jumlah kandidat K-shortest paths agar waktu komputasi wajar.
6. Hindari enumerasi seluruh simple paths.
7. Optimalkan nearest-edge query menggunakan graph terproyeksi dan pemrosesan vectorized jika sesuai.
8. Hindari render semua edge jaringan jika jumlahnya terlalu banyak; sediakan layer jaringan opsional atau batas visualisasi tanpa mengubah graph routing.
9. Pastikan cache tidak menyebabkan mutasi graph antarorder.
10. Ukur waktu pengambilan data, pemrosesan graph, snapping, route calculation, dan rendering secara terpisah.

Tampilkan bottleneck berdasarkan pengukuran. Jangan mengklaim optimasi berhasil tanpa angka sebelum/sesudah atau pengujian yang dapat diulang.
```

## Prompt 15 — Audit Ilmiah dan Konsistensi Laporan

```text
Bertindaklah sebagai reviewer akademik untuk proyek ini.

Audit apakah implementasi aplikasi benar-benar sesuai dengan judul:
"Sistem Navigasi Cerdas Rute Alternatif Layanan Pesan-Antar Makanan Menggunakan OpenStreetMap dan Algoritma Graf".

Periksa konsistensi antara:
- latar belakang dan rumusan masalah,
- tujuan dan fitur aplikasi,
- sumber data,
- pemodelan graf,
- metode snapping,
- algoritma Dijkstra,
- algoritma Yen K-shortest paths,
- definisi rute alternatif,
- rumus metrik jarak dan overlap,
- hasil pengujian,
- batasan penelitian.

Identifikasi klaim yang terlalu berlebihan atau tidak didukung implementasi. Bedakan fakta implementasi, asumsi, dan rencana pengembangan. Jangan membuat hasil pengujian atau angka performa fiktif.

Berikan:
1. Temuan yang sudah konsisten.
2. Ketidaksesuaian yang perlu diperbaiki.
3. Istilah teknis yang sebaiknya digunakan.
4. Saran perbaikan metodologi.
5. Daftar bukti yang perlu ditampilkan pada demo/laporan.
```

---

# BAGIAN D — KONFIGURASI DAN PANDUAN OPERASIONAL

## 2. Rekomendasi nilai awal konfigurasi

Nilai di bawah ini hanya nilai awal untuk MVP. Jadikan semuanya dapat diubah lewat `src/config.py` atau UI bila relevan.

| Parameter | Nilai awal yang disarankan | Keterangan |
|---|---:|---|
| `NETWORK_TYPE` | `drive` | Jaringan jalan kendaraan |
| `ROUTE_WEIGHT` | `length` | Bobot jarak dalam meter |
| `K_CANDIDATES` | 5–10 | Jumlah kandidat Yen sebelum filtering |
| `MAX_ALTERNATIVE_ROUTES` | 2–3 | Jumlah alternatif yang ditampilkan |
| `MAX_DETOUR_RATIO` | 1.50 | Alternatif maksimal 1,5 kali rute utama |
| `MAX_EDGE_OVERLAP` | 0.85 | Kandidat dengan overlap terlalu tinggi dapat ditolak |
| `MAX_SNAP_DISTANCE_M` | 100 | Batas awal jarak titik ke ruas jalan; sesuaikan kondisi wilayah |
| `CUSTOMER_COUNT` | 10 | Jumlah titik pelanggan awal |
| `RANDOM_SEED` | 42 | Reproduksibilitas simulasi |
| `MAX_POINT_ATTEMPTS` | 500 | Batas percobaan generator pelanggan |

Catatan: threshold overlap, detour, dan snap distance bukan standar universal. Nilai terbaik perlu dievaluasi menggunakan beberapa pasangan titik dan wilayah uji.

## 3. Alur penggunaan aplikasi yang diharapkan

```text
Pilih Wilayah Operasional
          |
          v
Ambil Polygon Wilayah dari OSM
          |
          v
Unduh Jaringan Jalan (OSMnx)
          |
          +-----------------------------+
          |                             |
          v                             v
Ambil POI Restoran              Bentuk Directed Graph
          |                             |
          v                             |
Pilih Restoran                          |
          |                             |
          v                             |
Generate Titik Pelanggan                |
          |                             |
          v                             |
Edge Snapping + Virtual Node <----------+
          |
          v
Dijkstra: Rute Utama
          |
          v
Yen: Kandidat Rute Alternatif
          |
          v
Filter Overlap dan Detour
          |
          v
Hitung Metrik Jarak
          |
          v
Visualisasi Peta + Perbandingan Rute
```

## 4. Perintah menjalankan proyek di Windows PowerShell

Folder kerja proyek yang digunakan adalah `D:\Coolyeah\Semester 5\GPS\Projek`. Buka folder tersebut langsung di VS Code melalui **File → Open Folder**, lalu buka terminal terintegrasi. Karena path mengandung spasi, selalu gunakan tanda kutip saat menjalankan perintah `cd`.

Gunakan Python 3.11 sebagai baseline lingkungan, kecuali dependency yang dipilih mengharuskan versi lain.

```powershell
# Masuk ke folder proyek
cd "D:\Coolyeah\Semester 5\GPS\Projek"

# Buat virtual environment
py -3.11 -m venv .venv

# Aktifkan virtual environment
.\.venv\Scripts\Activate.ps1

# Jika PowerShell memblokir aktivasi untuk sesi ini saja:
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1

# Upgrade pip
python -m pip install --upgrade pip

# Install dependency
pip install -r requirements.txt

# Jalankan aplikasi
streamlit run app.py
```

Jika perintah `py -3.11` tidak tersedia, periksa instalasi Python dan gunakan interpreter yang sesuai dengan dependency proyek. Jangan memasang library geospasial secara acak dari beberapa environment Python yang berbeda.

## 5. Checklist acceptance test akhir

### Data dan wilayah
- [ ] Pengguna dapat memilih/memasukkan wilayah.
- [ ] Polygon wilayah valid dan ditampilkan pada peta.
- [ ] Jaringan jalan OSM berhasil dimuat.
- [ ] Data restoran memiliki sumber yang jelas.
- [ ] Aplikasi memberi pesan yang tepat jika data OSM gagal dimuat.

### Graf dan snapping
- [ ] Graf utama berarah dan berbobot.
- [ ] Edge satu arah tidak dibalik secara otomatis.
- [ ] Bobot edge menggunakan length meter.
- [ ] Koordinat diproyeksikan sebelum operasi jarak terdekat.
- [ ] Snap distance dihitung dan divalidasi.
- [ ] Virtual node/edge splitting tidak merusak arah jaringan.
- [ ] Jumlah bobot segmen hasil split konsisten dengan edge awal.

### Routing
- [ ] Dijkstra mengembalikan rute utama terpendek berdasarkan length.
- [ ] Rute alternatif merupakan path yang benar-benar valid pada graf.
- [ ] Rute alternatif tidak identik dengan rute utama.
- [ ] Tidak ada path yang melanggar arah edge.
- [ ] No-path ditangani tanpa membuat garis lurus sebagai pengganti.
- [ ] Jarak rute sesuai dengan total bobot edge.

### UI dan simulasi
- [ ] Titik pelanggan berada dalam polygon.
- [ ] Peta memperlihatkan rute dan marker yang benar.
- [ ] Warna setiap rute dibedakan dan memiliki legenda.
- [ ] Tabel perbandingan menampilkan unit yang benar.
- [ ] State simulasi tidak hilang akibat rerun yang tidak relevan.
- [ ] Graph tidak diunduh ulang setiap perubahan kecil widget.

### Dokumentasi
- [ ] README sesuai kondisi implementasi.
- [ ] Sumber dan atribusi OpenStreetMap dicantumkan.
- [ ] Batasan model dijelaskan.
- [ ] Tes yang dijalankan dilaporkan secara jujur.

---

# BAGIAN E — REFERENSI TEKNIS RESMI

Gunakan dokumentasi resmi ini sebagai acuan ketika AI mengimplementasikan API. Periksa lagi versi paket yang benar-benar dipasang karena API library dapat berubah.

1. **OSMnx User Reference** — pengambilan graph dari polygon, projection, nearest edges, dan nearest nodes:  
   https://osmnx.readthedocs.io/en/stable/user-reference.html
2. **NetworkX `shortest_simple_paths`** — kandidat jalur sederhana terurut dan catatan algoritma Yen; fungsi ini tidak mendukung MultiGraph/MultiDiGraph secara langsung:  
   https://networkx.org/documentation/stable/reference/algorithms/generated/networkx.algorithms.simple_paths.shortest_simple_paths.html
3. **Streamlit Session State** — mempertahankan state antar-rerun:  
   https://docs.streamlit.io/develop/api-reference/caching-and-state/st.session_state
4. **Streamlit Caching** — `st.cache_data` dan `st.cache_resource`:  
   https://docs.streamlit.io/develop/concepts/architecture/caching
5. **streamlit-folium** — integrasi Folium dengan Streamlit dan fungsi `st_folium`:  
   https://github.com/randyzwitch/streamlit-folium
6. **OpenStreetMap Tile Usage Policy** — penggunaan tile, cache, identifikasi aplikasi, dan atribusi:  
   https://operations.osmfoundation.org/policies/tiles/
7. **Nominatim Usage Policy** — kebijakan penggunaan layanan geocoding publik:  
   https://operations.osmfoundation.org/policies/nominatim/

**Catatan atribusi:** peta harus menampilkan atribusi OpenStreetMap yang dapat dibaca, misalnya `© OpenStreetMap contributors`. Server tile standar OSM memiliki kebijakan penggunaan tersendiri; jangan melakukan bulk download atau prefetch tile dan patuhi ketentuan caching serta identifikasi aplikasi. Untuk geocoding publik Nominatim, perhatikan batas permintaan dan identifikasi aplikasi.

---

## 6. Saran urutan pengerjaan paling aman

| Urutan | Prompt | Hasil yang harus sudah berfungsi |
|---:|---|---|
| 1 | Prompt 0 | AI memahami spesifikasi dan batasan proyek |
| 2 | Prompt 1 | Blueprint dan arsitektur disepakati |
| 3 | Prompt 2 | Streamlit dapat dijalankan |
| 4 | Prompt 3 | Polygon, graph OSM, dan restoran dapat dimuat |
| 5 | Prompt 4 | Graf berarah tervalidasi |
| 6 | Prompt 5 | Snapping dan virtual node bekerja |
| 7 | Prompt 6 | Dijkstra dan rute alternatif bekerja pada graf sintetis |
| 8 | Prompt 7 | Titik pelanggan dan simulasi order bekerja |
| 9 | Prompt 8 | Peta menggambar rute dari geometri edge yang benar |
| 10 | Prompt 9 | Seluruh modul terintegrasi dalam UI |
| 11 | Prompt 10 | Metrik hasil konsisten |
| 12 | Prompt 11 | Tes dan audit algoritma lulus |
| 13 | Prompt 12 | README dan demo siap |

Prompt 13–15 digunakan sesuai kebutuhan untuk debugging, optimasi, serta pemeriksaan akademik.

**Rekomendasi:** prioritaskan kebenaran graf, snapping, dan algoritma rute sebelum mempercantik UI. Dalam proyek ini, kualitas metodologi dan validitas hasil perhitungan jauh lebih penting daripada sekadar tampilan peta yang menarik.
