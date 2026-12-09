"""
analisis_inferensia.py — Pengujian hipotesis untuk dashboard Phimart (SciPy).

Seluruh angka dihitung dari database pada saat permintaan (mengikuti filter aktif).
Tidak ada hasil yang ditulis tangan.

Pemilihan metode (bukan menjalankan semua metode):
  Uji beda >2 kelompok:
    1. Normalitas per kelompok: Shapiro-Wilk (n <= 5000) atau D'Agostino-Pearson K² (n > 5000).
    2. Homogenitas varians: Levene (center=median / Brown-Forsythe, tahan terhadap non-normal).
    3. Keputusan:
         semua normal & varians homogen  -> One-Way ANOVA       (+ Tukey HSD bila signifikan)
         semua normal & varians tidak homogen -> Welch ANOVA    (+ Games-Howell bila signifikan)
         ada kelompok tidak normal         -> Kruskal-Wallis    (+ Dunn-Bonferroni bila signifikan)
  Uji hubungan dua variabel numerik:
         keduanya normal & hubungan linear -> Pearson, selain itu -> Spearman.

Jalankan mandiri:  python analisis_inferensia.py
"""
from __future__ import annotations

import os
import sys
from itertools import combinations

import numpy as np
import pandas as pd
from scipy import stats

import data_service as ds

ALPHA = float(os.getenv("PHIMART_ALPHA", "0.05"))
_cache: dict[str, dict] = {}


# ---------------------------------------------------------------------------
# Utilitas statistik
# ---------------------------------------------------------------------------
def normality(x: np.ndarray, alpha: float) -> dict:
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 8:
        return {"metode": "tidak dapat diuji (n < 8)", "n": n, "stat": None, "p": None, "normal": None}
    if np.ptp(x) == 0:
        return {"metode": "data konstan", "n": n, "stat": None, "p": None, "normal": False}
    if n <= 5000:
        s, p = stats.shapiro(x)
        m = "Shapiro-Wilk"
    else:
        s, p = stats.normaltest(x)
        m = "D'Agostino-Pearson K²"
    return {"metode": m, "n": n, "stat": float(s), "p": float(p), "normal": bool(p > alpha),
            "skewness": float(stats.skew(x)), "kurtosis": float(stats.kurtosis(x))}


def welch_anova(groups: list[np.ndarray]) -> tuple[float, float, float, float]:
    k = len(groups)
    n = np.array([len(g) for g in groups], dtype=float)
    m = np.array([np.mean(g) for g in groups])
    v = np.array([np.var(g, ddof=1) for g in groups])
    w = n / v
    W = w.sum()
    mw = (w * m).sum() / W
    A = (w * (m - mw) ** 2).sum() / (k - 1)
    tmp = ((1 - w / W) ** 2 / (n - 1)).sum()
    B = 1 + 2 * (k - 2) / (k ** 2 - 1) * tmp
    F = A / B
    df1, df2 = k - 1, (k ** 2 - 1) / (3 * tmp)
    return float(F), float(stats.f.sf(F, df1, df2)), float(df1), float(df2)


def games_howell(groups, names, alpha):
    k = len(groups)
    out = []
    for i, j in combinations(range(k), 2):
        a, b = groups[i], groups[j]
        na, nb = len(a), len(b)
        va, vb = np.var(a, ddof=1) / na, np.var(b, ddof=1) / nb
        diff = np.mean(a) - np.mean(b)
        se = np.sqrt(va + vb)
        t = abs(diff) / se
        df = (va + vb) ** 2 / (va ** 2 / (na - 1) + vb ** 2 / (nb - 1))
        p = float(stats.studentized_range.sf(t * np.sqrt(2), k, df))
        out.append({"a": names[i], "b": names[j], "selisih": float(diff), "stat": float(t), "p": min(p, 1.0),
                    "signifikan": bool(p < alpha)})
    return out


