import re
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

# ==============================================================================
# KONFIGURASI HALAMAN
# ==============================================================================
st.set_page_config(
    page_title="Dashboard Analisis GPON & Penghematan Opex",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded",
)

POLA_SN = r"^[A-Z]{4}[0-9A-Z]{8}$"
PREMIUM = {"HG6245N", "AN5261-GPON", "HG6145F1HGU"}
STANDARD = {"HG6145D2", "HG6145E", "HG6145F", "HG6145F1", "HG3141F"}


# ==============================================================================
# P0.4 - FUNGSI BANTU
# ==============================================================================
def parse_durasi(nilai):
    """Ubah '24Day20Hour26Min39Sec' menjadi hari desimal."""
    if not isinstance(nilai, str):
        return np.nan
    pola = r"^(?:(\d+)Day)?(?:(\d+)Hour)?(?:(\d+)Min)?(?:(\d+)Sec)?$"
    m = re.match(pola, nilai.strip())
    if not m:
        return np.nan
    hari, jam, menit, detik = [int(x) if x else 0 for x in m.groups()]
    return hari + jam / 24 + menit / 1440 + detik / 86400


def klasifikasi_paket(tipe):
    """Petakan tipe ONU ke tier paket."""
    if tipe in PREMIUM:
        return "Premium"
    if tipe in STANDARD:
        return "Standard"
    return "Basic"


def rupiah(nilai, desimal=0):
    """Format rupiah gaya Indonesia."""
    if desimal:
        return (
            "Rp "
            + f"{nilai:,.{desimal}f}".replace(",", "@")
            .replace(".", ",")
            .replace("@", ".")
        )
    return "Rp " + f"{int(round(nilai)):,}".replace(",", ".")


def persen(nilai, desimal=2):
    """Format persen gaya Indonesia."""
    return f"{nilai:.{desimal}f}".replace(".", ",") + "%"


@st.cache_data
def get_sheet_names(uploaded_file):
    xl = pd.ExcelFile(uploaded_file)
    return xl.sheet_names


@st.cache_data
def muat_sheet(uploaded_file, sheet):
    df = pd.read_excel(uploaded_file, sheet_name=sheet, dtype=str)
    return df.loc[:, [c for c in df.columns if not str(c).startswith("Unnamed")]]


def bersihkan(df):
    """Normalisasi SN, parsing durasi, dan penyeragaman kategori."""
    d = df.copy()
    d["sn"] = d["ONU Physical Address"].astype(str).str.strip().str.upper()
    d["sn_valid"] = d["sn"].str.match(POLA_SN)
    d["durasi_hari"] = d["ONU Last Offline Duration"].map(parse_durasi)
    d["status"] = d["ONU Online Status"].astype(str).str.strip()
    d["penyebab"] = (
        d["ONU Last Off-line Cause"]
        .fillna("Tidak tercatat")
        .astype(str)
        .str.strip()
    )
    d.loc[d["penyebab"].isin(["nan", "None", ""]), "penyebab"] = "Tidak tercatat"
    d["district"] = (
        d["DISTRICT"].astype(str).str.replace("DISTRICT ", "", regex=False).str.strip()
    )
    return d


# ==============================================================================
# SIDEBAR: UNGGAH DATA & PARAMETER (P0.2 & P0.3)
# ==============================================================================
st.sidebar.title("⚙️ Konfigurasi Analisis")

uploaded_file = st.sidebar.file_uploader(
    "Unggah Berkas Excel (Datek Project.xlsx)",
    type=["xlsx", "xls"],
    help="Format harus memiliki kolom NMS GPON standar (AREA, DISTRICT, STO, NE Name, dll).",
)

if uploaded_file is None:
    st.title("📡 Analisis ONT Offline >90 Hari, Performa OLT & Pelanggan Aktif per STO")
    st.info(
        "Silakan unggah berkas Excel (`Datek Project.xlsx`) melalui panel **Sidebar** di sebelah kiri untuk memulai analisis CRISP-DM."
    )
    st.stop()

semua_sheet = get_sheet_names(uploaded_file)
default_idx = semua_sheet.index("AGST") if "AGST" in semua_sheet else 0
sheet_utama = st.sidebar.selectbox("Sheet Basis Analisis", semua_sheet, index=default_idx)

opsi_pembanding = [s for s in semua_sheet if s != sheet_utama]
default_pembanding = [s for s in ["JUNI", "JULI"] if s in opsi_pembanding]
sheet_pembanding = st.sidebar.multiselect(
    "Sheet Pembanding (Uji Stabilitas U1)", opsi_pembanding, default=default_pembanding
)

ambang_hari = st.sidebar.number_input(
    "Ambang Offline (Hari)", min_value=1, max_value=365, value=90, step=1
)

st.sidebar.divider()
st.sidebar.subheader("💰 Parameter Biaya (Rp/ONT/Bulan)")
c_maint = st.sidebar.number_input("Pemeliharaan Jaringan (Tetap)", value=20_000, step=1_000)
c_lic = st.sidebar.number_input("Lisensi & Monitoring NMS (Hemat)", value=5_000, step=1_000)
c_dep = st.sidebar.number_input("Penyusutan Perangkat (Tetap)", value=30_000, step=1_000)
c_field = st.sidebar.number_input("Operasional Lapangan (Hemat)", value=15_000, step=1_000)
c_traf = st.sidebar.number_input("Trafik / Bandwidth (Sudah Nol)", value=45_000, step=1_000)

