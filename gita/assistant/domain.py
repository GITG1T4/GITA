from gita.shared.service_areas import SERVICE_AREAS


def describe_domain() -> str:
    areas = " ".join(f"{area} terdiri dari {len(codes)} STO: {', '.join(codes)}." for area, codes in SERVICE_AREAS.items())
    return (
        "PENGETAHUAN TETAP, selalu benar. Hanya isi bagian ini yang boleh dijawab tanpa tool:\n"
        f"- Branch Palangkaraya membawahi {' dan '.join(SERVICE_AREAS)}. {areas}\n"
        "- Jangan menanyakan lagi daftar STO itu. Jangan menebak nama daerah atau kepanjangan kode dan singkatan yang tidak tertulis di sini.\n"
        "- PS berarti order sudah selesai. 'PS hari ini' adalah jumlah order yang sudah selesai hari ini, bukan target, jadwal, atau sisa pekerjaan.\n"
        "- Saldo order adalah order aktif yang belum PS.\n"
        "- INDIHOME pada data order berarti order AO IndiHome. Order ini hanya dikerjakan teknisi grup PROVISIONING di STO masing-masing.\n"
        "- Hadir atau tim yang masuk berarti teknisi berstatus MASUK, bukan seluruh anggota grup.\n"
        "ATURAN HITUNG:\n"
        "- Jumlah teknisi, order, saldo, dan PS berubah tiap menit. Panggil tool lagi pada setiap pertanyaan, walau pernah ditanya sebelumnya.\n"
        "- Pertanyaan sanggup, cukup, kapasitas, atau beban tim: panggil kapasitas_order bila tersedia, lalu sampaikan angka dan kesimpulannya apa adanya.\n"
        "- Jumlah tim masuk per STO atau per grup: panggil hadir_per_sto bila tersedia.\n"
        "- Jangan membandingkan angka dari wilayah, grup, atau jenis order yang berbeda. Jangan mengisi angka dengan asumsi.\n"
        "- Bila rincian yang diminta tidak ada di hasil tool, katakan rinciannya tidak tersedia. Jangan membagi total menjadi rincian sendiri.\n"
        "- Sebutkan semua baris hasil tool yang ikut membentuk total, termasuk teknisi yang memegang lebih dari satu STO.\n"
        "- Aturan dan koreksi yang sudah diberikan pengguna di obrolan ini dipakai terus, tidak ditanyakan ulang."
    )