def dunn_bonferroni(groups, names, alpha):
    allv = np.concatenate(groups)
    N = len(allv)
    ranks = stats.rankdata(allv)
    _, counts = np.unique(allv, return_counts=True)
    tie = (counts ** 3 - counts).sum() / (12 * (N - 1))
    idx = np.cumsum([0] + [len(g) for g in groups])
    mean_r = [ranks[idx[i]:idx[i + 1]].mean() for i in range(len(groups))]
    m = len(groups) * (len(groups) - 1) / 2
    out = []
    for i, j in combinations(range(len(groups)), 2):
        ni, nj = len(groups[i]), len(groups[j])
        se = np.sqrt((N * (N + 1) / 12 - tie) * (1 / ni + 1 / nj))
        z = (mean_r[i] - mean_r[j]) / se
        p = min(1.0, 2 * stats.norm.sf(abs(z)) * m)
        out.append({"a": names[i], "b": names[j], "selisih": float(mean_r[i] - mean_r[j]), "stat": float(z),
                    "p": float(p), "signifikan": bool(p < alpha)})
    return out


def tukey(groups, names, alpha):
    res = stats.tukey_hsd(*groups)
    out = []
    for i, j in combinations(range(len(groups)), 2):
        p = float(res.pvalue[i, j])
        out.append({"a": names[i], "b": names[j], "selisih": float(np.mean(groups[i]) - np.mean(groups[j])),
                    "stat": float(res.statistic[i, j]), "p": p, "signifikan": bool(p < alpha)})
    return out


def describe_groups(groups, names):
    out = []
    for g, nm in zip(groups, names):
        g = np.asarray(g, dtype=float)
        q = np.percentile(g, [0, 25, 50, 75, 100]).tolist()
        out.append({"kelompok": nm, "n": int(len(g)), "mean": float(g.mean()), "std": float(g.std(ddof=1)) if len(g) > 1 else 0.0,
                    "median": float(q[2]), "q": [float(v) for v in q]})
    return out


def eta_label(v: float) -> str:
    return "sangat kecil" if v < 0.01 else "kecil" if v < 0.06 else "sedang" if v < 0.14 else "besar"


def rho_label(r: float) -> str:
    a = abs(r)
    return "sangat lemah" if a < 0.1 else "lemah" if a < 0.3 else "sedang" if a < 0.5 else "kuat"


def fmt_p(p):
    return "< 0.001" if p is not None and p < 0.001 else (f"{p:.4f}" if p is not None else "-")


def compare_groups(groups: list[np.ndarray], names: list[str], alpha: float) -> dict:
    """Memilih dan menjalankan SATU uji beda berdasarkan hasil uji asumsi."""
    norm = [dict(normality(g, alpha), kelompok=nm) for g, nm in zip(groups, names)]
    lev_s, lev_p = stats.levene(*groups, center="median")
    all_normal = all(n["normal"] for n in norm)
    homogen = lev_p > alpha
    asumsi = [{"uji": f"Normalitas {n['kelompok']} ({n['metode']})", "stat": n["stat"], "p": n["p"],
               "terpenuhi": n["normal"]} for n in norm]
    asumsi.append({"uji": "Homogenitas varians (Levene, center=median)", "stat": float(lev_s), "p": float(lev_p),
                   "terpenuhi": bool(homogen)})
    N = sum(len(g) for g in groups)
    k = len(groups)
    if all_normal and homogen:
        F, p = stats.f_oneway(*groups)
        allv = np.concatenate(groups)
        ssb = sum(len(g) * (np.mean(g) - allv.mean()) ** 2 for g in groups)
        sst = ((allv - allv.mean()) ** 2).sum()
        eff = float(ssb / sst) if sst else 0.0
        res = {"metode": "One-Way ANOVA", "stat_nama": "F", "stat": float(F), "df": f"({k - 1}, {N - k})", "p": float(p),
               "alasan": "Semua kelompok lolos uji normalitas dan varians homogen (Levene), sehingga asumsi ANOVA klasik terpenuhi.",
               "efek_nama": "η² (eta squared)", "efek": eff, "efek_label": eta_label(eff)}
        posthoc_fn, ph_name = tukey, "Tukey HSD"
    elif all_normal:
        F, p, d1, d2 = welch_anova(groups)
        allv = np.concatenate(groups)
        ssb = sum(len(g) * (np.mean(g) - allv.mean()) ** 2 for g in groups)
        sst = ((allv - allv.mean()) ** 2).sum()
        eff = float(ssb / sst) if sst else 0.0
        res = {"metode": "Welch ANOVA", "stat_nama": "F (Welch)", "stat": F, "df": f"({d1:.0f}, {d2:.1f})", "p": p,
               "alasan": "Data tiap kelompok berdistribusi normal, tetapi varians tidak homogen (Levene signifikan). "
                         "Welch ANOVA tidak mengasumsikan varians sama.",
               "efek_nama": "η² (eta squared)", "efek": eff, "efek_label": eta_label(eff)}
        posthoc_fn, ph_name = games_howell, "Games-Howell"
    else:
        H, p = stats.kruskal(*groups)
        eff = float(max(0.0, (H - k + 1) / (N - k))) if N > k else 0.0
        bad = [n["kelompok"] for n in norm if n["normal"] is False]
        res = {"metode": "Kruskal-Wallis", "stat_nama": "H", "stat": float(H), "df": f"{k - 1}", "p": float(p),
               "alasan": f"Asumsi normalitas tidak terpenuhi pada kelompok: {', '.join(bad)}. Kruskal-Wallis "
                         f"(nonparametrik, berbasis peringkat) tidak memerlukan normalitas.",
               "efek_nama": "ε² (epsilon squared)", "efek": eff, "efek_label": eta_label(eff)}
        posthoc_fn, ph_name = dunn_bonferroni, "Dunn (koreksi Bonferroni)"
    res["asumsi"] = asumsi
    res["signifikan"] = bool(res["p"] < alpha)
    res["posthoc_metode"] = ph_name if res["signifikan"] else None
    res["posthoc"] = posthoc_fn(groups, names, alpha) if res["signifikan"] and k > 2 else []
    res["deskriptif"] = describe_groups(groups, names)
    res["N"] = int(N)
    return res