st.sidebar.divider()
st.sidebar.subheader("📦 Parameter Pemulihan Aset")
nilai_perangkat = st.sidebar.number_input("Nilai Perangkat / Unit (Rp)", value=750_000, step=50_000)
biaya_tarik = st.sidebar.number_input("Biaya / Kunjungan Penarikan (Rp)", value=150_000, step=10_000)
unit_per_kunjungan = st.sidebar.number_input("Unit ditarik / Kunjungan", min_value=1, value=3, step=1)
sukses_tarik = st.sidebar.slider("Tingkat Keberhasilan Penarikan (%)", 10, 100, 60, 5) / 100.0

# Turunan biaya
c_relevan = c_maint + c_lic + c_dep + c_field
c_dapat = c_lic + c_field
c_tetap = c_maint + c_dep


# ==============================================================================
# PROSES PENGOLAHAN DATA (P2 - P9)
# ==============================================================================
mentah = muat_sheet(uploaded_file, sheet_utama)
kotor = bersihkan(mentah)

# P2.3 Uji Kualitas
tidak_valid = kotor[~kotor["sn_valid"]]
duplikat = kotor[kotor["sn_valid"]].duplicated("sn", keep=False)
off_mentah = kotor[kotor["status"] == "Offline"]
lengkap_mentah = 100 - off_mentah["durasi_hari"].isna().mean() * 100

df_kualitas = pd.DataFrame(
    [
        {"Pemeriksaan": "Total baris mentah", "Hasil": len(kotor), "Tindakan": "-"},
        {"Pemeriksaan": "SN tidak sah", "Hasil": len(tidak_valid), "Tindakan": "Dikeluarkan dari analisis"},
        {"Pemeriksaan": "Baris SN duplikat", "Hasil": int(duplikat.sum()), "Tindakan": "Dideduplikasi, dihitung sekali"},
        {"Pemeriksaan": "Durasi offline kosong", "Hasil": int(off_mentah["durasi_hari"].isna().sum()), "Tindakan": "Dikeluarkan dari filter durasi"},
        {"Pemeriksaan": "Durasi negatif", "Hasil": int((kotor["durasi_hari"] < 0).sum()), "Tindakan": "Tidak ada anomali"},
    ]
)

# P3 Data Preparation
bersih_valid = kotor[kotor["sn_valid"]].copy()
bersih = bersih_valid.drop_duplicates("sn").copy()
off = bersih[bersih["status"] == "Offline"].copy()
G = bersih[(bersih["status"] == "Offline") & (bersih["durasi_hari"] > ambang_hari)].copy()

df_log_transformasi = pd.DataFrame(
    [
        ("Baris awal", len(kotor)),
        ("Setelah saring SN sah", len(bersih_valid)),
        ("Setelah deduplikasi", len(bersih)),
        (f"Setelah filter Offline >{ambang_hari} hari", len(G)),
    ],
    columns=["Tahap", "Jumlah Baris"],
)

# P3.2 Tabel Biaya per SN
G["paket"] = G["ONU Type"].map(klasifikasi_paket)
G["biaya_relevan"] = c_relevan
G["biaya_hemat"] = c_dapat
G["biaya_tetap"] = c_tetap
G["bisa_ditarik"] = np.where(G["penyebab"] == "Power off", "Ya", "Tidak")
G = G.sort_values("sn").reset_index(drop=True)

kolom_dataset = [
    "sn", "district", "STO", "NE Name", "ONU Type", "paket",
    "penyebab", "durasi_hari", "biaya_relevan", "biaya_hemat",
    "biaya_tetap", "bisa_ditarik",
]
dataset = G[kolom_dataset].rename(
    columns={"STO": "sto", "NE Name": "olt", "ONU Type": "onu_type"}
)

# P4 Model M1: Populasi & Wilayah
TOT = len(bersih)
AKTIF = int((bersih["status"] == "On-line").sum())
OFF = int((bersih["status"] == "Offline").sum())
N = len(G)

RENTANG = [(0, 7), (7, 30), (30, 90), (90, 180), (180, 365), (365, 999999)]
LABEL = ["<7 hari", "7-30 hari", "30-90 hari", "90-180 hari", "180-365 hari", ">365 hari"]
baris_durasi = []
for (lo, hi), lab in zip(RENTANG, LABEL):
    c = int(((off["durasi_hari"] >= lo) & (off["durasi_hari"] < hi)).sum())
    baris_durasi.append(
        {"rentang": lab, "jumlah": c, "porsi": round(c / len(off) * 100, 2) if len(off) else 0}
    )
dist_durasi = pd.DataFrame(baris_durasi)
dist_durasi["status"] = np.where(
    dist_durasi["rentang"].isin(["<7 hari", "7-30 hari", "30-90 hari"]),
    "Dipertahankan",
    "Kandidat pembersihan",
)

per_district = (
    G.groupby("district")
    .agg(
        ont_gt90=("sn", "size"),
        power_off=("penyebab", lambda x: (x == "Power off").sum()),
        link_loss=("penyebab", lambda x: (x == "Link loss").sum()),
        hemat_bulan=("biaya_hemat", "sum"),
    )
    .sort_values("ont_gt90", ascending=False)
)
per_district["porsi"] = (per_district["ont_gt90"] / N * 100).round(2) if N else 0
per_district["hemat_bulan"] = per_district["hemat_bulan"].round(0).astype(int)

