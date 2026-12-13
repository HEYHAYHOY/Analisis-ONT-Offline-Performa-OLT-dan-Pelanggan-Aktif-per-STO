import io
import re
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st

# ==============================================================================
# KONFIGURASI HALAMAN & SISTEM VISUAL (Bagian 10 Kerangka)
# ==============================================================================
st.set_page_config(
    page_title="Dashboard Analisis GPON",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Sumber Data Google Sheets
# Boleh isi dengan URL lengkap Google Sheets ATAU cukup Spreadsheet ID-nya saja
# Pastikan akses berbagi: Anyone with the link (Viewer)
GSHEET_SOURCE = "1TU5Th-Rif7xtCToO_qMV9V6ZJoFlzQq5"

# Palet 6 Warna Baku (Bagian 10.1)
NAVY = "#1F4E79"       # Judul, header tabel, panel utama
BLUE = "#2E75B6"       # Grafik netral, batang data
RED = "#C00000"        # Di atas batas, kritis, pengurang, bukan kandidat
GREEN = "#1E6B35"      # Dapat dihemat, kondisi baik, p-bar
GRAY = "#A6A6A6"       # Tidak dapat dihemat, netral
YELLOW_BG = "#FFF2CC"  # Panel filter dan catatan

POLA_SN = r"^[A-Z]{4}[0-9A-Z]{8}$"
PREMIUM = {"HG6245N", "AN5261-GPON", "HG6145F1HGU"}
STANDARD = {"HG6145D2", "HG6145E", "HG6145F", "HG6145F1", "HG3141F"}
KOLOM_WAJIB = {
    "DISTRICT",
    "STO",
    "NE Name",
    "ONU Type",
    "ONU Physical Address",
    "ONU Online Status",
    "ONU Last Offline Duration",
    "ONU Last Off-line Cause",
}

# CSS untuk tipografi, tinggi KPI seragam, kotak filter kuning muda, dan catatan kaki
st.markdown(
    f"""
    <style>
        .page-title {{
            font-size: 24px;
            font-weight: 700;
            color: {NAVY};
            margin-bottom: 2px;
        }}
        .page-subtitle {{
            font-size: 13px;
            color: #595959;
            margin-bottom: 14px;
        }}
        .panel-title {{
            font-size: 15px;
            font-weight: 700;
            color: #333333;
            margin-top: 6px;
            margin-bottom: 6px;
        }}
        .kpi-card {{
            background-color: #F8F9FA;
            border: 1px solid #E0E4E8;
            border-top: 4px solid {NAVY};
            border-radius: 6px;
            padding: 12px 14px;
            height: 112px;
            display: flex;
            flex-direction: column;
            justify-content: center;
        }}
        .kpi-card.red {{ border-top-color: {RED}; }}
        .kpi-card.green {{ border-top-color: {GREEN}; }}
        .kpi-card.gray {{ border-top-color: {GRAY}; }}
        .kpi-value {{
            font-size: 26px;
            font-weight: 700;
            color: {NAVY};
            line-height: 1.15;
        }}
        .kpi-card.red .kpi-value {{ color: {RED}; }}
        .kpi-card.green .kpi-value {{ color: {GREEN}; }}
        .kpi-label {{
            font-size: 12px;
            font-weight: 600;
            color: #4A4A4A;
            margin-top: 4px;
        }}
        .kpi-sub {{
            font-size: 11px;
            color: #777777;
            margin-top: 2px;
        }}
        .filter-banner {{
            background-color: {YELLOW_BG};
            border: 1px solid #E6D28B;
            border-radius: 6px;
            padding: 8px 14px;
            font-size: 12.5px;
            color: #4A3B00;
            margin-bottom: 12px;
        }}
        .footnote {{
            background-color: {YELLOW_BG};
            border-left: 4px solid {NAVY};
            padding: 8px 12px;
            font-size: 12px;
            font-style: italic;
            color: #444444;
            margin-top: 16px;
            border-radius: 0 4px 4px 0;
        }}
    </style>
    """,
    unsafe_allow_html=True,
)


# ==============================================================================
# FUNGSI BANTU, FORMAT INDONESIA, & KONEKSI GOOGLE SHEETS
# ==============================================================================
def ekstrak_gsheet_id(source: str) -> str:
    """Ambil ID dari URL Google Sheets/Drive, atau kembalikan langsung jika sudah berupa ID."""
    source = source.strip()
    m = re.search(r"/d/([a-zA-Z0-9-_]+)", source)
    return m.group(1) if m else source


def parse_durasi(nilai):
    if not isinstance(nilai, str):
        return np.nan
    pola = r"^(?:(\d+)Day)?(?:(\d+)Hour)?(?:(\d+)Min)?(?:(\d+)Sec)?$"
    m = re.match(pola, nilai.strip())
    if not m or not any(m.groups()):
        return np.nan
    hari, jam, menit, detik = [int(x) if x else 0 for x in m.groups()]
    return hari + jam / 24 + menit / 1440 + detik / 86400


def klasifikasi_paket(tipe):
    if tipe in PREMIUM:
        return "Premium"
    if tipe in STANDARD:
        return "Standard"
    return "Basic"


def durasi_bucket(hari):
    if pd.isna(hari):
        return "Tidak diketahui"
    if hari < 7:
        return "1. <7 hari"
    if hari < 30:
        return "2. 7-30"
    if hari < 90:
        return "3. 30-90"
    if hari < 180:
        return "4. 90-180"
    return "5. >180"


def fmt_int(nilai):
    return f"{int(round(nilai)):,}".replace(",", ".")


def fmt_dec(nilai, desimal=1):
    return f"{nilai:,.{desimal}f}".replace(",", "@").replace(".", ",").replace("@", ".")


def rupiah(nilai, desimal=0):
    """Format Rupiah Indonesia tanpa spasi setelah Rp (Bagian 10.2)."""
    tanda = "-" if nilai < 0 else ""
    abs_val = abs(nilai)
    if desimal:
        return f"{tanda}Rp{fmt_dec(abs_val, desimal)}"
    return f"{tanda}Rp{fmt_int(abs_val)}"


def rupiah_jt(nilai):
    """Format ringkas jutaan untuk KPI card (mis. Rp15,68 jt)."""
    if abs(nilai) >= 1_000_000:
        return f"Rp{fmt_dec(nilai / 1_000_000, 2)} jt"
    return rupiah(nilai)


def persen(nilai, desimal=2):
    return f"{fmt_dec(nilai, desimal)}%"


def render_kpi(col, value, label, sub="", accent=""):
    col.markdown(
        f"""
        <div class="kpi-card {accent}">
            <div class="kpi-value">{value}</div>
            <div class="kpi-label">{label}</div>
            <div class="kpi-sub">{sub}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


@st.cache_data(ttl=60)
def ambil_workbook_gsheet(gsheet_id: str) -> bytes:
    """
    Unduh seluruh tab Google Sheets sebagai workbook Excel (.xlsx) agar daftar
    nama sheet selalu dinamis. Otomatis fallback ke Drive download jika file
    masih berupa .xlsx unggahan.
    """
    urls = [
        f"https://docs.google.com/spreadsheets/d/{gsheet_id}/export?format=xlsx",
        f"https://drive.google.com/uc?export=download&id={gsheet_id}",
    ]
    last_err = None
    for url in urls:
        try:
            resp = requests.get(url, timeout=30)
            if resp.status_code == 200 and resp.content.startswith(b"PK"):
                return resp.content
        except Exception as e:
            last_err = e

    raise ValueError(
        "Gagal mengunduh Google Sheets sebagai workbook. Pastikan ID/URL benar dan "
        "akses berbagi sudah diatur ke 'Anyone with the link (Viewer)'."
        + (f" Detail: {last_err}" if last_err else "")
    )


@st.cache_data(ttl=60)
def get_sheet_names(file_bytes: bytes) -> list[str]:
    return pd.ExcelFile(io.BytesIO(file_bytes), engine="openpyxl").sheet_names


@st.cache_data(ttl=60)
def muat_sheet(file_bytes: bytes, sheet: str) -> pd.DataFrame:
    df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=sheet, dtype=str, engine="openpyxl")
    return df.loc[:, [c for c in df.columns if not str(c).startswith("Unnamed")]]


def bersihkan(df: pd.DataFrame) -> pd.DataFrame:
    kurang = KOLOM_WAJIB - set(df.columns)
    if kurang:
        raise KeyError(f"Kolom wajib tidak ditemukan pada sheet ini: {', '.join(sorted(kurang))}")

    d = df.copy()
    d["sn"] = d["ONU Physical Address"].astype(str).str.strip().str.upper()
    d["sn_valid"] = d["sn"].str.match(POLA_SN)
    d["durasi_hari"] = d["ONU Last Offline Duration"].map(parse_durasi)
    d["durasi_bucket"] = d["durasi_hari"].map(durasi_bucket)
    d["status"] = d["ONU Online Status"].astype(str).str.strip()
    d["penyebab"] = (
        d["ONU Last Off-line Cause"].fillna("Tidak tercatat").astype(str).str.strip()
    )
    d.loc[d["penyebab"].isin(["nan", "None", ""]), "penyebab"] = "Tidak tercatat"
    d["district"] = (
        d["DISTRICT"].astype(str).str.replace("DISTRICT ", "", regex=False).str.strip()
    )
    d["paket"] = d["ONU Type"].map(klasifikasi_paket)
    d["bisa_ditarik"] = np.where(d["penyebab"] == "Power off", "Ya", "Tidak")
    return d


# ==============================================================================
# MUAT SUMBER DATA OTOMATIS DARI GOOGLE SHEETS
# ==============================================================================
gsheet_id = ekstrak_gsheet_id(GSHEET_SOURCE)

with st.sidebar:
    if st.button("🔄 Refresh Data dari Google Sheets", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

try:
    sumber_data = ambil_workbook_gsheet(gsheet_id)
    semua_sheet = get_sheet_names(sumber_data)
except Exception as e:
    st.error(f"Gagal mengambil data dari Google Sheets: {e}")
    st.stop()

# ==============================================================================
# SIDEBAR: PARAMETER ASUMSI BIAYA & AMBANG (Opsional / Advanced)
# ==============================================================================
with st.sidebar:
    st.header("⚙️ Parameter Model (P0)")

    if not semua_sheet:
        st.error("Google Sheets tidak memiliki tab/sheet yang dapat dibaca.")
        st.stop()

    # Sinkronkan pilihan sheet jika ada tab baru/dihapus/diubah namanya di Google Sheets
    if "f_sheets" not in st.session_state:
        st.session_state.f_sheets = [semua_sheet[-1]]
    else:
        valid_sel = [s for s in st.session_state.f_sheets if s in semua_sheet]
        st.session_state.f_sheets = valid_sel if valid_sel else [semua_sheet[-1]]

    pilih_semua = st.checkbox("Gunakan semua sheet otomatis", value=False)

    if pilih_semua:
        sheets_terpilih = semua_sheet
        st.caption(f"Sheet aktif ({len(sheets_terpilih)}): {', '.join(sheets_terpilih)}")
    else:
        sheets_terpilih = st.multiselect(
            "Pilih Sheet",
            options=semua_sheet,
            key="f_sheets",
            placeholder="Pilih minimal 1 sheet",
        )

    if not sheets_terpilih:
        st.warning("Pilih minimal 1 sheet untuk menampilkan dashboard.")
        st.stop()

    ambang_hari = st.number_input("Ambang Offline (Hari)", min_value=1, max_value=365, value=90, step=1)

    st.divider()
    st.subheader("Asumsi Biaya Dasar (Rp/ONT/Bln)")
    c_maint = st.number_input("Pemeliharaan Jaringan (Tetap)", value=20_000, step=1_000)
    c_lic = st.number_input("Lisensi & Monitoring NMS (Hemat)", value=5_000, step=1_000)
    c_dep = st.number_input("Penyusutan Perangkat (Tetap)", value=30_000, step=1_000)
    c_field = st.number_input("Operasional Lapangan (Hemat)", value=15_000, step=1_000)
    c_traf = st.number_input("Trafik / Bandwidth (Sudah Nol)", value=45_000, step=1_000)

    st.divider()
    st.subheader("Asumsi Pemulihan Aset")
    nilai_perangkat = st.number_input("Nilai Perangkat / Unit (Rp)", value=750_000, step=50_000)
    biaya_tarik = st.number_input("Biaya / Kunjungan Tarik (Rp)", value=150_000, step=10_000)
    unit_per_kunjungan = st.number_input("Unit / Kunjungan", min_value=1, value=3, step=1)

# Turunan parameter biaya (WAJIB didefinisikan sebelum tab biaya & rincian)
c_relevan = c_maint + c_lic + c_dep + c_field
c_dapat_dasar = c_lic + c_field
c_tetap = c_maint + c_dep

# ==============================================================================
# PENGOLAHAN DATA DASAR (POPULASI PENUH SEBELUM FILTER GLOBAL)
# ==============================================================================
daftar_bersih = []
sheet_dilewati = []
for sh in sheets_terpilih:
    df_mentah_sh = muat_sheet(sumber_data, sh)
    try:
        df_kotor_sh = bersihkan(df_mentah_sh)
    except KeyError as err:
        sheet_dilewati.append(f"{sh} ({err})")
        continue
    df_bersih_sh = df_kotor_sh[df_kotor_sh["sn_valid"]].drop_duplicates("sn").copy()
    df_bersih_sh["sheet"] = sh
    daftar_bersih.append(df_bersih_sh)

if sheet_dilewati:
    st.warning("Beberapa sheet dilewati karena format kolom tidak sesuai data NMS: " + " | ".join(sheet_dilewati))

if not daftar_bersih:
    st.error("Tidak ada sheet valid yang dapat diproses. Pilih sheet yang berisi data NMS GPON.")
    st.stop()

bersih_all = pd.concat(daftar_bersih, ignore_index=True)
off_all = bersih_all[bersih_all["status"] == "Offline"].copy()
G_all = bersih_all[(bersih_all["status"] == "Offline") & (bersih_all["durasi_hari"] > ambang_hari)].copy()

# Baseline Totals (untuk pecahan KPI saat filter aktif - Bagian 9.1)
BASE_TOT = len(bersih_all)
BASE_AKTIF = int((bersih_all["status"] == "On-line").sum())
BASE_OFF = len(off_all)
BASE_N = len(G_all)
BASE_OLT_TOTAL = bersih_all["NE Name"].nunique()
BASE_STO_TOTAL = bersih_all["STO"].nunique()

# Hitung P-Chart & Kelas Performa di level populasi (agar batas kendali SPC konsisten)
olt_all = bersih_all.groupby("NE Name").agg(
    district=("district", "first"),
    STO=("STO", "first"),
    total_sn=("sn", "size"),
    aktif=("status", lambda x: (x == "On-line").sum()),
)
olt_all["offline"] = olt_all["total_sn"] - olt_all["aktif"]
olt_all["pct_aktif"] = olt_all["aktif"] / olt_all["total_sn"] * 100
olt_all["pct_offline"] = olt_all["offline"] / olt_all["total_sn"] * 100
olt_all["gt90"] = G_all.groupby("NE Name").size().reindex(olt_all.index).fillna(0).astype(int)
olt_all["pct_gt90"] = olt_all["gt90"] / olt_all["total_sn"] * 100
olt_all["skor_masalah"] = (0.6 * olt_all["pct_offline"] + 0.4 * olt_all["pct_gt90"]).round(2)

p_bar_all = olt_all["offline"].sum() / olt_all["total_sn"].sum() if olt_all["total_sn"].sum() else 0
olt_all["ucl"] = (p_bar_all + 3 * np.sqrt(p_bar_all * (1 - p_bar_all) / olt_all["total_sn"])) * 100
olt_all["lcl"] = (p_bar_all - 3 * np.sqrt(p_bar_all * (1 - p_bar_all) / olt_all["total_sn"])).clip(lower=0) * 100
olt_all["menyimpang"] = np.select(
    [olt_all["pct_offline"] > olt_all["ucl"], olt_all["pct_offline"] < olt_all["lcl"]],
    ["Di atas UCL", "Di bawah LCL"],
    default="Dalam kendali",
)
olt_all["kelas_performa"] = np.select(
    [olt_all["pct_offline"] > 60, olt_all["pct_offline"] > 45],
    ["Kritis", "Waspada"],
    default="Normal",
)
olt_all = olt_all.reset_index()

# Hitung STO & Prioritas di level populasi
sto_all = bersih_all.groupby("STO").agg(
    district=("district", "first"),
    total_sn=("sn", "size"),
    aktif=("status", lambda x: (x == "On-line").sum()),
)
sto_all["offline"] = sto_all["total_sn"] - sto_all["aktif"]
sto_all["pct_aktif"] = sto_all["aktif"] / sto_all["total_sn"] * 100
sto_all["gt90"] = G_all.groupby("STO").size().reindex(sto_all.index).fillna(0).astype(int)
med_aktif_all = sto_all["pct_aktif"].median() if len(sto_all) else 0.0
med_gt90_all = sto_all["gt90"].median() if len(sto_all) else 0.0
sto_all["prioritas"] = np.select(
    [(sto_all["pct_aktif"] < med_aktif_all) & (sto_all["gt90"] > med_gt90_all), (sto_all["gt90"] > med_gt90_all)],
    ["Tinggi", "Sedang"],
    default="Normal",
)
sto_all = sto_all.reset_index()


# ==============================================================================
# FILTER GLOBAL BERTINGKAT (Bagian 9 & 10.3: Baris kedua sebelum panel apa pun)
# ==============================================================================
all_districts = sorted(bersih_all["district"].dropna().unique().tolist())
all_penyebab = ["Power off", "Link loss", "Tidak tercatat"]
max_dur_data = (
    int(np.ceil(off_all["durasi_hari"].max()))
    if len(off_all) and off_all["durasi_hari"].notna().any()
    else 250
)
slider_max = max(250, max_dur_data)

# Inisialisasi & sanitasi Session State (aman saat ganti sheet)
if "f_district" not in st.session_state:
    st.session_state.f_district = []
else:
    st.session_state.f_district = [d for d in st.session_state.f_district if d in all_districts]

if "f_sto" not in st.session_state:
    st.session_state.f_sto = []
if "f_olt" not in st.session_state:
    st.session_state.f_olt = []
if "f_penyebab" not in st.session_state:
    st.session_state.f_penyebab = all_penyebab.copy()
if "f_tarik" not in st.session_state:
    st.session_state.f_tarik = "Semua"
if "f_durasi" not in st.session_state:
    st.session_state.f_durasi = (0, slider_max)
if "f_dur_min" not in st.session_state:
    st.session_state.f_dur_min = 0
if "f_dur_max" not in st.session_state:
    st.session_state.f_dur_max = slider_max

# Clamp batas durasi agar tidak error bila slider_max berubah saat ganti sheet
st.session_state.f_dur_min = min(max(0, st.session_state.f_dur_min), slider_max)
st.session_state.f_dur_max = min(max(st.session_state.f_dur_min, st.session_state.f_dur_max), slider_max)
st.session_state.f_durasi = (st.session_state.f_dur_min, st.session_state.f_dur_max)


def sync_durasi_dari_slider():
    st.session_state.f_dur_min = st.session_state.f_durasi[0]
    st.session_state.f_dur_max = st.session_state.f_durasi[1]


def sync_durasi_dari_input():
    lo = st.session_state.f_dur_min
    hi = st.session_state.f_dur_max
    if lo > hi:
        lo, hi = hi, lo
        st.session_state.f_dur_min = lo
        st.session_state.f_dur_max = hi
    st.session_state.f_durasi = (lo, hi)


def reset_global_filters():
    st.session_state.f_district = []
    st.session_state.f_sto = []
    st.session_state.f_olt = []
    st.session_state.f_penyebab = all_penyebab.copy()
    st.session_state.f_tarik = "Semua"
    st.session_state.f_durasi = (0, slider_max)
    st.session_state.f_dur_min = 0
    st.session_state.f_dur_max = slider_max


# Header Utama Aplikasi
sheet_aktif_lbl = ", ".join(sheets_terpilih)
st.markdown(
    f'<div class="page-title">📡 Dashboard Analisis Jaringan Akses GPON</div>'
    f'<div class="page-subtitle">Sheet aktif: <b>{sheet_aktif_lbl}</b> &bull; '
    f'Analisis ONT Offline >{ambang_hari} Hari, Performa OLT, dan Pelanggan Aktif per STO untuk Penghematan Biaya Operasional</div>',
    unsafe_allow_html=True,
)

# Panel Filter Global (Bertingkat: District -> STO -> OLT)
with st.container(border=True):
    fc1, fc2, fc3, fc4, fc5, fc6, fc7 = st.columns([1.2, 1.3, 1.4, 1.4, 0.9, 1.3, 0.8])

    with fc1:
        sel_district = st.multiselect(
            "District", options=all_districts, key="f_district", placeholder=f"Semua ({len(all_districts)})"
        )

    # Saling mengunci: STO berdasarkan District terpilih
    df_for_sto = bersih_all[bersih_all["district"].isin(sel_district)] if sel_district else bersih_all
    avail_sto = sorted(df_for_sto["STO"].dropna().unique().tolist())
    st.session_state.f_sto = [s for s in st.session_state.f_sto if s in avail_sto]

    with fc2:
        sel_sto = st.multiselect(
            "STO", options=avail_sto, key="f_sto", placeholder=f"Semua ({len(avail_sto)})"
        )

    # Saling mengunci: OLT berdasarkan STO/District terpilih
    df_for_olt = df_for_sto[df_for_sto["STO"].isin(sel_sto)] if sel_sto else df_for_sto
    avail_olt = sorted(df_for_olt["NE Name"].dropna().unique().tolist())
    st.session_state.f_olt = [o for o in st.session_state.f_olt if o in avail_olt]

    with fc3:
        sel_olt = st.multiselect(
            "OLT", options=avail_olt, key="f_olt", placeholder=f"Semua ({len(avail_olt)})"
        )

    with fc4:
        sel_penyebab = st.multiselect(
            "Penyebab Offline", options=all_penyebab, key="f_penyebab", placeholder="Pilih penyebab"
        )

    with fc5:
        sel_tarik = st.selectbox("Dapat Ditarik", ["Semua", "Ya", "Tidak"], key="f_tarik")

    with fc6:
        st.markdown(
            "<div style='font-size:14px; margin-bottom:4px;'>Rentang Durasi (hari)</div>",
            unsafe_allow_html=True,
        )
        d_min_col, d_slider_col, d_max_col = st.columns([1, 2.2, 1], vertical_alignment="center")

        with d_min_col:
            st.number_input(
                "Min",
                min_value=0,
                max_value=slider_max,
                step=1,
                key="f_dur_min",
                on_change=sync_durasi_dari_input,
                label_visibility="collapsed",
            )
        with d_slider_col:
            sel_durasi = st.slider(
                "Rentang Durasi (hari)",
                min_value=0,
                max_value=slider_max,
                key="f_durasi",
                on_change=sync_durasi_dari_slider,
                label_visibility="collapsed",
            )
        with d_max_col:
            st.number_input(
                "Max",
                min_value=0,
                max_value=slider_max,
                step=1,
                key="f_dur_max",
                on_change=sync_durasi_dari_input,
                label_visibility="collapsed",
            )

    with fc7:
        st.markdown("<div style='height: 27px;'></div>", unsafe_allow_html=True)
        st.button("↺ Reset", on_click=reset_global_filters, use_container_width=True, help="Setel ulang semua filter global")

# Deteksi status filter aktif (Bagian 9.1)
active_filters_desc = []
if sel_district:
    active_filters_desc.append(f"District: {', '.join(sel_district)}")
if sel_sto:
    active_filters_desc.append(f"STO: {', '.join(sel_sto[:3])}{'...' if len(sel_sto) > 3 else ''}")
if sel_olt:
    active_filters_desc.append(f"OLT: {', '.join(sel_olt[:2])}{'...' if len(sel_olt) > 2 else ''}")
if set(sel_penyebab) != set(all_penyebab):
    active_filters_desc.append(f"Penyebab: {', '.join(sel_penyebab) if sel_penyebab else 'Kosong'}")
if sel_tarik != "Semua":
    active_filters_desc.append(f"Dapat ditarik: {sel_tarik}")
if sel_durasi != (0, slider_max):
    active_filters_desc.append(f"Durasi: {sel_durasi[0]}–{sel_durasi[1]} hari")

is_filtered = len(active_filters_desc) > 0
if is_filtered:
    st.markdown(
        f'<div class="filter-banner">🔎 <b>Filter Global Aktif:</b> {" | ".join(active_filters_desc)} '
        f'&nbsp;&bull;&nbsp; <i>Angka KPI menampilkan perbandingan terhadap populasi penuh.</i></div>',
        unsafe_allow_html=True,
    )

# ==============================================================================
# TERAPKAN FILTER GLOBAL KE SEMUA DATASET
# ==============================================================================
# 1. Filter Lokasi berlaku untuk seluruh populasi (On-line & Offline)
bersih_f = bersih_all.copy()
if sel_district:
    bersih_f = bersih_f[bersih_f["district"].isin(sel_district)]
if sel_sto:
    bersih_f = bersih_f[bersih_f["STO"].isin(sel_sto)]
if sel_olt:
    bersih_f = bersih_f[bersih_f["NE Name"].isin(sel_olt)]

# 2. Filter Offline (Penyebab, Dapat ditarik, Durasi) berlaku ke off_f dan G_f
off_f = bersih_f[bersih_f["status"] == "Offline"].copy()
off_f = off_f[off_f["penyebab"].isin(sel_penyebab)]
if sel_tarik != "Semua":
    off_f = off_f[off_f["bisa_ditarik"] == sel_tarik]
if sel_durasi != (0, slider_max):
    off_f = off_f[(off_f["durasi_hari"] >= sel_durasi[0]) & (off_f["durasi_hari"] <= sel_durasi[1])]

G_f = off_f[off_f["durasi_hari"] > ambang_hari].copy()

# 3. Filter tabel OLT & STO sesuai lokasi terpilih
olt_f = olt_all.copy()
if sel_district:
    olt_f = olt_f[olt_f["district"].isin(sel_district)]
if sel_sto:
    olt_f = olt_f[olt_f["STO"].isin(sel_sto)]
if sel_olt:
    olt_f = olt_f[olt_f["NE Name"].isin(sel_olt)]

sto_f = sto_all.copy()
if sel_district:
    sto_f = sto_f[sto_f["district"].isin(sel_district)]
if sel_sto:
    sto_f = sto_f[sto_f["STO"].isin(sel_sto)]

# Metrik Tersaring
TOT = len(bersih_f)
AKTIF = int((bersih_f["status"] == "On-line").sum())
OFF_LOC = int((bersih_f["status"] == "Offline").sum())
N = len(G_f)
OLT_IMPACTED = G_f["NE Name"].nunique()
STO_IMPACTED = G_f["STO"].nunique()

# ==============================================================================
# NAVIGASI 5 HALAMAN (Bagian 2 Kerangka)
# ==============================================================================
tab1, tab2, tab3, tab4, tab5 = st.tabs(
    [
        "Ringkasan",
        "Performa OLT",
        "Wilayah & STO",
        "Penghematan Biaya",
        "Rincian ONT",
    ]
)

# ==============================================================================
# HALAMAN 1: RINGKASAN EKSEKUTIF (PB-1)
# ==============================================================================
with tab1:
    st.markdown(
        f'<div class="panel-title" style="color:{NAVY}; font-size:18px;">'
        f'Ringkasan ONT Offline >{ambang_hari} Hari</div>',
        unsafe_allow_html=True,
    )

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    val_kpi1 = f"{fmt_int(N)} / {fmt_int(BASE_N)}" if is_filtered else fmt_int(N)
    pct_tot = (N / TOT * 100) if TOT else 0.0
    pct_off = (N / OFF_LOC * 100) if OFF_LOC else 0.0
    med_dur = G_f["durasi_hari"].median() if N else 0.0

    render_kpi(k1, val_kpi1, f"ONT >{ambang_hari} hari", "Satuan: ONT", "red")
    render_kpi(k2, persen(pct_tot, 2), "dari total SN", f"Basis: {fmt_int(TOT)} SN")
    render_kpi(k3, persen(pct_off, 2), "dari yang offline", f"Total offline: {fmt_int(OFF_LOC)}")
    render_kpi(k4, f"{fmt_dec(med_dur, 1)} hari", "median durasi", "Bukan rata-rata")
    render_kpi(k5, f"{OLT_IMPACTED}", "OLT terdampak", f"Total OLT: {BASE_OLT_TOTAL}")
    render_kpi(k6, f"{STO_IMPACTED}", "STO terdampak", f"Total STO: {BASE_STO_TOTAL}")

    st.markdown("<div style='height:16px;'></div>", unsafe_allow_html=True)

    c1a, c1b = st.columns(2)

    with c1a:
        RENTANG = [(0, 7), (7, 30), (30, 90), (90, 180), (180, 365), (365, 999999)]
        LABEL = ["<7 hari", "7-30 hari", "30-90 hari", "90-180 hari", "180-365 hari", ">365 hari"]
        rows_dur = []
        for (lo, hi), lab in zip(RENTANG, LABEL):
            cnt = int(((off_f["durasi_hari"] >= lo) & (off_f["durasi_hari"] < hi)).sum())
            is_cand = lo >= ambang_hari
            rows_dur.append(
                {
                    "Rentang": lab,
                    "Jumlah SN": cnt,
                    "Status": f"Kandidat pembersihan (>{ambang_hari} hari)" if is_cand else "Dipertahankan (bukan kandidat)",
                }
            )
        df_dur = pd.DataFrame(rows_dur)

        fig_dur = px.bar(
            df_dur,
            x="Jumlah SN",
            y="Rentang",
            orientation="h",
            color="Status",
            text="Jumlah SN",
            color_discrete_map={
                "Dipertahankan (bukan kandidat)": RED,
                f"Kandidat pembersihan (>{ambang_hari} hari)": BLUE,
            },
            title="Sebaran Durasi Offline (6 Rentang)",
        )
        fig_dur.add_hline(
            y=2.5,
            line_dash="dash",
            line_color=NAVY,
            line_width=1.5,
            annotation_text=f"Batas {ambang_hari} hari",
            annotation_position="top right",
        )
        fig_dur.update_yaxes(autorange="reversed", title="")
        fig_dur.update_traces(texttemplate="%{text:,}", textposition="outside")
        fig_dur.update_layout(
            legend=dict(orientation="h", y=-0.22, title=""),
            margin=dict(t=45, b=50, r=40),
            xaxis_title="Jumlah SN",
        )
        st.plotly_chart(fig_dur, use_container_width=True)

    with c1b:
        urut_olt_f = G_f.groupby("NE Name").size().sort_values(ascending=False)
        top30 = urut_olt_f.head(30)
        total_g_f = urut_olt_f.sum()
        kum_top30 = (np.cumsum(top30.values) / total_g_f * 100) if total_g_f else np.zeros(len(top30))

        fig_pareto = make_subplots(specs=[[{"secondary_y": True}]])
        fig_pareto.add_trace(
            go.Bar(x=top30.index, y=top30.values, name=f"ONT >{ambang_hari} hari", marker_color=BLUE),
            secondary_y=False,
        )
        fig_pareto.add_trace(
            go.Scatter(
                x=top30.index,
                y=kum_top30,
                name="Kumulatif (%)",
                mode="lines+markers",
                line=dict(color=RED, width=2),
                marker=dict(size=4),
            ),
            secondary_y=True,
        )
        fig_pareto.add_hline(
            y=80,
            line_dash="dash",
            line_color=GRAY,
            secondary_y=True,
            annotation_text="Target 80%",
            annotation_position="bottom right",
        )
        fig_pareto.update_layout(
            title=f"Konsentrasi Pareto ONT >{ambang_hari} Hari (Top 30 OLT)",
            xaxis=dict(showticklabels=False, title="Top 30 OLT (diurutkan terbanyak)"),
            yaxis=dict(title=f"Jumlah ONT >{ambang_hari} hari"),
            yaxis2=dict(title="Kumulatif (%)", range=[0, 105]),
            legend=dict(orientation="h", y=-0.22),
            margin=dict(t=45, b=50),
        )
        st.plotly_chart(fig_pareto, use_container_width=True)

    off_le_ambang = max(0, OFF_LOC - N)
    df_komp = pd.DataFrame(
        [
            {"Kategori": "On-line (Aktif)", "Jumlah": AKTIF, "Warna": GREEN},
            {"Kategori": f"Offline <={ambang_hari} hari", "Jumlah": off_le_ambang, "Warna": GRAY},
            {"Kategori": f"Offline >{ambang_hari} hari", "Jumlah": N, "Warna": RED},
        ]
    )
    df_komp["Porsi"] = (df_komp["Jumlah"] / TOT * 100).round(2) if TOT else 0
    df_komp["Label"] = df_komp.apply(lambda r: f"{fmt_int(r['Jumlah'])} ({persen(r['Porsi'], 2)})", axis=1)

    fig_komp = px.bar(
        df_komp,
        x="Jumlah",
        y=["Populasi"] * 3,
        color="Kategori",
        orientation="h",
        text="Label",
        color_discrete_map={
            "On-line (Aktif)": GREEN,
            f"Offline <={ambang_hari} hari": GRAY,
            f"Offline >{ambang_hari} hari": RED,
        },
        title=f"Komposisi Populasi ({fmt_int(AKTIF)} aktif / {fmt_int(off_le_ambang)} offline <={ambang_hari}h / {fmt_int(N)} >{ambang_hari}h)",
    )
    fig_komp.update_layout(
        height=175,
        barmode="stack",
        yaxis=dict(showticklabels=False, title=""),
        xaxis=dict(title="Jumlah SN"),
        legend=dict(orientation="h", y=-0.45, title=""),
        margin=dict(t=40, b=45, l=10, r=10),
    )
    st.plotly_chart(fig_komp, use_container_width=True)

    st.markdown(
        '<div class="footnote">📌 <b>Catatan Batasan:</b> Durasi dihitung saat query, bukan dilacak harian. '
        'Mayoritas ONT offline (&lt;7 hari) merupakan gangguan baru dan tidak boleh ikut dibersihkan.</div>',
        unsafe_allow_html=True,
    )

# ==============================================================================
# HALAMAN 2: PERFORMA OLT (PB-2)
# ==============================================================================
with tab2:
    st.markdown(
        f'<div class="panel-title" style="color:{NAVY}; font-size:18px;">'
        f'Performa {len(olt_all)} OLT | Berdasarkan Proporsi ONT Aktif & Batas Kendali SPC</div>',
        unsafe_allow_html=True,
    )

    f2a, f2b = st.columns([1.2, 1.8])
    with f2a:
        sel_kelas = st.multiselect(
            "Filter Kelas Performa OLT",
            options=["Kritis", "Waspada", "Normal"],
            default=["Kritis", "Waspada", "Normal"],
        )
    max_sn_olt = max(1, int(olt_all["total_sn"].max())) if len(olt_all) else 500
    with f2b:
        sel_sn_range = st.slider(
            "Rentang Jumlah SN per OLT", min_value=0, max_value=max_sn_olt, value=(0, max_sn_olt)
        )

    olt_p2 = olt_f[
        (olt_f["kelas_performa"].isin(sel_kelas))
        & (olt_f["total_sn"] >= sel_sn_range[0])
        & (olt_f["total_sn"] <= sel_sn_range[1])
    ].copy()

    vals_g = olt_p2["gt90"].sort_values().values
    if vals_g.sum() > 0:
        n_o = len(vals_g)
        gini_p2 = (2 * (np.arange(1, n_o + 1) * vals_g).sum()) / (n_o * vals_g.sum()) - (n_o + 1) / n_o
    else:
        gini_p2 = 0.0

    n_ucl = int((olt_p2["menyimpang"] == "Di atas UCL").sum())
    n_lcl = int((olt_p2["menyimpang"] == "Di bawah LCL").sum())
    n_ctrl = int((olt_p2["menyimpang"] == "Dalam kendali").sum())

    o1, o2, o3, o4 = st.columns(4)
    render_kpi(o1, fmt_int(n_ucl), "Di atas UCL", "Menyimpang buruk (perlu tindakan)", "red")
    render_kpi(o2, fmt_int(n_lcl), "Di bawah LCL", "Kinerja jauh lebih baik", "green")
    render_kpi(o3, fmt_int(n_ctrl), "Dalam kendali", f"p̄ populasi = {persen(p_bar_all * 100, 2)}", "gray")
    render_kpi(o4, fmt_dec(gini_p2, 4), "Indeks Gini", "Mendekati 1 = sangat terpusat")

    st.markdown("<div style='height:16px;'></div>", unsafe_allow_html=True)

    col_o1, col_o2 = st.columns(2)

    with col_o1:
        o_sort = olt_p2.sort_values("pct_offline", ascending=False).reset_index(drop=True)
        in_ctrl = o_sort[o_sort["menyimpang"] != "Di atas UCL"]
        out_ucl = o_sort[o_sort["menyimpang"] == "Di atas UCL"]

        fig_pchart = go.Figure()
        fig_pchart.add_trace(
            go.Scatter(
                x=in_ctrl.index,
                y=in_ctrl["pct_offline"],
                mode="markers",
                name="Normal / <LCL",
                marker=dict(color=BLUE, size=6),
                customdata=np.stack((in_ctrl["NE Name"], in_ctrl["total_sn"], in_ctrl["ucl"], in_ctrl["lcl"]), axis=-1) if len(in_ctrl) else None,
                hovertemplate="<b>%{customdata[0]}</b><br>Total SN: %{customdata[1]}<br>% Offline: %{y:.2f}%<br>UCL: %{customdata[2]:.2f}% | LCL: %{customdata[3]:.2f}%<extra></extra>",
            )
        )
        fig_pchart.add_trace(
            go.Scatter(
                x=out_ucl.index,
                y=out_ucl["pct_offline"],
                mode="markers",
                name="Di atas UCL",
                marker=dict(color=RED, size=10, line=dict(width=1, color="#FFFFFF")),
                customdata=np.stack((out_ucl["NE Name"], out_ucl["total_sn"], out_ucl["ucl"], out_ucl["lcl"]), axis=-1) if len(out_ucl) else None,
                hovertemplate="<b>%{customdata[0]} (DI ATAS UCL)</b><br>Total SN: %{customdata[1]}<br>% Offline: %{y:.2f}%<br>UCL: %{customdata[2]:.2f}%<extra></extra>",
            )
        )
        fig_pchart.add_trace(go.Scatter(x=o_sort.index, y=o_sort["ucl"], mode="lines", name="UCL", line=dict(color=RED, width=1.1)))
        fig_pchart.add_trace(go.Scatter(x=o_sort.index, y=o_sort["lcl"], mode="lines", name="LCL", line=dict(color=RED, width=1.1, dash="dot")))
        fig_pchart.add_hline(
            y=p_bar_all * 100,
            line_dash="dash",
            line_color=GREEN,
            line_width=1.4,
            annotation_text=f"p̄ = {persen(p_bar_all * 100, 2)}",
            annotation_position="top right",
        )
        fig_pchart.update_layout(
            title="P-Chart Proporsi Offline per OLT (Batas Kendali SPC)",
            xaxis_title="OLT (diurutkan menurut % offline)",
            yaxis_title="Persentase Offline (%)",
            legend=dict(orientation="h", y=-0.22),
            margin=dict(t=45, b=50),
        )
        st.plotly_chart(fig_pchart, use_container_width=True)

    with col_o2:
        mean_x = olt_p2["total_sn"].mean() if len(olt_p2) else 0
        mean_y = olt_p2["pct_offline"].mean() if len(olt_p2) else 0

        fig_bubble = px.scatter(
            olt_p2,
            x="total_sn",
            y="pct_offline",
            size="gt90",
            color="kelas_performa",
            hover_name="NE Name",
            hover_data={"total_sn": True, "pct_offline": ":.1f", "gt90": True, "menyimpang": True},
            color_discrete_map={"Kritis": RED, "Waspada": "#D99B00", "Normal": GREEN},
            title=f"Sebaran Skala OLT vs % Offline (Ukuran Gelembung = ONT >{ambang_hari}h)",
            labels={"total_sn": "Total SN per OLT", "pct_offline": "Persentase Offline (%)", "kelas_performa": "Kelas"},
        )
        fig_bubble.add_vline(x=mean_x, line_dash="dash", line_color=GRAY, annotation_text=f"Rata-rata SN ({mean_x:.0f})")
        fig_bubble.add_hline(y=mean_y, line_dash="dash", line_color=GRAY, annotation_text=f"Rata-rata % ({mean_y:.1f}%)")
        fig_bubble.update_layout(legend=dict(orientation="h", y=-0.22, title=""), margin=dict(t=45, b=50))
        st.plotly_chart(fig_bubble, use_container_width=True)

    st.markdown(f'<div class="panel-title">Tabel Peringkat OLT (Diurutkan menurut Jumlah ONT >{ambang_hari} Hari)</div>', unsafe_allow_html=True)
    olt_tbl = olt_p2.sort_values(["gt90", "pct_gt90"], ascending=[False, False])[
        ["NE Name", "total_sn", "pct_offline", "gt90", "pct_gt90", "skor_masalah", "menyimpang"]
    ].rename(
        columns={
            "NE Name": "Nama OLT",
            "total_sn": "Total SN",
            "pct_offline": "% Offline",
            "gt90": f"ONT >{ambang_hari} hari",
            "pct_gt90": f"% >{ambang_hari} hari",
            "skor_masalah": "Skor Masalah",
            "menyimpang": "Status",
        }
    )

    def style_pct_off(v):
        if v > 60:
            return f"background-color:#FADBD8; color:{RED}; font-weight:600;"
        if v >= 45:
            return f"background-color:{YELLOW_BG}; color:#7D6608;"
        return f"background-color:#D4EFDF; color:{GREEN};"

    def style_gt90(v):
        if v > 30:
            return f"background-color:#FADBD8; color:{RED}; font-weight:600;"
        if v >= 10:
            return f"background-color:{YELLOW_BG}; color:#7D6608;"
        return ""

    def style_pct_gt90(v):
        return f"background-color:#FADBD8; color:{RED}; font-weight:600;" if v > 15 else ""

    def style_status(v):
        if v == "Di atas UCL":
            return f"background-color:#FADBD8; color:{RED}; font-weight:700;"
        if v == "Di bawah LCL":
            return f"background-color:#D4EFDF; color:{GREEN}; font-weight:600;"
        return ""

    styler_olt = (
        olt_tbl.style
        .map(style_pct_off, subset=["% Offline"])
        .map(style_gt90, subset=[f"ONT >{ambang_hari} hari"])
        .map(style_pct_gt90, subset=[f"% >{ambang_hari} hari"])
        .map(style_status, subset=["Status"])
        .format({"Total SN": "{:,.0f}", "% Offline": "{:.1f}%", f"ONT >{ambang_hari} hari": "{:,.0f}", f"% >{ambang_hari} hari": "{:.1f}%", "Skor Masalah": "{:.1f}"})
    )
    st.dataframe(styler_olt, use_container_width=True, hide_index=True, height=390)

    st.markdown(
        '<div class="footnote">📌 <b>Catatan Metode:</b> Batas kendali dihitung per OLT menggunakan rumus '
        'p̄ ± 3√(p̄(1-p̄)/n) agar OLT berkapasitas kecil tidak salah dinilai menyimpang. Kuadran kanan-atas pada diagram gelembung adalah prioritas tindakan terbesar.</div>',
        unsafe_allow_html=True,
    )

# ==============================================================================
# HALAMAN 3: WILAYAH DAN STO (PB-3)
# ==============================================================================
with tab3:
    st.markdown(
        f'<div class="panel-title" style="color:{NAVY}; font-size:18px;">'
        f'Pelanggan Aktif dan ONT >{ambang_hari} Hari per Wilayah & STO</div>',
        unsafe_allow_html=True,
    )

    f3a, f3b = st.columns([1.2, 1.8])
    with f3a:
        sel_prio = st.multiselect(
            "Filter Prioritas STO",
            options=["Tinggi", "Sedang", "Normal"],
            default=["Tinggi", "Sedang", "Normal"],
        )
    max_aktif_sto = max(1, int(sto_all["aktif"].max())) if len(sto_all) else 600
    with f3b:
        sel_aktif_range = st.slider(
            "Rentang Pelanggan Aktif per STO", min_value=0, max_value=max_aktif_sto, value=(0, max_aktif_sto)
        )

    sto_p3 = sto_f[
        (sto_f["prioritas"].isin(sel_prio))
        & (sto_f["aktif"] >= sel_aktif_range[0])
        & (sto_f["aktif"] <= sel_aktif_range[1])
    ].copy()

    tot_aktif_p3 = int(sto_p3["aktif"].sum())
    tot_sn_p3 = int(sto_p3["total_sn"].sum())
    pct_aktif_p3 = (tot_aktif_p3 / tot_sn_p3 * 100) if tot_sn_p3 else 0.0
    n_prio_tinggi = int((sto_p3["prioritas"] == "Tinggi").sum())
    n_dist_p3 = sto_p3["district"].nunique()

    s1, s2, s3, s4 = st.columns(4)
    val_aktif = f"{fmt_int(tot_aktif_p3)} / {fmt_int(BASE_AKTIF)}" if (is_filtered or len(sel_prio) < 3) else fmt_int(tot_aktif_p3)
    render_kpi(s1, val_aktif, "Pelanggan aktif", "SN berstatus On-line", "green")
    render_kpi(s2, persen(pct_aktif_p3, 2), "Porsi aktif", f"Dari {fmt_int(tot_sn_p3)} SN", "green")
    render_kpi(s3, fmt_int(n_prio_tinggi), "STO prioritas tinggi", f"% aktif < {persen(med_aktif_all, 1)} & >{ambang_hari}h > {med_gt90_all:.0f}", "red")
    render_kpi(s4, fmt_int(n_dist_p3), "District", "Cakupan wilayah NMS")

    st.markdown("<div style='height:16px;'></div>", unsafe_allow_html=True)

    col_w1, col_w2 = st.columns(2)

    with col_w1:
        dist_agg = (
            bersih_f.groupby("district")
            .agg(total_sn=("sn", "size"), aktif=("status", lambda x: (x == "On-line").sum()))
            .reset_index()
        )
        dist_agg["pct_aktif"] = (dist_agg["aktif"] / dist_agg["total_sn"] * 100).round(2)
        dist_agg["gt90"] = dist_agg["district"].map(G_f.groupby("district").size()).fillna(0).astype(int)
        dist_agg = dist_agg.sort_values("pct_aktif", ascending=True)

        fig_wil = px.bar(
            dist_agg,
            x="pct_aktif",
            y="district",
            orientation="h",
            color="pct_aktif",
            text=dist_agg["pct_aktif"].map(lambda x: persen(x, 1)),
            color_continuous_scale=[RED, "#F1C40F", GREEN],
            range_color=[35, 75],
            hover_data={"total_sn": True, "aktif": True, "gt90": True},
            title=f"Persentase Pelanggan Aktif per District ({len(dist_agg)} Wilayah)",
            labels={"pct_aktif": "% Aktif", "district": ""},
        )
        fig_wil.add_vline(
            x=pct_aktif_p3,
            line_dash="dash",
            line_color=NAVY,
            annotation_text=f"Rata-rata ({persen(pct_aktif_p3, 1)})",
            annotation_position="top right",
        )
        fig_wil.update_traces(textposition="outside")
        fig_wil.update_layout(coloraxis_showscale=False, xaxis=dict(range=[0, 100]), margin=dict(t=45, r=35))
        st.plotly_chart(fig_wil, use_container_width=True)

    with col_w2:
        top20_sto = sto_p3.nlargest(20, "gt90").sort_values("gt90", ascending=True)
        fig_sto20 = px.bar(
            top20_sto,
            x="gt90",
            y="STO",
            orientation="h",
            text="gt90",
            color="prioritas",
            color_discrete_map={"Tinggi": RED, "Sedang": "#D99B00", "Normal": BLUE},
            title=f"Peringkat 20 Besar STO Menurut ONT >{ambang_hari} Hari",
            labels={"gt90": f"Jumlah ONT >{ambang_hari} hari", "STO": "", "prioritas": "Prioritas"},
        )
        fig_sto20.update_traces(textposition="outside")
        fig_sto20.update_layout(height=460, legend=dict(orientation="h", y=-0.18, title=""), margin=dict(t=45, r=35))
        st.plotly_chart(fig_sto20, use_container_width=True)

    st.markdown('<div class="panel-title">Tabel Pemantauan STO (Urutan Default: Pelanggan Aktif Terbanyak)</div>', unsafe_allow_html=True)
    sto_tbl = sto_p3.sort_values("aktif", ascending=False)[
        ["STO", "total_sn", "aktif", "pct_aktif", "gt90", "prioritas"]
    ].rename(
        columns={
            "STO": "Nama STO",
            "total_sn": "Total SN",
            "aktif": "Pelanggan Aktif",
            "pct_aktif": "% Aktif",
            "gt90": f"ONT >{ambang_hari} hari",
            "prioritas": "Prioritas",
        }
    )

    def style_pct_aktif(v):
        if v < 50:
            return f"background-color:#FADBD8; color:{RED}; font-weight:600;"
        if v <= 65:
            return f"background-color:{YELLOW_BG}; color:#7D6608;"
        return f"background-color:#D4EFDF; color:{GREEN}; font-weight:600;"

    def style_sto_gt90(v):
        return f"background-color:#FADBD8; color:{RED}; font-weight:600;" if v > 50 else ""

    def style_prio(v):
        if v == "Tinggi":
            return f"background-color:#FADBD8; color:{RED}; font-weight:700;"
        if v == "Sedang":
            return f"background-color:{YELLOW_BG}; color:#7D6608; font-weight:600;"
        return f"background-color:#D4EFDF; color:{GREEN};"

    styler_sto = (
        sto_tbl.style
        .map(style_pct_aktif, subset=["% Aktif"])
        .map(style_sto_gt90, subset=[f"ONT >{ambang_hari} hari"])
        .map(style_prio, subset=["Prioritas"])
        .format({"Total SN": "{:,.0f}", "% Aktif": "{:.1f}%", f"ONT >{ambang_hari} hari": "{:,.0f}"})
    )
    st.dataframe(
        styler_sto,
        use_container_width=True,
        hide_index=True,
        height=400,
        column_config={
            "Pelanggan Aktif": st.column_config.ProgressColumn(
                "Pelanggan Aktif",
                format="%d",
                min_value=0,
                max_value=max(1, int(sto_all["aktif"].max())) if len(sto_all) else 1,
            )
        },
    )

    st.markdown(
        '<div class="footnote">📌 <b>Catatan Wajib:</b> Pelanggan aktif adalah SN berstatus On-line saat data diambil, bukan status berlangganan. '
        'Diagram batang wilayah digunakan menggantikan peta titik karena data NMS tidak memuat poligon batas district.</div>',
        unsafe_allow_html=True,
    )

# ==============================================================================
# HALAMAN 4: PENGHEMATAN BIAYA & PEMULIHAN ASET (PB-4 & PB-5)
# ==============================================================================
with tab4:
    st.markdown(
        f'<div class="panel-title" style="color:{NAVY}; font-size:18px;">'
        f'Penghematan Biaya Operasional dan Pemulihan Aset</div>',
        unsafe_allow_html=True,
    )

    sc1, sc2 = st.columns(2)
    skenario_map = {
        "Konservatif (lisensi saja)": c_lic,
        "Dasar (lisensi + lapangan)": c_dapat_dasar,
        "Tinggi (lapangan penuh)": 35_000,
    }
    with sc1:
        sken_biaya = st.selectbox("Pilih Skenario Tarif Biaya", list(skenario_map.keys()), index=1)
    with sc2:
        sken_tarik_lbl = st.selectbox("Pilih Skenario Keberhasilan Penarikan Aset", ["30%", "60%", "90%"], index=1)

    c_aktif_ont = skenario_map[sken_biaya]
    rate_aktif = float(sken_tarik_lbl.replace("%", "")) / 100.0

    hemat_bln = N * c_aktif_ont
    hemat_thn = hemat_bln * 12
    n_power = int((G_f["penyebab"] == "Power off").sum())
    unit_tarik = n_power * rate_aktif
    nilai_aset = unit_tarik * nilai_perangkat
    biaya_tarik_tot = (unit_tarik / unit_per_kunjungan) * biaya_tarik
    aset_net = nilai_aset - biaya_tarik_tot
    total_y1 = hemat_thn + aset_net
    porsi_hemat = (c_aktif_ont / c_relevan * 100) if c_relevan else 0

    e1, e2, e3, e4 = st.columns(4)
    render_kpi(e1, rupiah_jt(hemat_bln), "Hemat per bulan", f"{rupiah(hemat_bln)} ({persen(porsi_hemat, 2)})", "green")
    render_kpi(e2, rupiah_jt(hemat_thn), "Hemat per tahun", f"{rupiah(hemat_thn)} (berulang)", "green")
    render_kpi(e3, rupiah_jt(aset_net), "Aset bersih", f"{rupiah(aset_net)} (sekali saja)", "green")
    render_kpi(e4, rupiah_jt(total_y1), "Total tahun 1", f"{rupiah(total_y1)} (gabungan)", "green")

    st.markdown("<div style='height:16px;'></div>", unsafe_allow_html=True)

    col_e1, col_e2 = st.columns([1.3, 1])

    with col_e1:
        fig_wf = go.Figure(
            go.Waterfall(
                orientation="v",
                measure=["absolute", "relative", "relative", "total"],
                x=[
                    "Biaya Relevan<br>(tanpa trafik)",
                    "Pemeliharaan<br>(Tetap)",
                    "Penyusutan<br>(Tetap)",
                    "Dapat Dihemat<br>(Lisensi+Lapangan)",
                ],
                y=[c_relevan, -c_maint, -c_dep, c_dapat_dasar],
                text=[rupiah(c_relevan), rupiah(-c_maint), rupiah(-c_dep), rupiah(c_dapat_dasar)],
                textposition="outside",
                connector={"line": {"color": GRAY, "dash": "dot"}},
                decreasing={"marker": {"color": GRAY}},
                increasing={"marker": {"color": BLUE}},
                totals={"marker": {"color": GREEN}},
            )
        )
        fig_wf.update_layout(
            title=f"Rincian Komponen Biaya per ONT (Dasar: {rupiah(c_relevan)} → {rupiah(c_dapat_dasar)} Dapat Dihemat)",
            yaxis_title="Rp per Bulan per ONT",
            yaxis=dict(range=[0, c_relevan * 1.2]),
            margin=dict(t=45, b=20),
        )
        st.plotly_chart(fig_wf, use_container_width=True)
        st.caption(f"Trafik/bandwidth sebesar {rupiah(c_traf)}/bulan dikecualikan dari titik awal karena sudah nol sejak perangkat offline.")

    with col_e2:
        st.markdown('<div class="panel-title">Rincian Pemulihan Aset (Skenario Aktif)</div>', unsafe_allow_html=True)
        df_aset_rinci = pd.DataFrame(
            [
                {"Komponen": "ONT penyebab Power off", "Nilai": f"{fmt_int(n_power)} unit", "Sifat": "Nyata"},
                {"Komponen": "Tingkat keberhasilan", "Nilai": sken_tarik_lbl, "Sifat": "Asumsi"},
                {"Komponen": "Unit berhasil ditarik", "Nilai": f"{fmt_int(unit_tarik)} unit", "Sifat": "Turunan"},
                {"Komponen": "Nilai aset dipulihkan", "Nilai": rupiah(nilai_aset), "Sifat": "Turunan"},
                {"Komponen": f"Biaya penarikan ({fmt_int(unit_tarik / unit_per_kunjungan)} kunjg.)", "Nilai": rupiah(-biaya_tarik_tot), "Sifat": "Pengurang"},
                {"Komponen": "MANFAAT BERSIH ASET", "Nilai": rupiah(aset_net), "Sifat": "Hasil"},
            ]
        )

        def highlight_last_row(row):
            if row["Komponen"] == "MANFAAT BERSIH ASET":
                return [f"background-color:#D4EFDF; color:{GREEN}; font-weight:700;"] * len(row)
            if row["Sifat"] == "Pengurang":
                return [f"color:{RED};"] * len(row)
            return [""] * len(row)

        st.dataframe(df_aset_rinci.style.apply(highlight_last_row, axis=1), use_container_width=True, hide_index=True)

    st.divider()

    col_s1, col_s2 = st.columns(2)

    with col_s1:
        st.markdown('<div class="panel-title">Sensitivitas Tarif Biaya Operasional (3 Skenario)</div>', unsafe_allow_html=True)
        df_st = pd.DataFrame(
            [
                {"Skenario": k, "rp_ont": v, "bln": v * N, "thn": v * N * 12}
                for k, v in skenario_map.items()
            ]
        )
        tampil_st = pd.DataFrame(
            {
                "Skenario": df_st["Skenario"],
                "Rp/ONT": df_st["rp_ont"].map(rupiah),
                "Hemat/Bulan": df_st["bln"].map(rupiah),
                "Hemat/Tahun": df_st["thn"].map(rupiah),
            }
        )
        st.dataframe(
            tampil_st.style.apply(
                lambda r: [f"background-color:{YELLOW_BG}; font-weight:700;"] * len(r) if r["Skenario"] == sken_biaya else [""] * len(r),
                axis=1,
            ),
            use_container_width=True,
            hide_index=True,
        )

        fig_st = px.bar(
            df_st,
            x="thn",
            y="Skenario",
            orientation="h",
            text=df_st["thn"].map(rupiah_jt),
            color=df_st["Skenario"].map(lambda s: "Aktif" if s == sken_biaya else "Pembanding"),
            color_discrete_map={"Aktif": GREEN, "Pembanding": GRAY},
            labels={"thn": "Penghematan per Tahun (Rp)", "Skenario": ""},
        )
        fig_st.update_traces(textposition="outside")
        fig_st.update_layout(height=230, showlegend=False, margin=dict(t=10, b=25, r=60))
        st.plotly_chart(fig_st, use_container_width=True)

    with col_s2:
        st.markdown('<div class="panel-title">Sensitivitas Penarikan Aset (30% / 60% / 90%)</div>', unsafe_allow_html=True)
        rows_sa = []
        for r_pct in [30, 60, 90]:
            u = n_power * (r_pct / 100.0)
            a = u * nilai_perangkat
            bt = (u / unit_per_kunjungan) * biaya_tarik
            rows_sa.append(
                {
                    "Keberhasilan": f"{r_pct}%",
                    "Unit Ditarik": fmt_int(u),
                    "Nilai Aset": rupiah(a),
                    "Biaya Tarik": rupiah(-bt),
                    "Manfaat Bersih": rupiah(a - bt),
                    "net_num": a - bt,
                }
            )
        df_sa = pd.DataFrame(rows_sa)
        st.dataframe(
            df_sa[["Keberhasilan", "Unit Ditarik", "Nilai Aset", "Biaya Tarik", "Manfaat Bersih"]].style.apply(
                lambda r: [f"background-color:{YELLOW_BG}; font-weight:700;"] * len(r) if r["Keberhasilan"] == sken_tarik_lbl else [""] * len(r),
                axis=1,
            ),
            use_container_width=True,
            hide_index=True,
        )

        fig_sa = px.bar(
            df_sa,
            x="net_num",
            y="Keberhasilan",
            orientation="h",
            text=df_sa["net_num"].map(rupiah_jt),
            color=df_sa["Keberhasilan"].map(lambda s: "Aktif" if s == sken_tarik_lbl else "Pembanding"),
            color_discrete_map={"Aktif": GREEN, "Pembanding": GRAY},
            labels={"net_num": "Manfaat Bersih Aset (Rp)", "Keberhasilan": ""},
        )
        fig_sa.update_traces(textposition="outside")
        fig_sa.update_layout(height=230, showlegend=False, margin=dict(t=10, b=25, r=60))
        st.plotly_chart(fig_sa, use_container_width=True)

    st.markdown(
        '<div class="footnote">📌 <b>Catatan Wajib:</b> (1) Tarif biaya adalah asumsi; gunakan rentang pada tabel sensitivitas. '
        '(2) Nilai pemulihan aset <b>bukan kas masuk</b>, melainkan penggantian perangkat yang tidak perlu dibeli lagi. '
        '(3) Biaya trafik tidak dihitung sebagai penghematan karena sudah nol sejak perangkat offline.</div>',
        unsafe_allow_html=True,
    )

# ==============================================================================
# HALAMAN 5: RINCIAN ONT (HALAMAN KERJA OPERASIONAL)
# ==============================================================================
with tab5:
    st.markdown(
        f'<div class="panel-title" style="color:{NAVY}; font-size:18px;">'
        f'Rincian {fmt_int(N)} ONT Offline >{ambang_hari} Hari (Daftar Kerja Lapangan)</div>',
        unsafe_allow_html=True,
    )

    cs1, cs2 = st.columns([2.2, 1])
    with cs1:
        cari_sn = st.text_input("🔍 Cari SN (Serial Number)", placeholder="Ketik sebagian atau seluruh SN, mis. ALCLB3...")
    G_p5 = G_f.copy()
    if cari_sn.strip():
        G_p5 = G_p5[G_p5["sn"].str.contains(cari_sn.strip().upper(), na=False)]

    n_p5 = len(G_p5)
    tarik_p5 = int((G_p5["bisa_ditarik"] == "Ya").sum())
    hemat_p5 = n_p5 * c_dapat_dasar

    df_rincian = G_p5.sort_values("durasi_hari", ascending=False)[
        ["sn", "district", "STO", "NE Name", "ONU Type", "paket", "penyebab", "durasi_hari", "bisa_ditarik"]
    ].rename(
        columns={
            "sn": "SN",
            "district": "District",
            "STO": "STO",
            "NE Name": "OLT",
            "ONU Type": "Tipe ONU",
            "paket": "Paket",
            "penyebab": "Penyebab",
            "durasi_hari": "Durasi (hari)",
            "bisa_ditarik": "Dapat Ditarik",
        }
    )

    with cs2:
        st.markdown("<div style='height: 27px;'></div>", unsafe_allow_html=True)
        st.download_button(
            "⬇️ Unduh Daftar Kerja Lapangan (CSV)",
            data=df_rincian.round(1).to_csv(index=False).encode("utf-8"),
            file_name=f"rincian_ont_gt{ambang_hari}.csv",
            mime="text/csv",
            use_container_width=True,
        )

    r1, r2, r3 = st.columns(3)
    val_baris = f"{fmt_int(n_p5)} / {fmt_int(BASE_N)}" if (is_filtered or cari_sn.strip()) else fmt_int(n_p5)
    render_kpi(r1, val_baris, "Baris tampil", "Perangkat kandidat tindak lanjut", "gray")
    render_kpi(r2, fmt_int(tarik_p5), "Dapat ditarik", "Penyebab: Power off", "green")
    render_kpi(r3, rupiah_jt(hemat_p5), "Hemat bulanan (dasar)", rupiah(hemat_p5), "green")

    st.markdown("<div style='height:14px;'></div>", unsafe_allow_html=True)

    st.dataframe(
        df_rincian.style
        .map(
            lambda v: f"background-color:#D4EFDF; color:{GREEN}; font-weight:600;" if v == "Ya" else "",
            subset=["Dapat Ditarik"],
        )
        .format({"Durasi (hari)": "{:.1f} hari"}),
        use_container_width=True,
        hide_index=True,
        height=460,
    )

    st.markdown(
        '<div class="footnote">📌 <b>Catatan Wajib:</b> Tabel ini tidak memuat nama pelanggan. '
        'Data pelanggan tidak tersedia di NMS dan tidak diperlukan untuk penelusuran teknis maupun penarikan perangkat lapangan.</div>',
        unsafe_allow_html=True,
    )
