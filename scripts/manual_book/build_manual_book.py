from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageOps
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "output" / "manual-book"
RAW_IMAGE_DIR = OUT_DIR / "images"
CROP_IMAGE_DIR = OUT_DIR / "images-cropped"
DOCX_PATH = OUT_DIR / "Manual_Book_Web_Control_Center_SA_Palangkaraya.docx"

FONT = "Aptos"
NAVY = "0B2545"
BLUE = "0E7490"
CYAN = "06B6D4"
MUTED = "64748B"
LIGHT = "E8EEF5"
PALE_CYAN = "E6F8FB"
PALE_GOLD = "FFF7E0"
PALE_RED = "FDECEC"
WHITE = "FFFFFF"
INK = "172033"


def rgb(hex_value: str) -> RGBColor:
    return RGBColor.from_string(hex_value)


def set_run_font(run, size: float | None = None, bold: bool | None = None,
                 color: str | None = None, italic: bool | None = None) -> None:
    run.font.name = FONT
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), FONT)
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), FONT)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if color is not None:
        run.font.color.rgb = rgb(color)


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=100, start=120, bottom=100, end=120) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for margin, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{margin}"))
        if node is None:
            node = OxmlElement(f"w:{margin}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_geometry(table, widths_dxa: list[int], indent_dxa: int = 120) -> None:
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    tbl_pr = table._tbl.tblPr
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(sum(widths_dxa)))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_ind = tbl_pr.find(qn("w:tblInd"))
    if tbl_ind is None:
        tbl_ind = OxmlElement("w:tblInd")
        tbl_pr.append(tbl_ind)
    tbl_ind.set(qn("w:w"), str(indent_dxa))
    tbl_ind.set(qn("w:type"), "dxa")

    grid = table._tbl.tblGrid
    for child in list(grid):
        grid.remove(child)
    for width in widths_dxa:
        col = OxmlElement("w:gridCol")
        col.set(qn("w:w"), str(width))
        grid.append(col)

    for row in table.rows:
        for index, cell in enumerate(row.cells):
            width = widths_dxa[min(index, len(widths_dxa) - 1)]
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_w = tc_pr.find(qn("w:tcW"))
            if tc_w is None:
                tc_w = OxmlElement("w:tcW")
                tc_pr.append(tc_w)
            tc_w.set(qn("w:w"), str(width))
            tc_w.set(qn("w:type"), "dxa")
            set_cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def add_page_field(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = paragraph.add_run("Halaman ")
    set_run_font(run, 8.5, color=MUTED)
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    paragraph._p.append(fld)


def shade_paragraph(paragraph, fill: str, border: str = "D9E3EC") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    p_pr.append(shd)
    p_bdr = OxmlElement("w:pBdr")
    for edge in ("top", "left", "bottom", "right"):
        node = OxmlElement(f"w:{edge}")
        node.set(qn("w:val"), "single")
        node.set(qn("w:sz"), "6")
        node.set(qn("w:space"), "5")
        node.set(qn("w:color"), border)
        p_bdr.append(node)
    p_pr.append(p_bdr)


def add_callout(doc: Document, label: str, text: str, tone: str = "info") -> None:
    fill = {"info": PALE_CYAN, "warn": PALE_GOLD, "risk": PALE_RED}.get(tone, PALE_CYAN)
    border = {"info": "7DD3FC", "warn": "F5C04A", "risk": "F59AA5"}.get(tone, "7DD3FC")
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(5)
    p.paragraph_format.space_after = Pt(8)
    p.paragraph_format.left_indent = Inches(0.08)
    p.paragraph_format.right_indent = Inches(0.08)
    shade_paragraph(p, fill, border)
    r = p.add_run(f"{label}: ")
    set_run_font(r, 9.5, bold=True, color=NAVY)
    r = p.add_run(text)
    set_run_font(r, 9.5, color=INK)


def add_body(doc: Document, text: str, bold_prefix: str | None = None) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.2
    if bold_prefix and text.startswith(bold_prefix):
        r = p.add_run(bold_prefix)
        set_run_font(r, 10.5, bold=True, color=NAVY)
        text = text[len(bold_prefix):]
    r = p.add_run(text)
    set_run_font(r, 10.5, color=INK)


def add_steps(doc: Document, steps: list[str]) -> None:
    for step in steps:
        p = doc.add_paragraph(style="List Number")
        p.paragraph_format.left_indent = Inches(0.38)
        p.paragraph_format.first_line_indent = Inches(-0.19)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.18
        r = p.add_run(step)
        set_run_font(r, 10.2, color=INK)


def add_bullets(doc: Document, items: list[str]) -> None:
    for item in items:
        p = doc.add_paragraph(style="List Bullet")
        p.paragraph_format.left_indent = Inches(0.38)
        p.paragraph_format.first_line_indent = Inches(-0.19)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.18
        r = p.add_run(item)
        set_run_font(r, 10.2, color=INK)


def crop_white_canvas(source: Path, target: Path) -> Path:
    image = Image.open(source).convert("RGB")
    white = Image.new("RGB", image.size, "white")
    diff = ImageChops.difference(image, white).convert("L")
    mask = diff.point(lambda value: 255 if value > 12 else 0)
    bbox = mask.getbbox()
    if bbox:
        left, top, right, bottom = bbox
        pad = 3
        bbox = (max(0, left - pad), max(0, top - pad), min(image.width, right + pad), min(image.height, bottom + pad))
        image = image.crop(bbox)
    image = ImageOps.expand(image, border=4, fill="#D7E2EA")
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, optimize=True)
    return target