# P5 Model M2: Performa OLT
olt = bersih.groupby("NE Name").agg(
    total_sn=("sn", "size"),
    aktif=("status", lambda x: (x == "On-line").sum()),
)
olt["offline"] = olt["total_sn"] - olt["aktif"]
olt["pct_aktif"] = olt["aktif"] / olt["total_sn"] * 100
olt["pct_offline"] = olt["offline"] / olt["total_sn"] * 100
olt["gt90"] = G.groupby("NE Name").size().reindex(olt.index).fillna(0).astype(int)
olt["pct_gt90"] = olt["gt90"] / olt["total_sn"] * 100
olt["hemat_bulan"] = (
    G.groupby("NE Name")["biaya_hemat"].sum().reindex(olt.index).fillna(0).astype(int)
)
olt["skor_masalah"] = (0.6 * olt["pct_offline"] + 0.4 * olt["pct_gt90"]).round(2)
olt = olt.sort_values(["gt90", "pct_gt90"], ascending=[False, False]).reset_index()

# Konsentrasi & Gini
urut_olt = G.groupby("NE Name").size().sort_values(ascending=False)
konsentrasi = []
for k in [5, 10, 20, 30]:
    jml = int(urut_olt.head(k).sum())
    konsentrasi.append(
        {"Cakupan": f"Top {k} OLT", "ONT >Ambang": jml, "Porsi Kumulatif (%)": round(jml / N * 100, 2) if N else 0}
    )
konsentrasi.append({"Cakupan": "Seluruh OLT terdampak", "ONT >Ambang": N, "Porsi Kumulatif (%)": 100.00})
df_konsentrasi = pd.DataFrame(konsentrasi)

nilai_gini = olt["gt90"].sort_values().values
if nilai_gini.sum() > 0:
    n_o = len(nilai_gini)
    idx_o = np.arange(1, n_o + 1)
    gini = (2 * (idx_o * nilai_gini).sum()) / (n_o * nilai_gini.sum()) - (n_o + 1) / n_o
else:
    gini = 0.0

# P-Chart
p_bar = olt["offline"].sum() / olt["total_sn"].sum() if olt["total_sn"].sum() else 0
olt["ucl"] = (p_bar + 3 * np.sqrt(p_bar * (1 - p_bar) / olt["total_sn"])) * 100
olt["lcl"] = (p_bar - 3 * np.sqrt(p_bar * (1 - p_bar) / olt["total_sn"])).clip(lower=0) * 100
olt["menyimpang"] = np.select(
    [olt["pct_offline"] > olt["ucl"], olt["pct_offline"] < olt["lcl"]],
    ["Di atas UCL (lebih buruk)", "Di bawah LCL (lebih baik)"],
    default="Dalam kendali",
)

# P6 Model M3: Monitoring STO
sto = bersih.groupby("STO").agg(
    total_sn=("sn", "size"),
    aktif=("status", lambda x: (x == "On-line").sum()),
)
sto["offline"] = sto["total_sn"] - sto["aktif"]
sto["pct_aktif"] = sto["aktif"] / sto["total_sn"] * 100
sto["pct_offline"] = sto["offline"] / sto["total_sn"] * 100
sto["gt90"] = G.groupby("STO").size().reindex(sto.index).fillna(0).astype(int)
sto["pct_gt90"] = sto["gt90"] / sto["total_sn"] * 100
sto["hemat_bulan"] = (
    G.groupby("STO")["biaya_hemat"].sum().reindex(sto.index).fillna(0).astype(int)
)
sto = sto.sort_values("aktif", ascending=False).reset_index()

med_aktif = sto["pct_aktif"].median()
med_gt90 = sto["gt90"].median()
sto["prioritas"] = np.select(
    [(sto["pct_aktif"] < med_aktif) & (sto["gt90"] > med_gt90), (sto["gt90"] > med_gt90)],
    ["Tinggi", "Sedang"],
    default="Normal",
)

# P7 Model M4: Ekonomi & Pemulihan Aset
hemat_bulan = int(G["biaya_hemat"].sum())
hemat_tahun = hemat_bulan * 12
tetap_bulan = int(G["biaya_tetap"].sum())
relevan_bulan = int(G["biaya_relevan"].sum())
porsi_hemat = (hemat_bulan / relevan_bulan * 100) if relevan_bulan else 0

n_power = int((G["penyebab"] == "Power off").sum())
unit_tarik = n_power * sukses_tarik
nilai_aset = unit_tarik * nilai_perangkat
biaya_tarik_total = (unit_tarik / unit_per_kunjungan) * biaya_tarik
aset_net = nilai_aset - biaya_tarik_total
total_y1 = hemat_tahun + aset_net

# ==============================================================================
# HEADER UTAMA
# ==============================================================================
st.title("📡 Dashboard Analisis Jaringan Akses GPON")
st.caption(
    f"Metode CRISP-DM | Basis Sheet: **{sheet_utama}** | Ambang Offline: **>{ambang_hari} Hari** | Fokus: Penghematan Biaya Operasional & Pemulihan Aset"
)

# ==============================================================================
# TABS NAVIGASI
# ==============================================================================
tab1, tab2, tab3, tab4, tab5, tab6, tab7 = st.tabs(
    [
        "📊 Ringkasan Eksekutif",
        "🧹 Kualitas Data (P2-P3)",
        "🗺️ Wilayah & Durasi (M1)",
        "🖥️ Performa OLT (M2)",
        "🏢 Monitoring STO (M3)",
        "💰 Ekonomi & Sensitivitas (M4)",
        "✅ Evaluasi & Ekspor (P9-P10)",
    ]
)

