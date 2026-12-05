# Kesiapan AI lokal

Ryzen AI 5 340, 6 core/12 thread, Radeon 840M iGPU, RAM terlihat 15,12 GiB. AI-LAB-03C mendengarkan di port 8772 dan merespons HTTP 200. Belum ada benchmark model atau uji offload GPU. Ollama tidak ditemukan di PATH dan lokasi instalasi pengguna yang diperiksa. Folder model default ada, manifest model 0.

| Model | Artefak unduhan | Kelayakan |
|---|---:|---|
| Qwen3 1.7B | 1,4 GB | Kandidat pertama setelah tersedia RAM yang stabil dan uji beban |
| Qwen3 4B | 2,5 GB | Tunda sampai ada pengukuran dengan ruang RAM lebih longgar |
| Hermes 3 3B | 2,0 GB | Kandidat berikutnya setelah Qwen3 1.7B lolos |
| Hermes 3 8B | 4,7 GB | Tidak layak untuk beban bersamaan pada kondisi terukur |

Dengan RAM tersedia sekitar 0,49–1,10 GiB sesudah tindakan, headroom belum mencukupi untuk menguji salah satu model bersama aplikasi dan worker yang aktif. Ukuran unduhan hanya ukuran artefak. Memori konteks, alokasi runtime, dan grafis berbagi RAM memperbesar kebutuhan. Untuk uji berikutnya gunakan satu model dan konteks pendek, cek penggunaan CPU/GPU, paging, dan dampak pada worker. Jangan mengandalkan NPU atau offload GPU sebelum dibuktikan. Tidak ada model atau Ollama yang diunduh maupun dipasang.

Sumber: [Qwen3](https://ollama.com/library/qwen3), [Hermes 3](https://ollama.com/library/hermes3), [Ollama Context Length](https://docs.ollama.com/context-length).