def prepare_images() -> dict[str, Path]:
    prepared: dict[str, Path] = {}
    for source in sorted(RAW_IMAGE_DIR.glob("*.png")):
        target = CROP_IMAGE_DIR / source.name
        prepared[source.stem] = crop_white_canvas(source, target)

    telegram_sources = {
        "telegram-wo": Path(r"C:\Users\ASUS\AppData\Local\Temp\codex-clipboard-990c18a3-b52a-4304-9655-838695ef3e00.png"),
        "telegram-briefing-recap": Path(r"C:\Users\ASUS\AppData\Local\Temp\codex-clipboard-2cb2ebc9-fceb-4400-b787-a6d0eb1bc5a5.png"),
        "telegram-final-report": Path(r"C:\Users\ASUS\AppData\Local\Temp\codex-clipboard-5999bc12-679d-4927-8f50-fb710673957a.png"),
        "telegram-belum-absen": Path(r"C:\Users\ASUS\AppData\Local\Temp\codex-clipboard-a7df636a-6da9-429f-8ece-3f779cbe5b93.png"),
        "telegram-tactical-login": Path(r"C:\Users\ASUS\AppData\Local\Temp\codex-clipboard-aaa9e5bf-5719-4914-a66a-bdb28e61052c.png"),
    }
    for key, source in telegram_sources.items():
        if source.exists():
            prepared[key] = crop_white_canvas(source, CROP_IMAGE_DIR / f"{key}.png")
    return prepared


def add_figure(doc: Document, image_path: Path, caption: str, max_width: float = 6.5) -> None:
    with Image.open(image_path) as im:
        ratio = im.width / max(im.height, 1)
    width = max_width
    if ratio < 0.9:
        width = 2.75
    elif ratio < 1.4:
        width = 4.25
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True
    run = p.add_run()
    run.add_picture(str(image_path), width=Inches(width))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.space_after = Pt(8)
    r = cap.add_run(caption)
    set_run_font(r, 8.3, italic=True, color=MUTED)


def add_menu_section(doc: Document, number: int, section: dict, images: dict[str, Path]) -> None:
    doc.add_page_break()
    heading = doc.add_heading(f"{number}. {section['title']}", level=1)
    heading.paragraph_format.keep_with_next = True
    if section["image"] in images:
        add_figure(doc, images[section["image"]], f"Gambar {number}. Tampilan aktual menu {section['title']} pada snapshot 24/08/2026.")
    add_body(doc, section["purpose"], "Fungsi: ")
    h = doc.add_heading("Cara menggunakan", level=2)
    h.paragraph_format.keep_with_next = True
    add_steps(doc, section["steps"])
    add_callout(doc, section.get("note_label", "Perhatian"), section["note"], section.get("tone", "warn"))