# ------------------------------------------------------------------------------
# TAB 1: RINGKASAN EKSEKUTIF (P11 & P12)
# ------------------------------------------------------------------------------
with tab1:
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total SN Unik", f"{TOT:,}".replace(",", "."))
    c2.metric("Pelanggan Aktif (On-line)", f"{AKTIF:,}".replace(",", "."), persen(AKTIF / TOT * 100))
    c3.metric(f"ONT Offline >{ambang_hari} Hari", f"{N:,}".replace(",", "."), f"{persen(N / TOT * 100)} dr total", delta_color="inverse")
    c4.metric("Penghematan Opex / Tahun", rupiah(hemat_tahun), f"{rupiah(hemat_bulan)}/bln")
    c5.metric("Total Manfaat Tahun ke-1", rupiah(total_y1), f"Aset: {rupiah(aset_net)}")

    st.divider()

    # 4 Panel Visualisasi Ringkasan (P11)
    col_a, col_b = st.columns(2)

    with col_a:
        fig_pop = px.bar(
            x=["On-line", f"Offline <={ambang_hari} hari", f"Offline >{ambang_hari} hari"],
            y=[AKTIF, OFF - N, N],
            text=[AKTIF, OFF - N, N],
            color=["On-line", f"Offline <={ambang_hari} hari", f"Offline >{ambang_hari} hari"],
            color_discrete_sequence=["#2E75B6", "#A6A6A6", "#C00000"],
            title="1. Komposisi Populasi ONT",
            labels={"x": "Status", "y": "Jumlah SN"},
        )
        fig_pop.update_layout(showlegend=False)
        st.plotly_chart(fig_pop, use_container_width=True)

        fig_biaya = px.bar(
            x=["Dapat Dihemat", "Tidak Dapat Dihemat", "Dikecualikan (Trafik)"],
            y=[c_dapat, c_tetap, c_traf],
            text=[rupiah(c_dapat), rupiah(c_tetap), rupiah(c_traf)],
            color=["Dapat Dihemat", "Tidak Dapat Dihemat", "Dikecualikan (Trafik)"],
            color_discrete_sequence=["#1E6B35", "#808080", "#D9D9D9"],
            title=f"3. Komponen Biaya per ONT (Dapat Dihemat {persen(c_dapat/c_relevan*100 if c_relevan else 0)})",
            labels={"x": "Kategori", "y": "Rp per Bulan"},
        )
        fig_biaya.update_layout(showlegend=False)
        st.plotly_chart(fig_biaya, use_container_width=True)

    with col_b:
        fig_dur = px.bar(
            dist_durasi,
            x="jumlah",
            y="rentang",
            orientation="h",
            color="status",
            text="jumlah",
            color_discrete_map={"Dipertahankan": "#C00000", "Kandidat pembersihan": "#1F4E79"},
            title="2. Distribusi Durasi Offline",
            labels={"jumlah": "Jumlah SN", "rentang": "Rentang Durasi"},
        )
        fig_dur.update_yaxes(autorange="reversed")
        st.plotly_chart(fig_dur, use_container_width=True)

        top_sto = sto.nlargest(10, "gt90").sort_values("gt90")
        fig_top_sto = px.bar(
            top_sto,
            x="gt90",
            y="STO",
            orientation="h",
            text="gt90",
            color_discrete_sequence=["#1F4E79"],
            title=f"4. 10 STO dengan ONT >{ambang_hari} Hari Terbanyak",
            labels={"gt90": f"Jumlah ONT >{ambang_hari} hari", "STO": ""},
        )
        st.plotly_chart(fig_top_sto, use_container_width=True)

    # Ringkasan Angka Kunci (P12)
    st.subheader("📋 Ringkasan Angka Kunci")
    ringkasan = pd.DataFrame(
        [
            {"Ukuran": "Total SN unik", "Nilai": f"{TOT:,}".replace(",", "."), "Sifat": "Nyata"},
            {"Ukuran": "On-line", "Nilai": f"{AKTIF:,}".replace(",", "."), "Sifat": "Nyata"},
            {"Ukuran": "Offline", "Nilai": f"{OFF:,}".replace(",", "."), "Sifat": "Nyata"},
            {"Ukuran": f"Offline >{ambang_hari} hari", "Nilai": f"{N:,}".replace(",", "."), "Sifat": "Nyata"},
            {"Ukuran": f"Porsi >{ambang_hari} hari dari total", "Nilai": persen(N / TOT * 100), "Sifat": "Nyata"},
            {"Ukuran": "Penyebab Power off", "Nilai": f"{n_power} ({persen(n_power / N * 100 if N else 0)})", "Sifat": "Nyata"},
            {"Ukuran": "Jumlah OLT / Terdampak", "Nilai": f"{len(olt)} / {int((olt['gt90'] > 0).sum())}", "Sifat": "Nyata"},
            {"Ukuran": "Jumlah STO / Terdampak", "Nilai": f"{len(sto)} / {int((sto['gt90'] > 0).sum())}", "Sifat": "Nyata"},
            {"Ukuran": "Biaya dapat dihemat per ONT", "Nilai": rupiah(c_dapat), "Sifat": "Asumsi"},
            {"Ukuran": "Penghematan per bulan", "Nilai": rupiah(hemat_bulan), "Sifat": "Turunan"},
            {"Ukuran": "Penghematan per tahun", "Nilai": rupiah(hemat_tahun), "Sifat": "Turunan"},
            {"Ukuran": "Manfaat bersih aset", "Nilai": rupiah(aset_net), "Sifat": "Turunan (Sekali)"},
            {"Ukuran": "Total manfaat tahun pertama", "Nilai": rupiah(total_y1), "Sifat": "Gabungan"},
        ]
    )
    st.dataframe(ringkasan, use_container_width=True, hide_index=True)