def _skip(judul, alasan):
    return {"judul": judul, "status": "tidak_dapat_diuji", "alasan_tidak_diuji": alasan}


def _decision(res, alpha):
    return ("Tolak H0" if res["signifikan"] else "Gagal menolak H0") + \
           f" (p = {fmt_p(res['p'])} {'<' if res['signifikan'] else '≥'} α = {alpha})"


# ---------------------------------------------------------------------------
# Uji 1 — Nilai penjualan harian antar cabang
# ---------------------------------------------------------------------------
def uji_cabang(f, alpha):
    judul = "Perbedaan nilai penjualan harian antar cabang"
    w, p = f.where()
    d = ds.q(f"""SELECT kode_cabang, tanggal, TOTAL(nilai_penjualan) AS nilai FROM agg_produk_harian {w}
                 GROUP BY kode_cabang, tanggal""", p)
    d = ds._attach_names(d)
    grp = [(nm, g["nilai"].to_numpy(float)) for nm, g in d.groupby("nama_cabang")]
    grp = [(nm, g) for nm, g in grp if len(g) >= 8]
    if len(grp) < 2:
        return _skip(judul, "Filter aktif menyisakan kurang dari 2 cabang dengan ≥ 8 hari data.")
    names, groups = [g[0] for g in grp], [g[1] for g in grp]
    r = compare_groups(groups, names, alpha)
    desc = sorted(r["deskriptif"], key=lambda x: -x["mean"])
    top, low = desc[0], desc[-1]
    gap = (top["mean"] - low["mean"]) / low["mean"] * 100 if low["mean"] else 0
    if r["signifikan"]:
        interp = (f"Terdapat perbedaan nilai penjualan harian yang signifikan antar cabang. Rata-rata tertinggi "
                  f"{top['kelompok']} (Rp {top['mean']:,.0f}/hari), terendah {low['kelompok']} (Rp {low['mean']:,.0f}/hari), "
                  f"selisih {gap:.2f}%. Ukuran efek {r['efek_nama']} = {r['efek']:.4f} ({r['efek_label']}).")
        impl = ("Perbedaan antarcabang nyata secara statistik. Ukuran efek menentukan apakah selisihnya cukup besar "
                "untuk alokasi stok atau promosi yang berbeda per cabang.")
    else:
        interp = (f"Tidak ada bukti perbedaan nilai penjualan harian antar cabang. Rata-rata harian berkisar "
                  f"Rp {low['mean']:,.0f} – Rp {top['mean']:,.0f} (selisih {gap:.2f}%), dan perbedaan ini konsisten "
                  f"dengan variasi acak harian. Ukuran efek {r['efek_nama']} = {r['efek']:.4f} ({r['efek_label']}).")
        impl = ("Ketiga cabang aktif dapat diperlakukan setara dalam perencanaan target penjualan harian. "
                "Peringkat cabang pada grafik Overview tidak menunjukkan keunggulan kinerja yang nyata.")
    return {**r, "judul": judul, "status": "ok",
            "pertanyaan": "Apakah rata-rata/sebaran nilai penjualan harian berbeda antar cabang?",
            "unit": "Nilai penjualan per cabang per hari (Rp). Satu observasi = satu cabang-hari.",
            "H0": "Distribusi (rata-rata) nilai penjualan harian sama untuk semua cabang.",
            "H1": "Minimal satu cabang memiliki distribusi (rata-rata) nilai penjualan harian yang berbeda.",
            "alpha": alpha, "keputusan": _decision(r, alpha), "interpretasi": interp, "implikasi": impl,
            "keterbatasan": [f"Hanya {len(groups)} cabang yang memiliki transaksi; hasil tidak dapat digeneralisasi ke "
                             f"{len(ds.master()['cabang'])} cabang terdaftar.",
                             "Observasi harian dalam satu cabang berurutan waktu sehingga mungkin tidak sepenuhnya independen (autokorelasi)."]}