MENU_SECTIONS = [
    {
        "title": "Dashboard",
        "image": "01-dashboard",
        "purpose": "Fungsi: Ringkasan operasional untuk absensi, briefing, progres per grup, tren kehadiran, OPS, approval, dan surat tugas pada tanggal aktif.",
        "steps": [
            "Pastikan Tanggal Data sesuai hari operasi, lalu pilih Cek Data.",
            "Baca kartu Sudah Absen, Belum Absen, Teknisi Terjadwal, Briefing Valid, dan Evidence Ditolak.",
            "Gunakan filter Service Area, STO Master DB, dan Real Job untuk mempersempit rekap.",
            "Pada tabel tindak lanjut, pilih alasan briefing, isi catatan bila diperlukan, lalu pilih Simpan.",
            "Gunakan tautan Lihat Semua Teknisi, Approval Center, OPS, atau Surat Tugas untuk membuka detail.",
        ],
        "note": "Angka Total Teknisi dan Teknisi Terjadwal dapat memakai populasi berbeda. Gunakan Valid DB TACC sebagai roster operasional dan baca status tidak hadir hanya setelah batas waktunya lewat.",
    },
    {
        "title": "Master Data Teknisi",
        "image": "02-master-data",
        "purpose": "Fungsi: Membandingkan master PostgreSQL dengan snapshot Tactical serta memelihara identitas, NIK, Real Job, STO, Telegram, dan atribut teknisi.",
        "steps": [
            "Baca kartu Master Database, Tactical Terbaru, NIK Cocok, Cocok Semua Kolom, Perlu Validasi, Master Saja, dan Tactical Saja.",
            "Gunakan pencarian dan Status Perbandingan untuk menemukan teknisi yang perlu ditindaklanjuti.",
            "Pilih Tambah Teknisi untuk membuat master baru secara manual.",
            "Untuk data Tactical yang valid tetapi belum menjadi master, lengkapi NIK, nama, SA, STO, Job Tactical, Unit, dan Craft, lalu pilih Simpan dan Lengkapi atau Jadikan Master.",
            "Pilih Edit pada teknisi yang sudah ada untuk memperbarui profil tanpa menghapus nilai valid yang sudah tersimpan.",
        ],
        "note": "Tactical adalah referensi pembanding. Jangan menyalin Craft Tactical langsung menjadi Job ID Real tanpa validasi pekerjaan aktual. Perubahan NIK harus mempertahankan data lama yang belum tersedia pada NIK aktif.",
        "tone": "risk",
    },
    {
        "title": "Daftar Teknisi",
        "image": "03-teknisi",
        "purpose": "Fungsi: Memantau status kehadiran harian setiap teknisi beserta NIK, grup, STO, sumber status, dan waktu sinkron Tactical.",
        "steps": [
            "Pilih tanggal yang ingin dipantau.",
            "Gunakan kolom Cari untuk nama, NIK, STO, atau username Telegram.",
            "Pilih Status, Grup, dan STO, kemudian tekan Terapkan Filter.",
            "Baca kartu status untuk melihat jumlah data Tactical, MASUK, LIBUR/CUTI, dan belum memiliki status.",
            "Klik nama teknisi untuk membuka detail profil dan riwayat yang tersedia.",
        ],
        "note": "Status teknisi nonaktif tidak boleh masuk roster reminder. Jika satu teknisi mempunyai lebih dari satu STO, periksa kembali pemodelan STO pada master sebelum dipakai sebagai filter operasional.",
    },
    {
        "title": "Jadwal Kehadiran",
        "image": "04-jadwal-kehadiran",
        "purpose": "Fungsi: Rekap bulanan kehadiran, cuti, izin, libur, dan status lain per kelompok pekerjaan.",
        "steps": [
            "Pilih bulan pada kontrol Bulan.",
            "Tekan Tampilkan untuk memuat rekap bulan terpilih.",
            "Periksa ringkasan Total Input, Hadir, Cuti/Izin, dan Libur.",
            "Baca tabel per kelompok PROVISIONING, B2C, B2B, dan MAINTENANCE untuk melihat persentase hadir harian.",
        ],
        "note": "Jika semua nilai nol, periksa apakah data jadwal untuk bulan tersebut sudah dimuat ke PostgreSQL atau masih mengandalkan sumber fallback.",
    },
    {
        "title": "OPS Panel",
        "image": "05-ops-panel",
        "purpose": "Fungsi: Memantau request operasional seperti BBM dan material, nominal, metode pembayaran, status approval, serta penyelesaian evidence.",
        "steps": [
            "Pilih Tanggal Data dan tekan Cek Data.",
            "Baca Total Request, Total Nominal, Total Approved, dan Pending.",
            "Gunakan panel Status OPS untuk membandingkan Pending, Approved, Completed, dan Rejected.",
            "Periksa Top Metode, Keperluan Teratas, Quick Insight, dan Request OPS Terbaru.",
            "Buka Approval Center apabila terdapat request yang menunggu keputusan.",
        ],
        "note": "Untuk BBM, pastikan foto plat, odometer awal, bukti transfer, odometer akhir, dan nota merujuk pada request yang sama sebelum dinyatakan selesai.",
    },
    {
        "title": "Approval Center",
        "image": "06-approval-center",
        "purpose": "Fungsi: Meja persetujuan untuk pengaitan akun Telegram dan request OPS yang masih pending.",
        "steps": [
            "Periksa kartu Total Pending, Akun Telegram, dan OPS.",
            "Pada Approval Akun Pending, cocokkan NIK, nama Telegram, username, Chat ID, STO, Service Area, dan waktu pengajuan.",
            "Pada Approval OPS, cocokkan request, tanggal, teknisi, keperluan, nominal, metode, plat, dan evidence.",
            "Setujui atau tolak hanya setelah identitas dan bukti sesuai.",
        ],
        "note": "Approval adalah tindakan yang mengubah data atau status. Jangan menyetujui hanya berdasarkan nama; gunakan NIK, Chat ID, request ID, dan evidence sebagai bukti silang.",
        "tone": "risk",
    },
    {
        "title": "Surat Tugas",
        "image": "07-surat-tugas",
        "purpose": "Fungsi: Memantau permintaan surat tugas, personel, tujuan, transportasi, dan rentang penugasan.",
        "steps": [
            "Pilih Tanggal Data dan tekan Cek Data.",
            "Baca Total Request, Total Personel, Tujuan Teratas, dan Transport Dominan.",
            "Gunakan panel Kota Tujuan Teratas dan Transportasi untuk melihat pola penugasan.",
            "Periksa Surat Tugas Terbaru untuk requester, teknisi, perihal, asal, tujuan, tanggal, transport, dan status.",
        ],
        "note": "Jika data kosong, pastikan request dibuat melalui alur surat tugas dan tanggal operasional yang dipilih benar.",
    },
    {
        "title": "KPRO Analysis",
        "image": "08-kpro-analysis",
        "purpose": "Fungsi: Analisis data KPRO dari PostgreSQL integration_data_rows tanpa membaca Google Sheets secara langsung.",
        "steps": [
            "Atur pencarian NIK/teknisi/WO, Branch, Service Area, STO, Validation, CRM Type, rentang tanggal, dan Limit.",
            "Tekan Terapkan untuk memuat hasil sesuai filter.",
            "Baca KPI PS/RE, Lewat MANJA, Kendala, STO terbanyak, dan produktivitas teknisi.",
            "Telusuri Tabel Histori MANJA, Jam RE, Kendala, Daily PS/RE, Status Progress, serta Detail Row Olahan.",
            "Gunakan Log KPRO apabila snapshot tidak baru atau jumlah baris tidak wajar.",
        ],
        "note": "Nilai Area pada laporan harus berasal dari mapping yang disepakati, bukan PAMASUKA atau AREA angka. Periksa waktu update sebelum mengambil keputusan.",
        "tone": "risk",
    },
    {
        "title": "BIMA + KPRO Report",
        "image": "09-bima-kpro-report",
        "purpose": "Fungsi: Laporan canonical gabungan BIMA dan KPRO untuk PS/RE, kendala WFM, umur MANJA, saldo WO, tren, dan detail order.",
        "steps": [
            "Pilih Tanggal Report, Transaksi, Produk, Kategori Order, CRM Order Type, dan Target Minimal.",
            "Tekan Terapkan dan periksa indikator kesehatan snapshot BIMA serta KPRO.",
            "Klik nilai atau kartu yang dapat dibuka untuk menampilkan daftar order pembentuk angka.",
            "Di modal Detail, gunakan pencarian dan filter kolom untuk mempersempit order.",
            "Gunakan Tampilkan Kolom untuk memilih kolom dan Download Excel untuk ekspor hasil.",
        ],
        "note": "Pastikan kolom Area memakai mapping master. Jika data BIMA dan KPRO berbeda, tampilkan perbedaan secara eksplisit dan jangan mengisi nilai yang tidak tersedia.",
        "tone": "risk",
    },
    {
        "title": "Dashboard Performansi",
        "image": "10-dashboard-performansi",
        "purpose": "Fungsi: Analisis manajemen PS/RE terhadap target, produktivitas teknisi, kendala akhir, dan performa per Service Area.",
        "steps": [
            "Pilih Periode, Tanggal Acuan, Target PS/RE, rentang data, transaksi, produk, kategori, dan CRM Order Type.",
            "Tekan Terapkan untuk menghitung ulang dashboard.",
            "Baca KPI PS/RE, produktivitas teknisi, dan kendala final.",
            "Gunakan grafik tren untuk membandingkan performa harian dengan target.",
            "Periksa Top Produktivitas, Komposisi Kendala, dan Performa per Service Area.",
        ],
        "note": "Selalu sebutkan periode dan filter ketika membagikan angka performansi. Angka tanpa konteks periode dapat menghasilkan interpretasi yang salah.",
    },
    {
        "title": "FFG Garansi Pasang Baru",
        "image": "11-ffg-garansi",
        "purpose": "Fungsi: Memantau order COMPWORK yang masih berada dalam masa karantina garansi pemasangan baru.",
        "steps": [
            "Cari berdasarkan order, WONUM, pelanggan, atau nomor internet.",
            "Pilih Service Area, STO, Status Ukur, dan jenis AO/MO/PDA/INDIBIZ, lalu tekan Terapkan.",
            "Baca Garansi Aktif, Baru PS, Rilis kurang dari satu bulan, tujuh hari, dan 24 jam.",
            "Klik nama SA atau angka pada ringkasan untuk membuka detail order.",
            "Gunakan Download Excel untuk mengekspor daftar yang sedang ditampilkan.",
        ],
        "note": "Prioritaskan order yang mendekati akhir karantina dan verifikasi status ukur sebelum eskalasi.",
    },
    {
        "title": "WO Dispatch",
        "image": "12-wo-dispatch",
        "purpose": "Fungsi: Mengendalikan antrean work order, assignment teknisi, progres lapangan, kendala, dan hasil penyelesaian.",
        "steps": [
            "Tekan Sinkronkan Order untuk memuat snapshot terbaru apabila diperlukan.",
            "Gunakan Filter Antrean dan filter order, tanggal, SA, STO, status, prefix, produk, kategori, CRM type, serta teknisi.",
            "Buka hierarki Branch, SA, STO, teknisi, lalu pilih order yang akan diproses.",
            "Pada Assign Teknisi, pilih teknisi utama, pendamping, prioritas, target, dan catatan.",
            "Periksa Chat ID Telegram teknisi, kemudian pilih Assign dan Kirim Telegram.",
            "Pantau perubahan status ASSIGNED, ACCEPTED, OTW, ON SITE, IN PROGRESS, KENDALA, DONE AHR, dan PS.",
        ],
        "note": "Jika muncul Chat not found, assignment database bisa sudah tersimpan tetapi Telegram gagal. Verifikasi Chat ID dan jangan membuat assignment ganda sebelum mengecek status order.",
        "tone": "risk",
    },
    {
        "title": "Command Center",
        "image": "13-command-center",
        "purpose": "Fungsi: Menjalankan fungsi bot dari web, termasuk laporan, reminder, sinkronisasi, pemeriksaan session, dan diagnosis.",
        "steps": [
            "Pilih Tanggal Data dan Aksi Bot.",
            "Untuk laporan atau reminder, gunakan aksi Preview terlebih dahulu.",
            "Periksa hasil preview dan target penerima.",
            "Untuk aksi kirim atau ubah data, aktifkan Konfirmasi hanya setelah seluruh nilai benar.",
            "Tekan Jalankan atau Run dan periksa hasil yang ditampilkan.",
        ],
        "note": "Aksi Kirim Reminder Grup, Kirim Laporan Akhir, dan sinkronisasi dapat berdampak ke pihak lain atau mengubah data. Preview tidak boleh dilewati.",
        "tone": "risk",
    },
    {
        "title": "Log Monitor",
        "image": "14-log-monitor",
        "purpose": "Fungsi: Menelusuri aktivitas bot, command, error, dan hasil integrasi KPRO, WFM, serta Tactical dari PostgreSQL.",
        "steps": [
            "Isi Command bila ingin mencari fungsi tertentu, misalnya /isi, /kpro, atau web.",
            "Pilih Status, Integrasi, dan jumlah Limit, lalu tekan Terapkan.",
            "Periksa Total Log, Success, Error, dan Hit selama 24 jam.",
            "Baca Bot Logs Terbaru untuk detail kejadian dan Integration Runs untuk status proses sumber data.",
            "Klik KPRO, WFM, atau TACTICAL untuk membuka detail integrasi terkait.",
        ],
        "note": "Gunakan waktu, command, status, dan detail error sebagai satu rangkaian. Jangan menyimpulkan masalah hanya dari jumlah error agregat.",
    },
    {
        "title": "AI Center",
        "image": "15-ai-center",
        "purpose": "Fungsi: Antarmuka pertanyaan untuk data absensi, teknisi, OPS, dan dokumen dengan mode AI lokal/rule-based yang tersedia saat ini.",
        "steps": [
            "Tulis pertanyaan yang spesifik pada kotak input atau pilih salah satu contoh prompt.",
            "Jika diperlukan, pilih dokumen pada Upload Dokumen.",
            "Tekan Kirim ke AI dan baca jawaban beserta konteks tanggalnya.",
            "Gunakan Reset Sesi AI untuk menghapus konteks percakapan sebelumnya.",
            "Mic Input hanya digunakan pada browser yang mendukung speech recognition.",
        ],
        "note": "Pada snapshot ini AI Live belum aktif dan halaman memakai AI lokal/rule-based. Verifikasi jawaban penting terhadap tabel sumber sebelum dipakai sebagai keputusan operasional.",
        "tone": "risk",
    },
]


