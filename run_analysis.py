#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pipeline analisis ONT offline >90 hari — versi headless.

Menggantikan notebook Colab untuk eksekusi otomatis (GitHub Actions / cron).
Tidak ada files.upload() maupun files.download(): masukan dibaca dari path
tetap, keluaran ditulis ke folder data/.

Alur:
    1. Baca Excel NMS (sheet utama + sheet pembanding)
    2. Bersihkan, deduplikasi, parsing durasi
    3. Seleksi ONT >90 hari
    4. Hitung performa OLT, pelanggan aktif per STO, penghematan biaya
    5. Jalankan enam uji kewajaran
    6. Tulis CSV untuk dashboard Streamlit

Pemakaian:
    python pipeline/run_analysis.py
    python pipeline/run_analysis.py --input "data/Datek Project.xlsx" --sheet AGST
    python pipeline/run_analysis.py --snapshot 2026-12-06

Keluaran (di --outdir, default data/):
    ont_gt90.csv, fact_olt.csv, fact_sto.csv, fact_district.csv,
    kpi_summary.csv, agg_distribusi_durasi.csv, agg_parameter_biaya.csv,
    run_manifest.json
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

# --------------------------------------------------------------------- biaya
# ASUMSI. Ubah di sini bila memperoleh data dari tim keuangan.
C_MAINT = 20_000   # pemeliharaan jaringan akses  -> TIDAK dapat dihemat
C_LIC = 5_000      # lisensi & monitoring NMS     -> DAPAT dihemat
C_DEP = 30_000     # penyusutan perangkat         -> TIDAK dapat dihemat
C_FIELD = 15_000   # operasional lapangan         -> DAPAT dihemat
C_TRAF = 45_000    # trafik / bandwidth           -> sudah nol saat offline

NILAI_PERANGKAT = 750_000
BIAYA_TARIK = 150_000
UNIT_PER_KUNJUNGAN = 3
SUKSES_TARIK = 0.60

C_RELEVAN = C_MAINT + C_LIC + C_DEP + C_FIELD
C_DAPAT = C_LIC + C_FIELD
C_TETAP = C_MAINT + C_DEP

# ------------------------------------------------------------------ konstanta
POLA_SN = r"^[A-Z]{4}[0-9A-Z]{8}$"
PREMIUM = {"HG6245N", "AN5261-GPON", "HG6145F1HGU"}
STANDARD = {"HG6145D2", "HG6145E", "HG6145F", "HG6145F1", "HG3141F"}

RENTANG = [(0, 7), (7, 30), (30, 90), (90, 180), (180, 365), (365, 10**9)]
LABEL_RENTANG = ["<7 hari", "7-30 hari", "30-90 hari",
                 "90-180 hari", "180-365 hari", ">365 hari"]


def parse_durasi(nilai):
    """Ubah '24Day20Hour26Min39Sec' menjadi hari desimal."""
    if not isinstance(nilai, str):
        return np.nan
    m = re.match(r"(?:(\d+)Day)?(?:(\d+)Hour)?(?:(\d+)Min)?(?:(\d+)Sec)?", nilai.strip())
    if not m:
        return np.nan
    hari, jam, menit, detik = [int(x) if x else 0 for x in m.groups()]
    return hari + jam / 24 + menit / 1440 + detik / 86400


def klasifikasi_paket(tipe):
    if tipe in PREMIUM:
        return "Premium"
    if tipe in STANDARD:
        return "Standard"
    return "Basic"


def muat_sheet(path, sheet):
    df = pd.read_excel(path, sheet_name=sheet, dtype=str)
    return df.loc[:, [c for c in df.columns if not str(c).startswith("Unnamed")]]


def bersihkan(df):
    d = df.copy()
    d["sn"] = d["ONU Physical Address"].astype(str).str.strip().str.upper()
    d["sn_valid"] = d["sn"].str.match(POLA_SN)
    d["durasi_hari"] = d["ONU Last Offline Duration"].map(parse_durasi)
    d["status"] = d["ONU Online Status"].astype(str).str.strip()
    # fillna HARUS sebelum astype(str) agar NaN ikut terganti
    d["penyebab"] = d["ONU Last Off-line Cause"].fillna("Tidak tercatat").astype(str).str.strip()
    d.loc[d["penyebab"].isin(["nan", "None", ""]), "penyebab"] = "Tidak tercatat"
    d["district"] = (d["DISTRICT"].astype(str)
                     .str.replace("DISTRICT ", "", regex=False).str.strip())
    return d