# ---------------------------------------------------------------------------
# Uji 2 — Nilai penjualan harian antar hari dalam seminggu
# ---------------------------------------------------------------------------
def uji_hari(f, alpha):
    judul = "Perbedaan nilai penjualan harian antar hari dalam seminggu"
    w, p = f.where()
    d = ds.q(f"SELECT tanggal, TOTAL(nilai_penjualan) AS nilai FROM agg_produk_harian {w} GROUP BY tanggal", p)
    if len(d) < 30:
        return _skip(judul, "Rentang tanggal terlalu pendek (< 30 hari) untuk membandingkan 7 hari.")
    d["dow"] = pd.to_datetime(d["tanggal"]).dt.dayofweek
    grp = [(ds.HARI_ID[i], g["nilai"].to_numpy(float)) for i, g in d.groupby("dow")]
    grp = [(nm, g) for nm, g in grp if len(g) >= 3]
    if len(grp) < 2:
        return _skip(judul, "Kurang dari 2 hari dalam seminggu dengan data yang cukup.")
    names, groups = [g[0] for g in grp], [g[1] for g in grp]
    r = compare_groups(groups, names, alpha)
    desc = sorted(r["deskriptif"], key=lambda x: -x["mean"])
    top, low = desc[0], desc[-1]
    if r["signifikan"]:
        interp = (f"Nilai penjualan harian berbeda signifikan antar hari. Tertinggi pada {top['kelompok']} "
                  f"(rata-rata Rp {top['mean']:,.0f}), terendah {low['kelompok']} (Rp {low['mean']:,.0f}). "
                  f"Efek {r['efek_nama']} = {r['efek']:.4f} ({r['efek_label']}).")
        impl = "Pola mingguan dapat dipakai untuk menjadwalkan kasir dan pengisian stok per hari."
    else:
        interp = (f"Tidak ada bukti perbedaan nilai penjualan antar hari dalam seminggu. Rata-rata harian berkisar "
                  f"Rp {low['mean']:,.0f} ({low['kelompok']}) – Rp {top['mean']:,.0f} ({top['kelompok']}). "
                  f"Efek {r['efek_nama']} = {r['efek']:.4f} ({r['efek_label']}).")
        impl = ("Data tidak mendukung penjadwalan kasir atau stok yang dibedakan per hari (misalnya menambah kasir "
                "di akhir pekan). Alokasi yang merata antarhari konsisten dengan data.")
    return {**r, "judul": judul, "status": "ok",
            "pertanyaan": "Apakah nilai penjualan harian berbeda menurut hari (Senin–Minggu)?",
            "unit": "Total nilai penjualan per tanggal (Rp) untuk cabang yang terfilter. Satu observasi = satu hari.",
            "H0": "Distribusi nilai penjualan harian sama untuk semua hari dalam seminggu.",
            "H1": "Minimal satu hari dalam seminggu memiliki distribusi nilai penjualan yang berbeda.",
            "alpha": alpha, "keputusan": _decision(r, alpha), "interpretasi": interp, "implikasi": impl,
            "keterbatasan": ["Data hanya mencakup satu tahun (2008); tidak ada informasi hari libur nasional.",
                             "Setiap hari dalam seminggu hanya memiliki ±52 observasi."]}