def configure_styles(doc: Document) -> None:
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = FONT
    normal._element.rPr.rFonts.set(qn("w:ascii"), FONT)
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), FONT)
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = rgb(INK)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.2

    for name, size, color, before, after in (
        ("Title", 30, NAVY, 0, 8),
        ("Subtitle", 14, BLUE, 0, 12),
        ("Heading 1", 17, BLUE, 18, 9),
        ("Heading 2", 13, NAVY, 12, 6),
        ("Heading 3", 11.5, NAVY, 9, 4),
    ):
        style = styles[name]
        style.font.name = FONT
        style._element.rPr.rFonts.set(qn("w:ascii"), FONT)
        style._element.rPr.rFonts.set(qn("w:hAnsi"), FONT)
        style.font.size = Pt(size)
        style.font.color.rgb = rgb(color)
        style.font.bold = name != "Subtitle"
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True

    for list_name in ("List Number", "List Bullet"):
        style = styles[list_name]
        style.font.name = FONT
        style._element.rPr.rFonts.set(qn("w:ascii"), FONT)
        style._element.rPr.rFonts.set(qn("w:hAnsi"), FONT)
        style.font.size = Pt(10.2)
        style.paragraph_format.space_after = Pt(4)
        style.paragraph_format.line_spacing = 1.18