# ------------------------------------------------------------------------------
# TAB 2: KUALITAS DATA & PROFIL (P2 - P3)
# ------------------------------------------------------------------------------
with tab2:
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("🔍 Uji Kualitas Data (P2.3)")
        st.dataframe(df_kualitas, use_container_width=True, hide_index=True)
        st.info(
            f"**Kelengkapan durasi:** {persen(lengkap_mentah)} (Kriteria U3 >= 95%: "
            f"**{'TERPENUHI' if lengkap_mentah >= 95 else 'BELUM TERPENUHI'}**) | "
            f"Rentang: {off_mentah['durasi_hari'].min():.1f} – {off_mentah['durasi_hari'].max():.1f} hari"
        )

    with col2:
        st.subheader("⚙️ Log Transformasi Data (P3.1)")
        st.dataframe(df_log_transformasi, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("📌 Distribusi Penyebab Offline (Populasi Bersih)")
    dist_penyebab = pd.DataFrame({"Jumlah": off["penyebab"].value_counts()})
    dist_penyebab["Porsi (%)"] = (dist_penyebab["Jumlah"] / len(off) * 100).round(2)
    dist_penyebab["Implikasi"] = dist_penyebab.index.map(
        {
            "Power off": "Perangkat mungkin masih di lokasi pelanggan -> dapat ditarik",
            "Link loss": "Lokasi perangkat tidak pasti",
            "Tidak tercatat": "Tidak dapat ditentukan",
        }
    ).fillna("Lainnya")

    c_p1, c_p2 = st.columns([1.2, 1])
    with c_p1:
        st.dataframe(dist_penyebab.reset_index().rename(columns={"index": "Penyebab"}), use_container_width=True, hide_index=True)
    with c_p2:
        fig_penyebab = px.pie(
            dist_penyebab.reset_index(),
            names="penyebab",
            values="Jumlah",
            title="Proporsi Penyebab Offline",
            hole=0.4,
        )
        st.plotly_chart(fig_penyebab, use_container_width=True)

    st.subheader(f"📄 Eksplorasi Dataset Kandidat ONT >{ambang_hari} Hari ({len(dataset)} SN)")
    f_dist = st.multiselect("Filter District", sorted(dataset["district"].unique()))
    f_cause = st.multiselect("Filter Penyebab", sorted(dataset["penyebab"].unique()))
    df_view = dataset.copy()
    if f_dist:
        df_view = df_view[df_view["district"].isin(f_dist)]
    if f_cause:
        df_view = df_view[df_view["penyebab"].isin(f_cause)]
    st.dataframe(df_view, use_container_width=True, height=350)

# ------------------------------------------------------------------------------
# TAB 3: WILAYAH & DURASI (MODEL M1 - P4)
# ------------------------------------------------------------------------------
with tab3:
    st.subheader(f"📊 Distribusi Durasi Offline & Sebaran Wilayah (>{ambang_hari} Hari)")

    baru_7 = int(dist_durasi.loc[dist_durasi["rentang"] == "<7 hari", "jumlah"].iloc[0])
    st.warning(
        f"**Catatan Operasional:** {baru_7:,} SN ({persen(baru_7 / len(off) * 100 if len(off) else 0)}) baru offline kurang dari 7 hari. "
        "Ini gangguan baru, bukan masalah lama. Pembersihan tidak boleh menyapu seluruh status offline."
    )

    col_m1a, col_m1b = st.columns([1, 1.3])
    with col_m1a:
        st.markdown("**Tabel Distribusi 6 Rentang Durasi**")
        st.dataframe(dist_durasi, use_container_width=True, hide_index=True)
        st.markdown(
            f"- Median durasi kandidat >{ambang_hari} hari: **{G['durasi_hari'].median():.1f} hari**\n"
            f"- Maksimum durasi: **{G['durasi_hari'].max():.1f} hari**"
        )

    with col_m1b:
        st.markdown("**Sebaran ONT >90 Hari per District**")
        st.dataframe(per_district.reset_index(), use_container_width=True, hide_index=True)

    fig_dist = px.bar(
        per_district.reset_index(),
        x="district",
        y=["power_off", "link_loss", "ont_gt90"],
        barmode="group",
        title="Perbandingan ONT >90 Hari, Power Off, dan Link Loss per District",
        labels={"value": "Jumlah ONT", "district": "District", "variable": "Kategori"},
    )
    st.plotly_chart(fig_dist, use_container_width=True)

# ------------------------------------------------------------------------------
# TAB 4: PERFORMA OLT (MODEL M2 - P5)
# ------------------------------------------------------------------------------
with tab4:
    di_atas = int((olt["pct_offline"] > olt["ucl"]).sum())
    di_bawah = int((olt["pct_offline"] < olt["lcl"]).sum())

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total OLT", len(olt))
    m2.metric("OLT Terdampak (>0)", int((olt["gt90"] > 0).sum()), f"Bersih: {int((olt['gt90'] == 0).sum())}")
    m3.metric("Indeks Gini Konsentrasi", f"{gini:.4f}", "Mendekati 1 = sangat terpusat")
    m4.metric("OLT di Atas UCL (SPC)", di_atas, f"p-bar: {persen(p_bar * 100)}", delta_color="inverse")

    st.divider()
    col_p1, col_p2 = st.columns(2)

    # Grafik Pareto Interaktif
    with col_p1:
        nilai_p = urut_olt.values
        kum = np.cumsum(nilai_p) / nilai_p.sum() * 100 if nilai_p.sum() else np.zeros_like(nilai_p)
        fig_pareto = make_subplots(specs=[[{"secondary_y": True}]])
        fig_pareto.add_trace(
            go.Bar(x=urut_olt.index, y=nilai_p, name=f"ONT >{ambang_hari} hari", marker_color="#1F4E79"),
            secondary_y=False,
        )
        fig_pareto.add_trace(
            go.Scatter(x=urut_olt.index, y=kum, name="Kumulatif (%)", line=dict(color="#C00000", width=2)),
            secondary_y=True,
        )
        fig_pareto.add_hline(y=80, line_dash="dash", line_color="grey", secondary_y=True)
        fig_pareto.update_layout(
            title=f"Pareto Konsentrasi ONT >{ambang_hari} Hari per OLT",
            xaxis=dict(showticklabels=False, title="OLT (Diurutkan)"),
            yaxis=dict(title=f"Jumlah ONT >{ambang_hari} hari"),
            yaxis2=dict(title="Kumulatif (%)", range=[0, 105]),
            legend=dict(orientation="h", y=1.12),
        )
        st.plotly_chart(fig_pareto, use_container_width=True)

    # Grafik P-Chart (SPC) Interaktif
    with col_p2:
        o_sort = olt.sort_values("pct_offline", ascending=False).reset_index(drop=True)
        fig_pchart = go.Figure()
        fig_pchart.add_trace(
            go.Scatter(
                x=o_sort.index, y=o_sort["pct_offline"], mode="markers",
                text=o_sort["NE Name"], name="% Offline",
                marker=dict(color="#1F4E79", size=6),
                hovertemplate="<b>%{text}</b><br>% Offline: %{y:.2f}%<extra></extra>",
            )
        )
        fig_pchart.add_trace(go.Scatter(x=o_sort.index, y=o_sort["ucl"], mode="lines", name="UCL", line=dict(color="#C00000", width=1.2)))
        fig_pchart.add_trace(go.Scatter(x=o_sort.index, y=o_sort["lcl"], mode="lines", name="LCL", line=dict(color="#C00000", width=1.2, dash="dot")))
        fig_pchart.add_hline(y=p_bar * 100, line_dash="dash", line_color="#1E6B35", annotation_text=f"p-bar ({p_bar*100:.1f}%)")
        fig_pchart.update_layout(
            title="P-Chart (SPC) Proporsi ONT Offline per OLT",
            xaxis_title="OLT (Diurutkan menurut % Offline)",
            yaxis_title="% Offline",
            legend=dict(orientation="h", y=1.12),
        )
        st.plotly_chart(fig_pchart, use_container_width=True)

    c_o1, c_o2 = st.columns([1, 1.5])
    with c_o1:
        st.subheader("Tabel Konsentrasi Top-N OLT")
        st.dataframe(df_konsentrasi, use_container_width=True, hide_index=True)

    with c_o2:
        st.subheader(f"Daftar OLT Menyimpang di Atas UCL ({di_atas} OLT)")
        st.dataframe(
            olt[olt["pct_offline"] > olt["ucl"]][["NE Name", "total_sn", "offline", "pct_offline", "ucl", "gt90", "skor_masalah"]]
            .sort_values("pct_offline", ascending=False)
            .round(2),
            use_container_width=True,
            hide_index=True,
        )

# ------------------------------------------------------------------------------
# TAB 5: MONITORING STO (MODEL M3 - P6)
# ------------------------------------------------------------------------------
with tab5:
    st.caption(
        "Catatan: 'Pelanggan aktif' adalah proxy operasional (SN berstatus On-line saat snapshot), bukan status penagihan/berlangganan."
    )
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("Jumlah STO", len(sto))
    s2.metric("STO Prioritas Tinggi", int((sto["prioritas"] == "Tinggi").sum()))
    s3.metric("Median % Aktif", persen(med_aktif))
    s4.metric(f"Median ONT >{ambang_hari} Hari", f"{med_gt90:.0f}")

    fig_sto_scatter = px.scatter(
        sto,
        x="pct_aktif",
        y="gt90",
        size="total_sn",
        color="prioritas",
        hover_name="STO",
        color_discrete_map={"Tinggi": "#C00000", "Sedang": "#ED7D31", "Normal": "#2E75B6"},
        title=f"Pemetaan Prioritas STO (% Aktif vs Jumlah ONT >{ambang_hari} Hari)",
        labels={"pct_aktif": "Persentase Aktif (%)", "gt90": f"Jumlah ONT >{ambang_hari} Hari"},
    )
    fig_sto_scatter.add_vline(x=med_aktif, line_dash="dash", line_color="grey")
    fig_sto_scatter.add_hline(y=med_gt90, line_dash="dash", line_color="grey")
    st.plotly_chart(fig_sto_scatter, use_container_width=True)

    pilih_prio = st.multiselect("Filter Prioritas STO", ["Tinggi", "Sedang", "Normal"], default=["Tinggi", "Sedang"])
    sto_view = sto[sto["prioritas"].isin(pilih_prio)] if pilih_prio else sto
    st.dataframe(
        sto_view[["STO", "prioritas", "total_sn", "aktif", "pct_aktif", "gt90", "hemat_bulan"]].round(2),
        use_container_width=True,
        hide_index=True,
    )

# ------------------------------------------------------------------------------
# TAB 6: EKONOMI & SENSITIVITAS (MODEL M4 - P7 & P8)
# ------------------------------------------------------------------------------
with tab6:
    st.subheader("1. Klasifikasi Komponen Biaya per ONT")
    komponen = pd.DataFrame(
        [
            {"Komponen": "Pemeliharaan jaringan akses", "Rp/Bulan": rupiah(c_maint), "Dapat Dihemat": "Tidak", "Alasan": "Serat, ODP, splice tetap terpasang"},
            {"Komponen": "Lisensi dan monitoring NMS", "Rp/Bulan": rupiah(c_lic), "Dapat Dihemat": "Ya", "Alasan": "Biaya per managed element; berhenti bila dikeluarkan"},
            {"Komponen": "Penyusutan perangkat", "Rp/Bulan": rupiah(c_dep), "Dapat Dihemat": "Tidak", "Alasan": "Perangkat fisik tetap ada dan tetap disusutkan"},
            {"Komponen": "Operasional lapangan", "Rp/Bulan": rupiah(c_field), "Dapat Dihemat": "Ya", "Alasan": "Alarm palsu dan kunjungan sia-sia berkurang"},
            {"Komponen": "Biaya trafik / bandwidth", "Rp/Bulan": rupiah(c_traf), "Dapat Dihemat": "Sudah nol", "Alasan": "ONT offline tidak memakai trafik sejak awal"},
        ]
    )
    st.dataframe(komponen, use_container_width=True, hide_index=True)

    col_e1, col_e2 = st.columns(2)
    with col_e1:
        st.subheader("2. Penghematan Operasional (Berulang)")
        st.write(f"- **Jumlah ONT >{ambang_hari} hari:** {N} SN")
        st.write(f"- **Biaya dapat dihemat / ONT:** {rupiah(c_dapat)} ({persen(porsi_hemat)})")
        st.write(f"- **Penghematan per bulan:** {rupiah(hemat_bulan)}")
        st.write(f"- **Penghematan per tahun:** **{rupiah(hemat_tahun)}**")
        st.write(f"- **Biaya tetap yang tetap keluar:** {rupiah(tetap_bulan)} / bulan")

    with col_e2:
        st.subheader("3. Pemulihan Aset (Sekali Saja)")
        st.write(f"- **ONT penyebab Power off:** {n_power} unit")
        st.write(f"- **Target keberhasilan ({persen(sukses_tarik * 100, 0)}):** {unit_tarik:.0f} unit ditarik")
        st.write(f"- **Nilai aset dipulihkan:** {rupiah(nilai_aset)}")
        st.write(f"- **Biaya penarikan ({unit_tarik/unit_per_kunjungan:.0f} kunjungan):** {rupiah(biaya_tarik_total)}")
        st.write(f"- **Manfaat bersih aset:** **{rupiah(aset_net)}**")
        st.caption("Nilai ini bukan kas masuk, melainkan penggantian perangkat yang tidak perlu dibeli lagi.")

    st.divider()
    st.subheader("4. Analisis Sensitivitas (P8)")
    c_s1, c_s2 = st.columns(2)

    with c_s1:
        st.markdown("**Sensitivitas Tarif Biaya Operasional**")
        sens_tarif = pd.DataFrame(
            [
                {"Skenario": "Konservatif (lisensi saja)", "Rp/ONT": c_lic},
                {"Skenario": "Dasar (lisensi + lapangan)", "Rp/ONT": c_dapat},
                {"Skenario": "Tinggi (lapangan penuh)", "Rp/ONT": 35_000},
            ]
        )
        sens_tarif["Hemat/Bulan"] = (sens_tarif["Rp/ONT"] * N).map(rupiah)
        sens_tarif["Hemat/Tahun"] = (sens_tarif["Rp/ONT"] * N * 12).map(rupiah)
        sens_tarif["Rp/ONT"] = sens_tarif["Rp/ONT"].map(rupiah)
        st.dataframe(sens_tarif, use_container_width=True, hide_index=True)

    with c_s2:
        st.markdown("**Sensitivitas Keberhasilan Penarikan Aset**")
        sens_tarik = []
        for rate in [0.30, 0.60, 0.90]:
            u = n_power * rate
            a = u * nilai_perangkat
            bt = (u / unit_per_kunjungan) * biaya_tarik
            sens_tarik.append(
                {
                    "Keberhasilan": persen(rate * 100, 0),
                    "Unit Ditarik": round(u),
                    "Nilai Aset": rupiah(a),
                    "Biaya Tarik": rupiah(bt),
                    "Manfaat Bersih": rupiah(a - bt),
                }
            )
        st.dataframe(pd.DataFrame(sens_tarik), use_container_width=True, hide_index=True)

# ------------------------------------------------------------------------------
# TAB 7: EVALUASI & EKSPOR (P9 - P10)
# ------------------------------------------------------------------------------
with tab7:
    st.subheader("✅ Enam Uji Kewajaran (P9.1 - P9.2)")

    # Hitung Uji U1
    himpunan = {}
    for sh in [sheet_utama] + sheet_pembanding:
        try:
            d2 = bersihkan(muat_sheet(uploaded_file, sh))
            d2 = d2[d2["sn_valid"]].drop_duplicates("sn")
            g2 = d2[(d2["status"] == "Offline") & (d2["durasi_hari"] > ambang_hari)]
            himpunan[sh] = set(g2["sn"])
        except Exception:
            himpunan[sh] = None

    tersedia = {k: v for k, v in himpunan.items() if v is not None}
    acuan = tersedia.get(sheet_utama)
    u1 = all(v == acuan for v in tersedia.values()) if (acuan is not None and len(tersedia) > 0) else False

    kritis = int(((off["durasi_hari"] >= ambang_hari - 0.01) & (off["durasi_hari"] <= ambang_hari + 0.01)).sum())
    lengkap_bersih = 100 - off["durasi_hari"].isna().mean() * 100
    selisih = int((G["biaya_hemat"] + G["biaya_tetap"] - G["biaya_relevan"]).sum())

    daftar_uji = [
        ("U1", "Stabilitas himpunan antar periode", u1, f"{len(acuan) if acuan else 0} SN ({', '.join(tersedia.keys())})"),
        ("U2", "Tidak ada SN tepat di ambang", kritis == 0, f"{kritis} SN di {ambang_hari-0.01:.2f}–{ambang_hari+0.01:.2f} hari"),
        ("U3", "Kelengkapan durasi >= 95%", lengkap_bersih >= 95, persen(lengkap_bersih)),
        ("U4", "Porsi hemat 5%–40%", 5 <= porsi_hemat <= 40, persen(porsi_hemat)),
        ("U5", "Hemat + tetap = relevan", selisih == 0, f"Selisih {selisih}"),
        ("U6", "Unit tarik <= Power off", unit_tarik <= n_power, f"{unit_tarik:.0f} <= {n_power}"),
    ]

    hasil_uji = pd.DataFrame(
        [{"Kode": k, "Uji": u, "Status": "LULUS" if ok else "GAGAL", "Detail": det} for k, u, ok, det in daftar_uji]
    )
    st.dataframe(hasil_uji, use_container_width=True, hide_index=True)

    if all(x[2] for x in daftar_uji):
        st.success("SEMUA UJI KEWAJARAN (U1–U6): **LULUS**")
    else:
        st.error("ADA UJI YANG GAGAL — Tinjau kembali parameter atau fase terkait sebelum menarik kesimpulan.")

    st.subheader("🛡️ Verifikasi Klaim (P9.3)")
    klaim = pd.DataFrame(
        [
            {"Pernyataan": "Pembersihan menghemat biaya operasional", "Status": "SAH", "Alasan": "Biaya per-record berhenti"},
            {"Pernyataan": "Seluruh komponen biaya dapat dihemat", "Status": "TIDAK SAH", "Alasan": "Penyusutan dan serat tetap ada"},
            {"Pernyataan": "Biaya trafik termasuk penghematan", "Status": "TIDAK SAH", "Alasan": "Sudah nol sejak perangkat offline"},
            {"Pernyataan": "Pembersihan menambah pendapatan", "Status": "TIDAK SAH", "Alasan": "Pengurangan biaya bukan pendapatan"},
            {"Pernyataan": "Manfaat aset adalah kas masuk", "Status": "TIDAK SAH", "Alasan": "Berupa penggantian pembelian"},
            {"Pernyataan": "Pelanggan offline berarti berhenti berlangganan", "Status": "TIDAK SAH", "Alasan": "Status perangkat bukan status langganan"},
            {"Pernyataan": "Pembersihan menurunkan retensi pelanggan", "Status": "TIDAK SAH", "Alasan": "Data NMS tidak mengukur retensi"},
        ]
    )
    st.dataframe(klaim, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("📥 Ekspor Dataset CSV (P10)")
    kpi_summary = pd.DataFrame(
        [
            {"kpi": "total_sn", "nilai": TOT},
            {"kpi": "sn_aktif", "nilai": AKTIF},
            {"kpi": "sn_offline", "nilai": OFF},
            {"kpi": "ont_gt90", "nilai": N},
            {"kpi": "pct_gt90_dari_total", "nilai": round(N / TOT * 100, 2)},
            {"kpi": "pct_gt90_dari_offline", "nilai": round(N / OFF * 100, 2) if OFF else 0},
            {"kpi": "jumlah_olt", "nilai": len(olt)},
            {"kpi": "jumlah_sto", "nilai": len(sto)},
            {"kpi": "hemat_bulan", "nilai": hemat_bulan},
            {"kpi": "hemat_tahun", "nilai": hemat_tahun},
            {"kpi": "aset_bersih", "nilai": round(aset_net)},
            {"kpi": "total_manfaat_y1", "nilai": round(total_y1)},
        ]
    )

    d1, d2, d3, d4 = st.columns(4)
    d1.download_button("⬇️ ont_gt90.csv", dataset.round(2).to_csv(index=False).encode("utf-8"), "ont_gt90.csv", "text/csv")
    d2.download_button("⬇️ fact_olt.csv", olt.round(2).to_csv(index=False).encode("utf-8"), "fact_olt.csv", "text/csv")
    d3.download_button("⬇️ fact_sto.csv", sto.round(2).to_csv(index=False).encode("utf-8"), "fact_sto.csv", "text/csv")
    d4.download_button("⬇️ kpi_summary.csv", kpi_summary.to_csv(index=False).encode("utf-8"), "kpi_summary.csv", "text/csv")