# ---------------------------------------------------------------------------
# Uji 3 — Jumlah pembelian per baris antar kategori
# ---------------------------------------------------------------------------
def uji_kategori(f, alpha):
    judul = "Perbedaan jumlah pembelian per baris transaksi antar kategori"
    w, p = f.where()
    d = ds.q(f"""SELECT kode_kategori, jumlah_pembelian, COUNT(*) AS n FROM fact_penjualan {w}
                 GROUP BY kode_kategori, jumlah_pembelian""", p)
    d = ds._attach_names(d)
    grp = []
    for nm, g in d.groupby("nama_kategori"):
        arr = np.repeat(g["jumlah_pembelian"].to_numpy(float), g["n"].to_numpy(int))
        if len(arr) >= 8:
            grp.append((nm, arr))
    if len(grp) < 2:
        return _skip(judul, "Filter aktif menyisakan kurang dari 2 kategori.")
    names, groups = [g[0] for g in grp], [g[1] for g in grp]
    r = compare_groups(groups, names, alpha)
    desc = r["deskriptif"]
    rng = ", ".join(f"{x['kelompok']}: median {x['median']:.0f}, rata-rata {x['mean']:.2f}" for x in desc)
    if r["signifikan"]:
        interp = (f"Jumlah pembelian per baris berbeda signifikan antar kategori ({rng}). Dengan N = {r['N']:,} baris, "
                  f"selisih kecil pun dapat signifikan; ukuran efek {r['efek_nama']} = {r['efek']:.5f} "
                  f"({r['efek_label']}) lebih menentukan relevansi praktisnya.")
        impl = ("Bila efek sangat kecil, perbedaan ini tidak cukup untuk dijadikan dasar kebijakan ukuran kemasan "
                "atau promosi bundling per kategori.")
    else:
        interp = (f"Tidak ada bukti perbedaan jumlah pembelian per baris antar kategori ({rng}). "
                  f"Ukuran efek {r['efek_nama']} = {r['efek']:.5f} ({r['efek_label']}).")
        impl = ("Pola kuantitas per transaksi serupa di semua kategori. Perbedaan nilai antarkategori berasal dari harga "
                "dan jumlah produk, bukan dari ukuran pembelian per transaksi.")
    return {**r, "judul": judul, "status": "ok",
            "pertanyaan": "Apakah banyaknya unit jual yang dibeli dalam satu baris transaksi berbeda antar kategori?",
            "unit": "jumlah_pembelian per baris detail (unit jual produk). Dibandingkan sebagai skor, bukan dijumlahkan lintas satuan.",
            "H0": "Distribusi jumlah pembelian per baris sama untuk semua kategori.",
            "H1": "Minimal satu kategori memiliki distribusi jumlah pembelian per baris yang berbeda.",
            "alpha": alpha, "keputusan": _decision(r, alpha), "interpretasi": interp, "implikasi": impl,
            "keterbatasan": ["Kategori berisi produk dengan satuan berbeda (kg, btl, bks, dst.). Uji ini membandingkan "
                             "banyaknya unit jual per baris, bukan berat/volume fisik.",
                             "Tidak ada nomor nota, sehingga baris dalam satu nota yang sama tidak dapat dikelompokkan.",
                             "jumlah_pembelian berupa bilangan bulat 1–20 (diskret), sehingga uji normalitas hampir pasti gagal."]}