def tebak_snapshot(path, sheet):
    """Ambil tanggal snapshot dari nilai waktu terbesar pada kolom waktu."""
    try:
        df = pd.read_excel(path, sheet_name=sheet, dtype=str)
        for kol in ("ONU Last Online Time", "ONU Last Offline Time"):
            if kol in df.columns:
                s = pd.to_datetime(df[kol], errors="coerce")
                if s.notna().any():
                    return s.max().date().isoformat()
    except Exception:
        pass
    return datetime.now(timezone.utc).date().isoformat()


def main():
    ap = argparse.ArgumentParser(description="Analisis ONT offline >90 hari (headless)")
    ap.add_argument("--input", default="data/Datek Project.xlsx",
                    help="berkas Excel NMS")
    ap.add_argument("--sheet", default="AGST", help="sheet basis analisis")
    ap.add_argument("--sheet-pembanding", nargs="*", default=["JUNI", "JULI"],
                    help="sheet untuk uji stabilitas")
    ap.add_argument("--threshold", type=int, default=90, help="ambang hari")
    ap.add_argument("--snapshot", default=None,
                    help="tanggal snapshot YYYY-MM-DD; kosong = tebak dari data")
    ap.add_argument("--outdir", default="data", help="folder keluaran")
    ap.add_argument("--strict", action="store_true",
                    help="keluar dengan kode 1 bila ada uji kewajaran gagal")
    args = ap.parse_args()

    masuk = Path(args.input)
    if not masuk.exists():
        print(f"GAGAL: berkas masukan tidak ditemukan: {masuk}", file=sys.stderr)
        return 2

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    snapshot = args.snapshot or tebak_snapshot(masuk, args.sheet)
    print(f"Berkas    : {masuk}")
    print(f"Sheet     : {args.sheet}")
    print(f"Snapshot  : {snapshot}")
    print(f"Keluaran  : {outdir}/")

    # ------------------------------------------------------------- P2/P3
    mentah = muat_sheet(masuk, args.sheet)
    kotor = bersihkan(mentah)
    bersih = kotor[kotor["sn_valid"]].drop_duplicates("sn").copy()

    off = bersih[bersih["status"] == "Offline"]
    G = bersih[(bersih["status"] == "Offline") &
               (bersih["durasi_hari"] > args.threshold)].copy()

    TOT = len(bersih)
    AKTIF = int((bersih["status"] == "On-line").sum())
    OFF = int((bersih["status"] == "Offline").sum())
    N = len(G)

    print(f"Baris mentah {len(kotor)} -> SN unik {TOT} -> >{args.threshold} hari {N}")

    if N == 0:
        print("GAGAL: tidak ada ONT yang memenuhi kriteria. Periksa sheet dan ambang.",
              file=sys.stderr)
        return 3

    # ------------------------------------------------------------- P3 tabel biaya
    G["paket"] = G["ONU Type"].map(klasifikasi_paket)
    G["biaya_relevan"] = C_RELEVAN
    G["biaya_hemat"] = C_DAPAT
    G["biaya_tetap"] = C_TETAP
    G["bisa_ditarik"] = np.where(G["penyebab"] == "Power off", "Ya", "Tidak")
    G["durasi_bucket"] = pd.cut(G["durasi_hari"],
                                bins=[0, 7, 30, 90, 180, 10**9],
                                labels=["<7 hari", "7-30 hari", "30-90 hari", "90-180 hari", ">180 hari"], right=False)
    G = G.sort_values("sn").reset_index(drop=True)

    dataset = G[["sn", "district", "STO", "NE Name", "ONU Type", "paket", "penyebab",
                 "durasi_hari", "durasi_bucket", "biaya_relevan", "biaya_hemat",
                 "biaya_tetap", "bisa_ditarik"]].rename(
        columns={"STO": "sto", "NE Name": "olt", "ONU Type": "onu_type"})
    dataset.insert(0, "snapshot_date", snapshot)

    # ------------------------------------------------------------- P5 OLT
    olt = bersih.groupby("NE Name").agg(
        total_sn=("sn", "size"),
        aktif=("status", lambda x: (x == "On-line").sum()))
    olt["offline"] = olt["total_sn"] - olt["aktif"]
    olt["pct_aktif"] = olt["aktif"] / olt["total_sn"] * 100
    olt["pct_offline"] = olt["offline"] / olt["total_sn"] * 100
    olt["gt90"] = G.groupby("NE Name").size().reindex(olt.index).fillna(0).astype(int)
    olt["pct_gt90"] = olt["gt90"] / olt["total_sn"] * 100
    olt["hemat_bulan"] = (G.groupby("NE Name")["biaya_hemat"].sum()
                          .reindex(olt.index).fillna(0).astype(int))
    olt["skor_masalah"] = (0.6 * olt["pct_offline"] + 0.4 * olt["pct_gt90"]).round(2)

    p_bar = olt["offline"].sum() / olt["total_sn"].sum()
    olt["ucl"] = (p_bar + 3 * np.sqrt(p_bar * (1 - p_bar) / olt["total_sn"])) * 100
    olt["lcl"] = (p_bar - 3 * np.sqrt(p_bar * (1 - p_bar) / olt["total_sn"])).clip(lower=0) * 100
    olt["menyimpang"] = np.select(
        [olt["pct_offline"] > olt["ucl"], olt["pct_offline"] < olt["lcl"]],
        ["Di atas UCL", "Di bawah LCL"], default="Dalam kendali")
    olt["kelas_performa"] = np.select(
        [olt["pct_offline"] > 60, olt["pct_offline"] > 45],
        ["Kritis", "Waspada"], default="Normal")

    olt = olt.sort_values(["gt90", "pct_gt90"], ascending=[False, False]).reset_index()
    olt = olt.rename(columns={"NE Name": "olt"})
    olt.insert(0, "snapshot_date", snapshot)

    # ------------------------------------------------------------- P6 STO
    sto = bersih.groupby("STO").agg(
        total_sn=("sn", "size"),
        aktif=("status", lambda x: (x == "On-line").sum()))
    sto["offline"] = sto["total_sn"] - sto["aktif"]
    sto["pct_aktif"] = sto["aktif"] / sto["total_sn"] * 100
    sto["pct_offline"] = sto["offline"] / sto["total_sn"] * 100
    sto["gt90"] = G.groupby("STO").size().reindex(sto.index).fillna(0).astype(int)
    sto["pct_gt90"] = sto["gt90"] / sto["total_sn"] * 100
    sto["hemat_bulan"] = (G.groupby("STO")["biaya_hemat"].sum()
                          .reindex(sto.index).fillna(0).astype(int))
    sto["prioritas"] = np.select(
        [(sto["pct_aktif"] < 50), (sto["pct_aktif"] < 65)],
        ["Tinggi", "Sedang"], default="Normal")
    sto = sto.sort_values("aktif", ascending=False).reset_index()
    sto = sto.rename(columns={"STO": "sto"})
    sto.insert(0, "snapshot_date", snapshot)

    # ------------------------------------------------------------- district
    dist = bersih.groupby("district").agg(
        total_sn=("sn", "size"),
        aktif=("status", lambda x: (x == "On-line").sum()))
    dist["offline"] = dist["total_sn"] - dist["aktif"]
    dist["pct_aktif"] = dist["aktif"] / dist["total_sn"] * 100
    dist["gt90"] = G.groupby("district").size().reindex(dist.index).fillna(0).astype(int)
    dist["power_off"] = (G[G["penyebab"] == "Power off"].groupby("district").size()
                         .reindex(dist.index).fillna(0).astype(int))
    dist["link_loss"] = (G[G["penyebab"] == "Link loss"].groupby("district").size()
                         .reindex(dist.index).fillna(0).astype(int))
    dist["hemat_bulan"] = (G.groupby("district")["biaya_hemat"].sum()
                           .reindex(dist.index).fillna(0).astype(int))
    dist["porsi"] = (dist["gt90"] / N * 100).round(2)
    dist = dist[["total_sn", "aktif", "offline", "pct_aktif", "gt90",
                 "power_off", "link_loss", "hemat_bulan", "porsi"]]
    dist = dist.sort_values("gt90", ascending=False).reset_index()
    dist.insert(0, "snapshot_date", snapshot)

    # ------------------------------------------------------------- P7 biaya
    hemat_bulan = int(G["biaya_hemat"].sum())
    hemat_tahun = hemat_bulan * 12
    tetap_bulan = int(G["biaya_tetap"].sum())
    relevan_bulan = int(G["biaya_relevan"].sum())
    porsi_hemat = hemat_bulan / relevan_bulan * 100

    n_power = int((G["penyebab"] == "Power off").sum())
    unit_tarik = n_power * SUKSES_TARIK
    nilai_aset = unit_tarik * NILAI_PERANGKAT
    biaya_tarik_total = (unit_tarik / UNIT_PER_KUNJUNGAN) * BIAYA_TARIK
    aset_net = nilai_aset - biaya_tarik_total
    total_y1 = hemat_tahun + aset_net

    # ------------------------------------------------------------- P4 distribusi
    baris = []
    for (lo, hi), lab in zip(RENTANG, LABEL_RENTANG):
        c = int(((off["durasi_hari"] >= lo) & (off["durasi_hari"] < hi)).sum())
        baris.append({"snapshot_date": snapshot, "rentang": lab, "jumlah": c,
                      "porsi": round(c / len(off) * 100, 2),
                      "status": "Dipertahankan" if lo < args.threshold else "Kandidat pembersihan"})
    distribusi = pd.DataFrame(baris)

    # ------------------------------------------------------------- P8 sensitivitas
    parameter = pd.DataFrame([
        {"snapshot_date": snapshot, "skenario": "Konservatif", "rp_per_ont": C_LIC,
         "hemat_bulan": C_LIC * N, "hemat_tahun": C_LIC * N * 12},
        {"snapshot_date": snapshot, "skenario": "Dasar", "rp_per_ont": C_DAPAT,
         "hemat_bulan": C_DAPAT * N, "hemat_tahun": C_DAPAT * N * 12},
        {"snapshot_date": snapshot, "skenario": "Tinggi", "rp_per_ont": 35_000,
         "hemat_bulan": 35_000 * N, "hemat_tahun": 35_000 * N * 12},
    ])

    # ------------------------------------------------------------- P9 uji
    himpunan = {}
    for sh in [args.sheet] + list(args.sheet_pembanding):
        try:
            d2 = bersihkan(muat_sheet(masuk, sh))
            d2 = d2[d2["sn_valid"]].drop_duplicates("sn")
            g2 = d2[(d2["status"] == "Offline") &
                    (d2["durasi_hari"] > args.threshold)]
            himpunan[sh] = set(g2["sn"])
        except Exception as e:
            print(f"  peringatan: sheet {sh} tidak terbaca ({e})")
    acuan = himpunan.get(args.sheet)
    u1 = bool(acuan) and all(v == acuan for v in himpunan.values())

    kritis = int(((off["durasi_hari"] >= 89.99) & (off["durasi_hari"] <= 90.01)).sum())
    lengkap = 100 - off["durasi_hari"].isna().mean() * 100
    selisih = int((G["biaya_hemat"] + G["biaya_tetap"] - G["biaya_relevan"]).sum())

    uji = [
        ("U1", "Stabilitas himpunan antar periode", u1, f"{len(acuan) if acuan else 0} SN"),
        ("U2", "Tidak ada SN tepat di ambang", kritis == 0, f"{kritis} SN"),
        ("U3", "Kelengkapan durasi >= 95%", lengkap >= 95, f"{lengkap:.2f}%"),
        ("U4", "Porsi hemat 5%-40%", 5 <= porsi_hemat <= 40, f"{porsi_hemat:.2f}%"),
        ("U5", "Hemat + tetap = relevan", selisih == 0, f"selisih {selisih}"),
        ("U6", "Unit tarik <= Power off", unit_tarik <= n_power,
         f"{unit_tarik:.0f} <= {n_power}"),
    ]
    semua_lulus = all(x[2] for x in uji)
    for k, nama, ok, det in uji:
        print(f"  {k}: {'LULUS' if ok else 'GAGAL':<6} {nama:<36} {det}")

    # ------------------------------------------------------------- KPI
    kpi = pd.DataFrame([
        {"snapshot_date": snapshot, "kpi": "total_sn", "nilai": TOT},
        {"snapshot_date": snapshot, "kpi": "sn_aktif", "nilai": AKTIF},
        {"snapshot_date": snapshot, "kpi": "sn_offline", "nilai": OFF},
        {"snapshot_date": snapshot, "kpi": "ont_gt90", "nilai": N},
        {"snapshot_date": snapshot, "kpi": "pct_gt90_total", "nilai": round(N / TOT * 100, 2)},
        {"snapshot_date": snapshot, "kpi": "pct_gt90_offline", "nilai": round(N / OFF * 100, 2)},
        {"snapshot_date": snapshot, "kpi": "jumlah_olt", "nilai": len(olt)},
        {"snapshot_date": snapshot, "kpi": "olt_terdampak", "nilai": int((olt["gt90"] > 0).sum())},
        {"snapshot_date": snapshot, "kpi": "jumlah_sto", "nilai": len(sto)},
        {"snapshot_date": snapshot, "kpi": "sto_terdampak", "nilai": int((sto["gt90"] > 0).sum())},
        {"snapshot_date": snapshot, "kpi": "power_off", "nilai": n_power},
        {"snapshot_date": snapshot, "kpi": "hemat_bulan", "nilai": hemat_bulan},
        {"snapshot_date": snapshot, "kpi": "hemat_tahun", "nilai": hemat_tahun},
        {"snapshot_date": snapshot, "kpi": "aset_bersih", "nilai": round(aset_net)},
        {"snapshot_date": snapshot, "kpi": "total_manfaat_y1", "nilai": round(total_y1)},
        {"snapshot_date": snapshot, "kpi": "uji_lulus", "nilai": int(sum(x[2] for x in uji))},
        {"snapshot_date": snapshot, "kpi": "uji_total", "nilai": len(uji)},
    ])

    # ------------------------------------------------------------- tulis
    keluaran = {
        "ont_gt90.csv": dataset,
        "fact_olt.csv": olt,
        "fact_sto.csv": sto,
        "fact_district.csv": dist,
        "kpi_summary.csv": kpi,
        "agg_distribusi_durasi.csv": distribusi,
        "agg_parameter_biaya.csv": parameter,
    }
    for nama, d in keluaran.items():
        d.round(2).to_csv(outdir / nama, index=False)
        print(f"  {nama:<28} {len(d):>5} baris x {d.shape[1]} kolom")

    manifest = {
        "dijalankan_pada": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "snapshot_date": snapshot,
        "berkas_masukan": str(masuk),
        "sheet_utama": args.sheet,
        "sheet_pembanding": list(args.sheet_pembanding),
        "ambang_hari": args.threshold,
        "populasi_sn": TOT,
        "ont_gt90": N,
        "uji": [{"kode": k, "nama": n, "status": "LULUS" if ok else "GAGAL",
                 "detail": det} for k, n, ok, det in uji],
        "semua_uji_lulus": semua_lulus,
        "parameter_biaya": {
            "C_MAINT": C_MAINT, "C_LIC": C_LIC, "C_DEP": C_DEP,
            "C_FIELD": C_FIELD, "C_TRAF": C_TRAF,
            "C_RELEVAN": C_RELEVAN, "C_DAPAT": C_DAPAT, "C_TETAP": C_TETAP,
            "NILAI_PERANGKAT": NILAI_PERANGKAT, "BIAYA_TARIK": BIAYA_TARIK,
            "UNIT_PER_KUNJUNGAN": UNIT_PER_KUNJUNGAN, "SUKSES_TARIK": SUKSES_TARIK,
        },
        "ringkasan": {
            "hemat_bulan": hemat_bulan, "hemat_tahun": hemat_tahun,
            "aset_bersih": round(aset_net), "total_manfaat_y1": round(total_y1),
        },
    }
    (outdir / "run_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  {'run_manifest.json':<28} ringkasan eksekusi")

    print()
    if semua_lulus:
        print(f"SELESAI — semua uji lulus. {N} ONT >{args.threshold} hari, "
              f"hemat Rp {hemat_tahun:,}/tahun")
        return 0
    print("SELESAI DENGAN PERINGATAN — ada uji yang gagal.", file=sys.stderr)
    return 1 if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())