def add_header_footer(section) -> None:
    header = section.header
    hp = header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = hp.add_run("WEB CONTROL CENTER - SA PALANGKARAYA | MANUAL OPERATOR")
    set_run_font(r, 8, bold=True, color=MUTED)
    footer = section.footer
    fp = footer.paragraphs[0]
    add_page_field(fp)


def build_document(images: dict[str, Path]) -> Document:
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.72)
    section.bottom_margin = Inches(0.68)
    section.left_margin = Inches(1.0)
    section.right_margin = Inches(1.0)
    section.header_distance = Inches(0.32)
    section.footer_distance = Inches(0.32)
    configure_styles(doc)
    add_header_footer(section)

    props = doc.core_properties
    props.title = "Manual Book Web Control Center SA Palangkaraya"
    props.subject = "Panduan operator seluruh menu web, Telegram, evidence, dan troubleshooting"
    props.author = "SA Palangkaraya"
    props.keywords = "SA Palangkaraya, Absen Lensa, Manual Book, KPRO, BIMA, Tactical, Telegram"

    # Editorial cover
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(58)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("PANDUAN OPERASIONAL")
    set_run_font(r, 11, bold=True, color=CYAN)

    p = doc.add_paragraph(style="Title")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("MANUAL BOOK\nWEB CONTROL CENTER")
    set_run_font(r, 29, bold=True, color=NAVY)

    p = doc.add_paragraph(style="Subtitle")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("SA Palangkaraya - Absen Lensa, Teknisi, OPS, KPRO/BIMA, dan Work Order")
    set_run_font(r, 13.5, color=BLUE)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("Versi 1.0 | Snapshot sistem 24 Agustus 2026 | Internal")
    set_run_font(r, 9.5, italic=True, color=MUTED)

    if "01-dashboard" in images:
        add_figure(doc, images["01-dashboard"], "Tampilan utama Web Control Center SA Palangkaraya.", max_width=6.15)

    add_callout(doc, "Klasifikasi", "Dokumen internal. Screenshot memuat contoh data operasional dan identitas teknisi; jangan dibagikan ke pihak yang tidak berwenang.", "risk")

    doc.add_page_break()
    doc.add_heading("Tentang manual ini", level=1)
    add_body(doc, "Manual ini menjadi panduan operator, owner, approver, korlap, dan admin untuk membaca data, menggunakan kontrol halaman, menjalankan tindakan, serta melakukan pemeriksaan awal ketika terjadi masalah.")
    add_callout(doc, "Sumber visual", "Seluruh screenshot web diambil langsung dari produksi pada tanggal 24/08/2026. Nilai pada gambar adalah snapshot dan dapat berubah setelah sinkronisasi.", "info")

    doc.add_heading("Aturan penggunaan", level=2)
    add_bullets(doc, [
        "Periksa tanggal operasional sebelum membaca atau mengubah data.",
        "Gunakan preview sebelum tindakan yang mengirim Telegram atau mengubah status.",
        "Pertahankan data master yang valid; Tactical digunakan sebagai pembanding, bukan pengganti otomatis semua kolom.",
        "Untuk evidence, gunakan file asli dan simpan referensi, hash, metadata, serta status validasinya.",
        "Jika angka tidak konsisten, periksa definisi roster, waktu snapshot, filter aktif, dan Log Monitor.",
    ])

    doc.add_heading("Daftar isi", level=1)
    sections = [
        "A. Akses dan navigasi umum",
        "B. Tutorial seluruh menu web",
        "C. Alur kerja harian",
        "D. Telegram, reminder, laporan, dan evidence",
        "E. Troubleshooting dan kontrol kualitas data",
        "F. Referensi cepat status",
    ]
    add_bullets(doc, sections)

    doc.add_page_break()
    doc.add_heading("A. Akses dan navigasi umum", level=1)
    add_body(doc, "Alamat produksi: https://sa-palangkaraya.telkomakses-borneo.id/")
    doc.add_heading("Sebelum mulai", level=2)
    add_steps(doc, [
        "Buka alamat produksi dan login menggunakan akun operator yang berwenang.",
        "Periksa Tanggal Operasional pada sidebar.",
        "Periksa Clock/WIB serta waktu reload otomatis pada bagian atas.",
        "Pilih Refresh apabila membutuhkan snapshot terbaru tanpa menunggu auto refresh.",
        "Gunakan tanggal yang sama pada dashboard, detail teknisi, dan laporan agar hasil dapat dibandingkan.",
    ])
    add_callout(doc, "Status waktu", "Auto refresh memperbarui tampilan, tetapi tidak menjamin semua sumber eksternal sudah selesai sinkron. Selalu baca waktu snapshot BIMA, KPRO, WFM, atau Tactical.", "warn")

    doc.add_heading("Kelompok menu", level=2)
    table = doc.add_table(rows=1, cols=2)
    table.style = "Table Grid"
    set_table_geometry(table, [2700, 6660])
    headers = ["Kelompok", "Menu"]
    for i, value in enumerate(headers):
        cell = table.rows[0].cells[i]
        set_cell_shading(cell, LIGHT)
        r = cell.paragraphs[0].add_run(value)
        set_run_font(r, 9.5, bold=True, color=NAVY)
    rows = [
        ("Kehadiran dan master", "Dashboard, Master Data, Teknisi, Jadwal Kehadiran"),
        ("Administrasi", "OPS Panel, Approval Center, Surat Tugas"),
        ("Order dan performansi", "KPRO Analysis, BIMA+KPRO Report, Dashboard Performansi, FFG Garansi, WO Dispatch"),
        ("Kontrol sistem", "Command Center, Log Monitor, AI Center"),
    ]
    for left, right in rows:
        cells = table.add_row().cells
        for i, value in enumerate((left, right)):
            r = cells[i].paragraphs[0].add_run(value)
            set_run_font(r, 9.2, color=INK, bold=(i == 0))

    doc.add_heading("B. Tutorial seluruh menu web", level=1)
    add_body(doc, "Bab ini mengikuti urutan menu pada sidebar. Setiap bagian memuat fungsi, screenshot aktual, langkah penggunaan, dan perhatian operasional.")

    for index, menu in enumerate(MENU_SECTIONS, start=1):
        add_menu_section(doc, index, menu, images)

    doc.add_page_break()
    doc.add_heading("C. Alur kerja harian", level=1)
    doc.add_heading("1. Pemeriksaan pagi absensi", level=2)
    add_steps(doc, [
        "Buka Dashboard dan pastikan tanggal hari ini.",
        "Periksa jumlah Valid DB TACC dan teknisi aktif; pisahkan data yang belum mapping.",
        "Buka Daftar Teknisi untuk memeriksa siapa yang sudah terbaca dari bot atau Tactical.",
        "Sebelum jam 07:00 gunakan status MENUNGGU/BELUM ABSEN, bukan TIDAK HADIR final.",
        "Setelah batas waktu, jalankan Preview Reminder atau Laporan Belum Absen di Command Center.",
        "Verifikasi penerima dan isi pesan sebelum mengirim reminder.",
    ])

    doc.add_heading("2. Pemeriksaan briefing", level=2)
    add_steps(doc, [
        "Pastikan teknisi yang hadir menerima instruksi upload evidence briefing sebagai FILE asli.",
        "Periksa evidence sebelum batas 08:30 WIB.",
        "Tinjau metadata tanggal pengambilan, hash SHA-256, Telegram unique ID, dan indikator editor/AI.",
        "Jika tidak ikut briefing, pilih alasan dan isi catatan pada Dashboard.",
        "Setelah deadline, gunakan rekap per Real Job, SA, dan STO sebagai laporan owner.",
    ])

    doc.add_heading("3. Rekonsiliasi master dengan Tactical", level=2)
    add_steps(doc, [
        "Buka Master Data dan pilih status Perlu Validasi, Master Saja, atau Tactical Saja.",
        "Cocokkan orang berdasarkan NIK aktif terlebih dahulu, lalu nama dan atribut Tactical.",
        "Jika NIK berganti, migrasikan hanya kolom yang kosong pada NIK aktif dan pertahankan nilai valid yang sudah ada.",
        "Pindahkan relasi Telegram dan inventaris/alker hanya setelah identitas orang dipastikan sama.",
        "Nonaktifkan atau hapus master lama hanya setelah tidak ada referensi operasional yang masih diperlukan.",
    ])

    doc.add_heading("4. Assignment work order", level=2)
    add_steps(doc, [
        "Sinkronkan order dan terapkan filter antrean.",
        "Periksa SC Order, WONUM, SA, STO, Area mapping, booking, dan status akhir.",
        "Pilih teknisi yang sesuai STO, Real Job, dan ketersediaannya.",
        "Periksa Chat ID Telegram sebelum mengaktifkan pengiriman.",
        "Assign order, lalu pastikan status database dan pesan Telegram sama-sama berhasil.",
        "Jika Telegram gagal, perbaiki kontak tanpa membuat assignment duplikat.",
    ])

    doc.add_heading("5. OPS/BBM sampai selesai", level=2)
    add_steps(doc, [
        "Pastikan satu request ID dipakai dari pengajuan sampai selesai.",
        "Verifikasi keperluan, nominal, metode, teknisi, plat, dan odometer awal.",
        "Approve atau reject dari Approval Center.",
        "Setelah transaksi, cocokkan bukti transfer, odometer akhir, dan nota.",
        "Tutup request hanya jika seluruh evidence merujuk pada request yang sama.",
    ])

    doc.add_page_break()
    doc.add_heading("D. Telegram, reminder, laporan, dan evidence", level=1)
    add_body(doc, "Bagian ini memperlihatkan contoh pesan aktual yang dipakai bersama web. Format dapat diperbarui, tetapi identitas order, tanggal, sumber roster, dan status harus tetap dapat diaudit.")

    telegram_figures = [
        ("telegram-wo", "Contoh WO baru yang dikirim ke teknisi setelah assignment."),
        ("telegram-briefing-recap", "Contoh rekap briefing per Real Job dan wilayah."),
        ("telegram-belum-absen", "Contoh laporan teknisi yang belum absen beserta tag Telegram."),
        ("telegram-final-report", "Contoh laporan akhir absen untuk owner/grup."),
        ("telegram-tactical-login", "Contoh kendala login Tactical/captcha yang memerlukan respons pengguna."),
    ]
    for index, (key, caption) in enumerate(telegram_figures, start=1):
        if key in images:
            if index > 1:
                doc.add_page_break()
            add_figure(doc, images[key], f"Gambar T{index}. {caption}", max_width=5.5)

    doc.add_heading("Aturan reminder", level=2)
    add_bullets(doc, [
        "Reminder personal hanya untuk teknisi aktif pada Valid DB TACC yang belum terbaca hadir.",
        "Reminder berhenti pada hari yang sama setelah NIK terbaca hadir di Tactical/Lensa.",
        "Reminder briefing hanya dikirim kepada teknisi yang memenuhi aturan roster dan belum mempunyai evidence valid.",
        "Untuk uji format, kirim terlebih dahulu ke Telegram personal owner sebelum mengaktifkan tujuan grup.",
        "Gunakan preview dan label uji coba agar pesan tidak disalahartikan sebagai laporan final.",
    ])

    doc.add_heading("Penyimpanan evidence saat ini", level=2)
    evidence_table = doc.add_table(rows=1, cols=3)
    evidence_table.style = "Table Grid"
    set_table_geometry(evidence_table, [1900, 4100, 3360])
    for index, value in enumerate(("Jenis", "Folder file", "Referensi database")):
        cell = evidence_table.rows[0].cells[index]
        set_cell_shading(cell, LIGHT)
        r = cell.paragraphs[0].add_run(value)
        set_run_font(r, 9, bold=True, color=NAVY)
    evidence_rows = [
        ("Absen Lensa", "uploads/YYYYMMDD/", "bot_sa.attendance; bot_sa.attendance_files"),
        ("Briefing", "uploads/YYYYMMDD/", "bot_sa.briefing_attendance"),
        ("OPS/BBM", "uploads/ops/", "bot_sa.ops_requests"),
    ]
    for values in evidence_rows:
        cells = evidence_table.add_row().cells
        for index, value in enumerate(values):
            r = cells[index].paragraphs[0].add_run(value)
            set_run_font(r, 8.7, color=INK, bold=(index == 0))
    add_callout(doc, "Risiko penyimpanan", "Database menyimpan path/metadata, bukan binary file. Evidence penting sebaiknya mempunyai storage permanen di luar folder aplikasi serta pengecekan hash dan backup.", "risk")

    doc.add_heading("E. Troubleshooting dan kontrol kualitas data", level=1)
    troubleshooting = [
        ("Angka dashboard berbeda", "Bandingkan denominator Master Aktif dengan Valid DB TACC, tanggal, filter, dan waktu snapshot."),
        ("Status Tactical belum masuk", "Periksa sinkron Tactical, NIK aktif, waktu update, lalu Log Monitor."),
        ("Chat not found", "Periksa Chat ID/Telegram user ID teknisi. Pastikan teknisi pernah memulai chat dengan bot."),
        ("Data Area salah", "Periksa mapping master/ODC. Jangan gunakan PAMASUKA atau AREA angka sebagai hasil akhir."),
        ("BIMA+KPRO lambat", "Periksa waktu snapshot, status integration run, filter/limit, dan log KPRO/BIMA."),
        ("Evidence briefing ditolak", "Periksa bahwa file dikirim sebagai document asli, metadata hari H tersedia, hash belum pernah dipakai, dan upload sebelum 08:30."),
        ("Evidence tidak dapat dibuka", "Bandingkan path database dengan file fisik; identifikasi path Windows lama, path legacy, atau file server yang hilang."),
        ("Captcha Tactical berulang", "Gunakan captcha terbaru, hindari mengirim kode lama, dan periksa apakah sesi browser masih aktif."),
    ]
    table = doc.add_table(rows=1, cols=2)
    table.style = "Table Grid"
    set_table_geometry(table, [2700, 6660])
    for i, value in enumerate(("Gejala", "Pemeriksaan awal")):
        cell = table.rows[0].cells[i]
        set_cell_shading(cell, LIGHT)
        r = cell.paragraphs[0].add_run(value)
        set_run_font(r, 9.5, bold=True, color=NAVY)
    for symptom, check in troubleshooting:
        cells = table.add_row().cells
        r = cells[0].paragraphs[0].add_run(symptom)
        set_run_font(r, 9, bold=True, color=NAVY)
        r = cells[1].paragraphs[0].add_run(check)
        set_run_font(r, 9, color=INK)

    doc.add_heading("Checklist sebelum eskalasi", level=2)
    add_bullets(doc, [
        "Catat URL/menu dan tanggal aktif.",
        "Catat waktu kejadian dalam WIB.",
        "Simpan screenshot yang memperlihatkan pesan error dan konteksnya.",
        "Catat NIK, WONUM/request ID, dan status terakhir tanpa membagikan password atau token.",
        "Periksa Log Monitor dan waktu snapshot integrasi.",
        "Jelaskan hasil yang diharapkan dan hasil aktual.",
    ])

    doc.add_page_break()
    doc.add_heading("F. Referensi cepat status", level=1)
    status_rows = [
        ("MENUNGGU ABSEN", "Belum ada status, tetapi batas waktu belum lewat."),
        ("HADIR", "NIK terbaca hadir dari bot/Lensa atau Tactical."),
        ("TELAT", "Hadir setelah batas waktu yang berlaku."),
        ("BELUM UPLOAD BRIEFING", "Belum ada evidence briefing dan deadline belum lewat."),
        ("BRIEFING VALID", "Evidence lolos pemeriksaan metadata, tanggal, duplikasi, dan deadline."),
        ("EVIDENCE DITOLAK", "Evidence gagal satu atau lebih aturan validasi."),
        ("UNASSIGNED", "WO belum mempunyai teknisi."),
        ("ASSIGNED", "WO sudah ditugaskan, belum diterima teknisi."),
        ("ACCEPTED / OTW / ON SITE", "Tahap penerimaan dan perjalanan menuju lokasi."),
        ("IN PROGRESS", "Pekerjaan sedang berjalan."),
        ("KENDALA", "Pekerjaan memerlukan penanganan atau eskalasi."),
        ("DONE AHR / PS", "Tahap selesai teknisi dan/atau selesai sistem."),
    ]
    table = doc.add_table(rows=1, cols=2)
    table.style = "Table Grid"
    set_table_geometry(table, [3000, 6360])
    for i, value in enumerate(("Status", "Makna operasional")):
        cell = table.rows[0].cells[i]
        set_cell_shading(cell, LIGHT)
        r = cell.paragraphs[0].add_run(value)
        set_run_font(r, 9.5, bold=True, color=NAVY)
    for status, meaning in status_rows:
        cells = table.add_row().cells
        r = cells[0].paragraphs[0].add_run(status)
        set_run_font(r, 8.8, bold=True, color=BLUE)
        r = cells[1].paragraphs[0].add_run(meaning)
        set_run_font(r, 8.8, color=INK)

    add_callout(doc, "Penutup", "Manual ini menjelaskan sistem pada snapshot 24/08/2026. Setiap perubahan alur, nama kolom, sumber data, atau jadwal reminder harus diikuti pembaruan versi manual.", "info")
    return doc


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    images = prepare_images()
    required = {f"{index:02d}-{slug}" for index, slug in enumerate([
        "dashboard", "master-data", "teknisi", "jadwal-kehadiran", "ops-panel",
        "approval-center", "surat-tugas", "kpro-analysis", "bima-kpro-report",
        "dashboard-performansi", "ffg-garansi", "wo-dispatch", "command-center",
        "log-monitor", "ai-center",
    ], start=1)}
    missing = sorted(required - set(images))
    if missing:
        raise FileNotFoundError(f"Screenshot web belum lengkap: {', '.join(missing)}")
    doc = build_document(images)
    doc.save(DOCX_PATH)
    print(DOCX_PATH)


if __name__ == "__main__":
    main()