# ---------------------------------------------------------------------------
# Uji 4 — Korelasi harga vs kuantitas (dalam produk yang sama)
# ---------------------------------------------------------------------------
def uji_harga_kuantitas(f, alpha):
    judul = "Hubungan harga berlaku dengan kuantitas pembelian harian"
    w, p = f.where()
    d = ds.q(f"""SELECT kode_produk, kode_cabang, tanggal, TOTAL(jumlah) AS jumlah, TOTAL(n_baris) AS baris,
                        TOTAL(nilai_penjualan)/TOTAL(jumlah) AS harga
                 FROM agg_produk_harian {w} GROUP BY kode_produk, kode_cabang, tanggal""", p)
    d = d[d["jumlah"] > 0]
    if len(d) < 30:
        return _skip(judul, "Observasi produk-cabang-hari kurang dari 30.")
    d["q_per_baris"] = d["jumlah"] / d["baris"]

    def z(s):
        sd = s.std(ddof=0)
        return (s - s.mean()) / sd if sd > 0 else s * np.nan
    g = d.groupby(["kode_produk", "kode_cabang"])
    d["z_harga"] = g["harga"].transform(z)
    d["z_qty"] = g["q_per_baris"].transform(z)
    d = d.dropna(subset=["z_harga", "z_qty"])
    if len(d) < 30:
        return _skip(judul, "Harga tidak bervariasi dalam produk-cabang pada filter ini.")
    x, y = d["z_harga"].to_numpy(), d["z_qty"].to_numpy()
    nx, ny = normality(x, alpha), normality(y, alpha)
    asumsi = [{"uji": f"Normalitas z-harga ({nx['metode']})", "stat": nx["stat"], "p": nx["p"], "terpenuhi": nx["normal"]},
              {"uji": f"Normalitas z-kuantitas per baris ({ny['metode']})", "stat": ny["stat"], "p": ny["p"], "terpenuhi": ny["normal"]}]
    if nx["normal"] and ny["normal"]:
        rr, pp = stats.pearsonr(x, y)
        metode, alasan, nama = "Korelasi Pearson", "Kedua variabel lolos uji normalitas.", "r"
    else:
        rr, pp = stats.spearmanr(x, y)
        metode, nama = "Korelasi Spearman", "ρ (rho)"
        alasan = ("Minimal satu variabel tidak normal (kuantitas per baris bersifat diskret), sehingga dipakai korelasi "
                  "peringkat Spearman yang tidak mengasumsikan normalitas dan hubungan linear.")
    res = {"metode": metode, "stat_nama": nama, "stat": float(rr), "df": f"{len(x) - 2}", "p": float(pp),
           "alasan": alasan, "asumsi": asumsi, "signifikan": bool(pp < alpha),
           "efek_nama": f"|{nama}|", "efek": abs(float(rr)), "efek_label": rho_label(rr), "posthoc": [],
           "posthoc_metode": None, "N": int(len(x))}
    # sampel scatter (diagregasi ke bin agar ringan di frontend)
    bins = pd.cut(d["z_harga"], bins=np.linspace(-3, 3, 25))
    sc = d.groupby(bins, observed=True)["z_qty"].agg(["mean", "count"]).reset_index()
    sc["x"] = sc["z_harga"].apply(lambda iv: float(iv.mid))
    res["scatter_bin"] = [{"x": float(a), "y": float(b), "n": int(c)} for a, b, c in zip(sc["x"], sc["mean"], sc["count"])]
    arah = "negatif" if rr < 0 else "positif"
    if res["signifikan"]:
        interp = (f"Terdapat hubungan {arah} yang signifikan namun {res['efek_label']} antara harga dan kuantitas per baris "
                  f"({nama} = {rr:.4f}). Saat harga suatu produk lebih tinggi dari rata-ratanya sendiri, kuantitas per baris "
                  f"cenderung {'lebih rendah' if rr < 0 else 'lebih tinggi'}.")
        impl = ("Bila korelasinya sangat lemah, perubahan harga harian praktis tidak menggeser volume. Penyesuaian harga "
                "berdampak terutama pada nilai penjualan, bukan pada kuantitas.")
    else:
        interp = (f"Tidak ada bukti hubungan antara fluktuasi harga dan kuantitas per baris ({nama} = {rr:.4f}, "
                  f"{res['efek_label']}).")
        impl = ("Dalam rentang fluktuasi harga yang terjadi, kuantitas pembelian tidak merespons harga (tidak tampak "
                "elastis). Kenaikan harga harian tidak terlihat menurunkan volume, tetapi kesimpulan ini hanya berlaku "
                "dalam rentang harga historis.")
    return {**res, "judul": judul, "status": "ok",
            "pertanyaan": "Apakah kuantitas yang dibeli turun ketika harga produk sedang tinggi?",
            "unit": "Produk-cabang-hari. Harga dan kuantitas per baris distandardisasi (z-score) di dalam setiap "
                    "produk-cabang agar perbedaan level harga antarproduk tidak menciptakan korelasi semu.",
            "H0": "Tidak ada hubungan monotonik antara harga berlaku dan kuantitas per baris (ρ = 0).",
            "H1": "Ada hubungan monotonik antara harga berlaku dan kuantitas per baris (ρ ≠ 0).",
            "alpha": alpha, "keputusan": _decision(res, alpha), "interpretasi": interp, "implikasi": impl,
            "deskriptif": [],
            "keterbatasan": ["Korelasi tidak membuktikan sebab-akibat.",
                             "Kuantitas diukur sebagai jumlah_pembelian per baris (unit jual) agar banyaknya baris "
                             "per hari tidak memengaruhi hasil.",
                             "Harga yang dipakai adalah harga berlaku as-of tanggal transaksi dari ms_harga_harian."]}


def run_all(f, alpha: float = ALPHA) -> dict:
    key = f.key() + str(alpha)
    if key in _cache:
        return _cache[key]
    tests = []
    for fn in (uji_cabang, uji_hari, uji_kategori, uji_harga_kuantitas):
        try:
            tests.append(fn(f, alpha))
        except Exception as e:  # tampilkan error secara jelas, jangan disembunyikan
            tests.append({"judul": fn.__name__, "status": "error", "alasan_tidak_diuji": f"{type(e).__name__}: {e}"})
    out = {"alpha": alpha, "filter": f.describe(), "uji": tests,
           "catatan_umum": [
               "Tidak ada kolom nomor nota. 437.724 baris adalah baris detail penjualan, bukan jumlah transaksi unik.",
               "Uji beda memakai unit harian (cabang-hari atau hari) agar ribuan baris detail tidak diperlakukan "
               "sebagai observasi independen (pseudo-replikasi).",
               "Metode dipilih otomatis dari hasil uji asumsi. Jika filter berubah, metode yang terpilih dapat berubah.",
               "Profit tidak diuji karena definisi biaya_cabang belum dipastikan."]}
    for t in tests:
        if t.get("status") == "ok" and t.get("signifikan") and t.get("posthoc") \
                and not any(x["signifikan"] for x in t["posthoc"]):
            t["interpretasi"] += (f" Namun uji lanjut {t['posthoc_metode']} tidak menemukan satu pun pasangan yang berbeda "
                                  f"signifikan setelah koreksi perbandingan berganda, sehingga bukti perbedaannya lemah.")
        for fld in ("interpretasi", "implikasi", "keputusan", "alasan"):
            if isinstance(t.get(fld), str):
                t[fld] = ds.idn(t[fld])
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = out
    return out


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(errors="replace")  # konsol Windows non-UTF-8
        except Exception:
            pass
    from werkzeug.datastructures import MultiDict
    res = run_all(ds.Filters(MultiDict()))
    for t in res["uji"]:
        print("=" * 80)
        print(t["judul"], "|", t.get("status"))
        if t.get("status") != "ok":
            print(" ", t.get("alasan_tidak_diuji"))
            continue
        for a in t["asumsi"]:
            print(f"  asumsi: {a['uji']}: stat={a['stat']}, p={a['p']}, ok={a['terpenuhi']}")
        print(f"  metode: {t['metode']} -> {t['stat_nama']}={t['stat']:.4f}, df={t['df']}, p={t['p']:.6g}")
        print(f"  efek: {t['efek_nama']}={t['efek']:.5f} ({t['efek_label']})")
        print("  keputusan:", t["keputusan"])
        print("  interpretasi:", t["interpretasi"])
        for ph in t["posthoc"]:
            print("   posthoc:", ph)
