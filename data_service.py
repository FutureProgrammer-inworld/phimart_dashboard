"""
data_service.py — Koneksi SQLite (SQLAlchemy) dan seluruh fungsi agregasi dashboard.

Prinsip:
* Semua agregasi dilakukan di SQLite/Pandas di backend; frontend hanya menerima hasil ringkas.
* Grafik umum memakai tabel agg_produk_harian (grain: tanggal x cabang x produk),
  analisis kasir & tabel detail memakai fact_penjualan (grain: baris detail).
* Nilai penjualan = jumlah_pembelian x harga_berlaku_cabang, dengan harga dipilih berdasarkan
  kode_produk + kode_cabang + tgl_berlaku terakhir yang <= tgl_transaksi (dibangun oleh importer).
* Kuantitas TIDAK pernah dijumlahkan lintas kode_satuan.
* Profit final TIDAK dihitung karena definisi biaya_cabang belum dipastikan; yang ditampilkan
  hanya margin kotor indikatif (harga - modal) dengan label jelas.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, event, text

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("PHIMART_DB_PATH", BASE_DIR / "data" / "phi_minimart.db"))
COORD_PATH = BASE_DIR / "data" / "koordinat_kota.csv"

BULAN_ID = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
HARI_ID = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]

_engine = None


def engine():
    global _engine
    if _engine is None:
        _engine = create_engine(f"sqlite:///{DB_PATH.as_posix()}", future=True)

        @event.listens_for(_engine, "connect")
        def _pragma(dbapi_con, _):
            cur = dbapi_con.cursor()
            cur.execute("PRAGMA query_only=ON")      # dashboard hanya membaca
            cur.execute("PRAGMA temp_store=MEMORY")
            cur.execute("PRAGMA cache_size=-64000")
            cur.close()
    return _engine


def q(sql: str, params: dict | None = None) -> pd.DataFrame:
    with engine().connect() as con:
        return pd.read_sql(text(sql), con, params=params or {})


def scalar(sql: str, params: dict | None = None):
    with engine().connect() as con:
        return con.execute(text(sql), params or {}).scalar()


def bulan_label(b: str) -> str:
    y, m = b.split("-")
    return f"{BULAN_ID[int(m) - 1]} {y}"


_NUM_RE = re.compile(r"\d[\d,]*\.\d+|\d{1,3}(?:,\d{3})+")


def idn(text: str) -> str:
    """Ubah angka berformat Inggris (1,234.5) di dalam teks menjadi format Indonesia (1.234,5)."""
    return _NUM_RE.sub(lambda m: m.group(0).translate(str.maketrans(",.", ".,")), text)


def _clean(v):
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return None if np.isnan(v) else float(v)
    return v


def records(df: pd.DataFrame) -> list[dict]:
    return [{k: _clean(v) for k, v in r.items()} for r in df.to_dict("records")]


# ---------------------------------------------------------------------------
# Filter
# ---------------------------------------------------------------------------
class Filters:
    LIST_KEYS = {"cabang": "kode_cabang", "kategori": "kode_kategori",
                 "produk": "kode_produk", "satuan": "kode_satuan"}

    def __init__(self, args):
        self.start = (args.get("start") or "").strip() or None
        self.end = (args.get("end") or "").strip() or None
        self.lists = {}
        for key in self.LIST_KEYS:
            raw = args.get(key) or ""
            vals = [v.strip() for v in raw.split(",") if v.strip()]
            if vals:
                self.lists[key] = vals
        for d in (self.start, self.end):
            if d and not (len(d) == 10 and d[4] == "-" and d[7] == "-"):
                raise ValueError(f"Format tanggal tidak valid: {d} (gunakan YYYY-MM-DD)")

    def where(self, alias: str = "", skip: tuple = ()) -> tuple[str, dict]:
        p = f"{alias}." if alias else ""
        clauses, params = [], {}
        if self.start and "tanggal" not in skip:
            clauses.append(f"{p}tanggal >= :start")
            params["start"] = self.start
        if self.end and "tanggal" not in skip:
            clauses.append(f"{p}tanggal <= :end")
            params["end"] = self.end
        for key, col in self.LIST_KEYS.items():
            if key in self.lists and key not in skip:
                names = []
                for i, v in enumerate(self.lists[key]):
                    names.append(f":{key}{i}")
                    params[f"{key}{i}"] = v
                clauses.append(f"{p}{col} IN ({','.join(names)})")
        return ("WHERE " + " AND ".join(clauses)) if clauses else "", params

    def key(self) -> str:
        return repr((self.start, self.end, sorted((k, tuple(v)) for k, v in self.lists.items())))

    def describe(self) -> dict:
        return {"start": self.start, "end": self.end, **self.lists}


# ---------------------------------------------------------------------------
# Master / meta
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def master() -> dict:
    produk = q("""SELECT p.kode_produk, p.kode_item, p.nama_produk, p.unit, p.kode_satuan,
                         p.kode_kategori, k.nama_kategori
                  FROM ms_produk p JOIN ms_kategori k USING(kode_kategori) ORDER BY p.kode_produk""")
    cabang = q("""SELECT c.kode_cabang, c.nama_cabang, c.kode_kota, k.nama_kota, k.kode_propinsi, pr.nama_propinsi
                  FROM ms_cabang c LEFT JOIN ms_kota k USING(kode_kota)
                  LEFT JOIN ms_propinsi pr USING(kode_propinsi)""")
    aktif = set(q("SELECT DISTINCT kode_cabang FROM agg_produk_harian")["kode_cabang"])
    cabang["aktif"] = cabang["kode_cabang"].isin(aktif)
    karyawan = q("""SELECT kode_karyawan, kode_cabang, nama_depan, nama_belakang, jenis_kelamin,
                           nama_depan || ' ' || nama_belakang AS nama FROM ms_karyawan""")
    kategori = q("SELECT * FROM ms_kategori ORDER BY kode_kategori")
    kota = q("""SELECT k.kode_kota, k.nama_kota, k.kode_propinsi, p.nama_propinsi
                FROM ms_kota k LEFT JOIN ms_propinsi p USING(kode_propinsi)""")
    coords = pd.read_csv(COORD_PATH, dtype={"kode_kota": str})
    rng = q("SELECT MIN(tanggal) AS mn, MAX(tanggal) AS mx FROM agg_produk_harian").iloc[0]
    return {"produk": produk, "cabang": cabang, "karyawan": karyawan, "kategori": kategori,
            "kota": kota, "coords": coords, "min_date": rng["mn"], "max_date": rng["mx"]}


def meta() -> dict:
    m = master()
    imp = q("SELECT key, value FROM _import_meta")
    import json
    info = {k: json.loads(v) for k, v in zip(imp["key"], imp["value"])}
    val = info["validation"]
    aktif = m["cabang"][m["cabang"]["aktif"]].sort_values("kode_cabang")
    return {
        "date_range": {"min": m["min_date"], "max": m["max_date"]},
        "cabang": records(aktif[["kode_cabang", "nama_cabang", "nama_kota", "nama_propinsi"]]),
        "kategori": records(m["kategori"]),
        "produk": records(m["produk"][["kode_produk", "nama_produk", "kode_satuan", "unit", "kode_kategori", "nama_kategori"]]),
        "satuan": sorted(m["produk"]["kode_satuan"].unique().tolist()),
        "summary": {
            "cabang_terdaftar": int(len(m["cabang"])),
            "cabang_aktif": int(m["cabang"]["aktif"].sum()),
            "kota_terdaftar": int(m["cabang"]["kode_kota"].nunique()),
            "karyawan": int(len(m["karyawan"])),
        },
        "import": {
            "source_file": info["source_file"], "source_sha256": info["source_sha256"],
            "dialect": info["dialect"], "server_version": info["server_version"],
            "imported_at": info["imported_at"], "duration_sec": info["duration_sec"],
            "tables": {t: {"sumber": v["expected_rows"], "sqlite": v["actual_rows"], "cocok": v["row_match"]}
                       for t, v in val["tables"].items()},
            "relations": val["relations"], "derived": val["derived"], "ok": val["ok"],
            "ignored_statements": info["ignored_statements"],
        },
    }


def _attach_names(df: pd.DataFrame) -> pd.DataFrame:
    m = master()
    if "kode_produk" in df:
        df = df.merge(m["produk"][["kode_produk", "nama_produk", "nama_kategori", "kode_satuan", "unit"]]
                      .rename(columns={"kode_satuan": "_sat"}), on="kode_produk", how="left")
        if "kode_satuan" not in df:
            df["kode_satuan"] = df["_sat"]
        df = df.drop(columns="_sat")
    if "kode_cabang" in df:
        df = df.merge(m["cabang"][["kode_cabang", "nama_cabang", "nama_kota"]], on="kode_cabang", how="left")
    if "kode_kategori" in df and "nama_kategori" not in df:
        df = df.merge(m["kategori"], on="kode_kategori", how="left")
    return df


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------
def kpi(f: Filters) -> dict:
    w, p = f.where()
    a = q(f"""SELECT TOTAL(nilai_penjualan) AS nilai, TOTAL(nilai_modal) AS modal, TOTAL(n_baris) AS baris,
                     COUNT(DISTINCT tanggal) AS hari, COUNT(DISTINCT kode_produk) AS produk,
                     COUNT(DISTINCT kode_cabang) AS cabang
              FROM agg_produk_harian {w}""", p).iloc[0]
    sesi = scalar(f"SELECT COUNT(*) FROM (SELECT DISTINCT tanggal, kode_cabang, kode_kasir FROM fact_penjualan {w})", p)
    kasir = scalar(f"SELECT COUNT(DISTINCT kode_kasir) FROM fact_penjualan {w}", p)
    nilai, modal = float(a["nilai"]), float(a["modal"])
    hari = int(a["hari"])
    out = {
        "nilai_penjualan": nilai,
        "baris_detail": int(a["baris"]),
        "sesi_kasir_harian": int(sesi or 0),
        "kasir_aktif": int(kasir or 0),
        "hari_transaksi": hari,
        "rata_harian": nilai / hari if hari else 0,
        "rata_per_baris": nilai / a["baris"] if a["baris"] else 0,
        "produk_terjual": int(a["produk"]),
        "cabang_aktif": int(a["cabang"]),
        "margin_kotor": nilai - modal,
        "margin_kotor_pct": (nilai - modal) / nilai * 100 if nilai else 0,
    }
    mon = q(f"SELECT bulan, TOTAL(nilai_penjualan) AS nilai FROM agg_produk_harian {w} GROUP BY bulan ORDER BY bulan", p)
    out["mom"] = None
    if len(mon) >= 2:
        last, prev = mon.iloc[-1], mon.iloc[-2]
        out["mom"] = {"bulan": bulan_label(last["bulan"]), "pembanding": bulan_label(prev["bulan"]),
                      "pct": (last["nilai"] - prev["nilai"]) / prev["nilai"] * 100 if prev["nilai"] else None}
    return out


def monthly(f: Filters) -> list[dict]:
    w, p = f.where()
    df = q(f"""SELECT bulan, kode_cabang, TOTAL(nilai_penjualan) AS nilai, TOTAL(n_baris) AS baris,
                      COUNT(DISTINCT tanggal) AS hari
               FROM agg_produk_harian {w} GROUP BY bulan, kode_cabang ORDER BY bulan""", p)
    df = _attach_names(df)
    df["label"] = df["bulan"].map(bulan_label)
    return records(df)


def by_kategori(f: Filters) -> list[dict]:
    w, p = f.where()
    df = q(f"""SELECT kode_kategori, TOTAL(nilai_penjualan) AS nilai, TOTAL(n_baris) AS baris,
                      COUNT(DISTINCT kode_produk) AS n_produk
               FROM agg_produk_harian {w} GROUP BY kode_kategori ORDER BY nilai DESC""", p)
    df = _attach_names(df)
    tot = df["nilai"].sum()
    df["share"] = df["nilai"] / tot * 100 if tot else 0
    return records(df)


def by_produk(f: Filters) -> pd.DataFrame:
    w, p = f.where()
    df = q(f"""SELECT kode_produk, TOTAL(nilai_penjualan) AS nilai, TOTAL(nilai_modal) AS modal,
                      TOTAL(n_baris) AS baris, TOTAL(jumlah) AS jumlah, TOTAL(qty_satuan) AS qty_satuan
               FROM agg_produk_harian {w} GROUP BY kode_produk""", p)
    df = _attach_names(df)
    tot = df["nilai"].sum()
    df["share"] = df["nilai"] / tot * 100 if tot else 0
    df["harga_rata"] = np.where(df["jumlah"] > 0, df["nilai"] / df["jumlah"].replace(0, np.nan), np.nan)
    df["margin_pct"] = np.where(df["nilai"] > 0, (df["nilai"] - df["modal"]) / df["nilai"].replace(0, np.nan) * 100, np.nan)
    df = df.sort_values("nilai", ascending=False).reset_index(drop=True)
    df["rank"] = np.arange(1, len(df) + 1)
    return df


def by_cabang(f: Filters) -> pd.DataFrame:
    w, p = f.where()
    df = q(f"""SELECT kode_cabang, TOTAL(nilai_penjualan) AS nilai, TOTAL(nilai_modal) AS modal,
                      TOTAL(n_baris) AS baris, COUNT(DISTINCT tanggal) AS hari
               FROM agg_produk_harian {w} GROUP BY kode_cabang ORDER BY nilai DESC""", p)
    df = _attach_names(df)
    tot = df["nilai"].sum()
    df["share"] = df["nilai"] / tot * 100 if tot else 0
    df["rata_harian"] = df["nilai"] / df["hari"].replace(0, np.nan)
    df["margin_pct"] = (df["nilai"] - df["modal"]) / df["nilai"].replace(0, np.nan) * 100
    m = master()["karyawan"]
    df["n_karyawan"] = df["kode_cabang"].map(m.groupby("kode_cabang").size()).fillna(0).astype(int)
    return df


def map_data(f: Filters) -> dict:
    """Peta: koordinat = titik pusat KOTA (bukan koordinat cabang; dump tidak memuatnya)."""
    m = master()
    coords = m["coords"]
    w, p = f.where()
    perf = q(f"""SELECT kode_kota, TOTAL(nilai_penjualan) AS nilai, TOTAL(n_baris) AS baris,
                        COUNT(DISTINCT kode_cabang) AS cabang_aktif
                 FROM agg_produk_harian {w} GROUP BY kode_kota""", p)
    cab = m["cabang"].copy()
    if "cabang" in f.lists:
        cab = cab[cab["kode_cabang"].isin(f.lists["cabang"])]
    reg = cab.groupby("kode_kota").agg(cabang_terdaftar=("kode_cabang", "size")).reset_index()
    names = cab.groupby("kode_kota")["nama_cabang"].apply(lambda s: list(s)[:50]).rename("daftar_cabang").reset_index()
    act_names = cab[cab["aktif"]].groupby("kode_kota")["nama_cabang"].apply(list).rename("cabang_aktif_nama").reset_index()
    df = (reg.merge(m["kota"], on="kode_kota", how="left")
             .merge(coords[["kode_kota", "lat", "lon"]], on="kode_kota", how="left")
             .merge(perf, on="kode_kota", how="left")
             .merge(names, on="kode_kota", how="left")
             .merge(act_names, on="kode_kota", how="left"))
    df["nilai"] = df["nilai"].fillna(0)
    df["baris"] = df["baris"].fillna(0)
    df["cabang_aktif"] = df["cabang_aktif"].fillna(0).astype(int)
    missing = df[df["lat"].isna()]["nama_kota"].tolist()
    df = df[df["lat"].notna()]
    out = records(df.drop(columns=["daftar_cabang", "cabang_aktif_nama"]))
    for r, (_, row) in zip(out, df.iterrows()):
        r["daftar_cabang"] = row["daftar_cabang"] if isinstance(row["daftar_cabang"], list) else []
        r["cabang_aktif_nama"] = row["cabang_aktif_nama"] if isinstance(row["cabang_aktif_nama"], list) else []
    return {"kota": out, "kota_tanpa_koordinat": missing,
            "catatan": "Titik peta adalah koordinat pusat kota (data/koordinat_kota.csv), bukan lokasi "
                       "toko. SQL dump tidak memuat koordinat cabang."}


def insights(f: Filters, k: dict, months: list[dict], kat: list[dict], prod: pd.DataFrame, cab: pd.DataFrame) -> list[dict]:
    """Insight otomatis — seluruh kalimat dibentuk dari angka hasil query aktual."""
    out = []
    if k["baris_detail"] == 0:
        return [{"tipe": "info", "teks": "Tidak ada data penjualan untuk kombinasi filter ini."}]
    mdf = pd.DataFrame(months)
    if not mdf.empty:
        mm = mdf.groupby(["bulan", "label"], as_index=False)["nilai"].sum().sort_values("bulan")
        best, worst = mm.loc[mm["nilai"].idxmax()], mm.loc[mm["nilai"].idxmin()]
        if len(mm) > 1:
            gap = (best["nilai"] - worst["nilai"]) / worst["nilai"] * 100 if worst["nilai"] else 0
            out.append({"tipe": "tren", "teks": f"Bulan tertinggi adalah {best['label']} (Rp {best['nilai']:,.0f}), "
                        f"terendah {worst['label']} (Rp {worst['nilai']:,.0f}); selisih {gap:.1f}%."})
            hari = mdf.groupby("bulan")["hari"].max()
            tot_m = mm.set_index("bulan")["nilai"]
            per_hari = (tot_m / hari).dropna()
            cv_tot = tot_m.std() / tot_m.mean() * 100 if tot_m.mean() else 0
            cv = per_hari.std() / per_hari.mean() * 100 if per_hari.mean() else 0
            if len(per_hari) > 2 and cv < cv_tot:
                out.append({"tipe": "tren", "teks": f"Koefisien variasi total bulanan {cv_tot:.1f}% turun menjadi "
                            f"{cv:.1f}% setelah dinormalisasi per hari transaksi. Sebagian perbedaan antarbulan "
                            f"berasal dari jumlah hari dalam bulan, bukan dari perubahan permintaan harian."})
            elif len(per_hari) > 2:
                out.append({"tipe": "tren", "teks": f"Koefisien variasi penjualan per hari antarbulan {cv:.1f}% "
                            f"(total bulanan {cv_tot:.1f}%)."})
    if kat:
        top = kat[0]
        out.append({"tipe": "kategori", "teks": f"Kategori {top['nama_kategori']} menyumbang {top['share']:.1f}% "
                    f"nilai penjualan dari {top['n_produk']} produk."})
    if len(prod):
        t = prod.iloc[0]
        top10 = prod.head(10)["share"].sum()
        out.append({"tipe": "produk", "teks": f"Produk teratas: {t['nama_produk']} ({t['share']:.1f}% nilai). "
                    f"10 produk teratas menguasai {top10:.1f}% dari total nilai penjualan."})
        if len(prod) > 2:
            b = prod.iloc[-1]
            cv_b = prod["baris"].std() / prod["baris"].mean() * 100 if prod["baris"].mean() else 0
            cv_n = prod["nilai"].std() / prod["nilai"].mean() * 100 if prod["nilai"].mean() else 0
            r_h = prod[["nilai", "harga_rata"]].corr(method="spearman").iloc[0, 1]
            txt = f"Kontribusi terendah: {b['nama_produk']} ({b['share']:.2f}%). "
            if cv_b < cv_n / 3:
                txt += (f"Jumlah baris per produk relatif merata (CV {cv_b:.1f}%) sedangkan nilai sangat bervariasi "
                        f"(CV {cv_n:.1f}%; korelasi Spearman nilai–harga rata-rata {r_h:.2f}). Perbedaan nilai lebih "
                        f"dipengaruhi harga satuan daripada frekuensi transaksi.")
            else:
                txt += f"CV jumlah baris antarproduk {cv_b:.1f}%, CV nilai {cv_n:.1f}%."
            out.append({"tipe": "produk", "teks": txt})
    if len(cab) > 1:
        c0, c1 = cab.iloc[0], cab.iloc[-1]
        diff = (c0["nilai"] - c1["nilai"]) / c1["nilai"] * 100 if c1["nilai"] else 0
        out.append({"tipe": "cabang", "teks": f"{c0['nama_cabang']} memimpin dengan {c0['share']:.1f}% nilai; "
                    f"selisih dengan cabang terendah ({c1['nama_cabang']}) {diff:.2f}%."})
    elif len(cab) == 1:
        out.append({"tipe": "cabang", "teks": f"Filter hanya mencakup {cab.iloc[0]['nama_cabang']}."})
    s = master()["cabang"]
    out.append({"tipe": "data", "teks": f"Dari {len(s)} cabang terdaftar di {s['kode_kota'].nunique()} kota, hanya "
                f"{int(s['aktif'].sum())} cabang yang memiliki transaksi di dump. Perbandingan antarcabang terbatas pada cabang tersebut."})
    out.append({"tipe": "margin", "teks": f"Margin kotor indikatif (harga - modal) {k['margin_kotor_pct']:.2f}% dari nilai penjualan. "
                "Ini belum termasuk biaya_cabang, jadi bukan profit final."})
    for o in out:
        o["teks"] = idn(o["teks"])
    return out


def overview(f: Filters) -> dict:
    k = kpi(f)
    months = monthly(f)
    kat = by_kategori(f)
    prod = by_produk(f)
    cab = by_cabang(f)
    return {
        "kpi": k, "monthly": months, "kategori": kat,
        "top_produk": records(prod.head(10)[["rank", "kode_produk", "nama_produk", "nama_kategori", "kode_satuan",
                                             "nilai", "share", "baris", "jumlah", "qty_satuan"]]),
        "cabang": records(cab),
        "map": map_data(f),
        "insights": insights(f, k, months, kat, prod, cab),
    }


# ---------------------------------------------------------------------------
# Produk
# ---------------------------------------------------------------------------
def produk_tab(f: Filters, satuan_fokus: str | None) -> dict:
    prod = by_produk(f)
    w, p = f.where()
    sat = q(f"""SELECT kode_satuan, COUNT(DISTINCT kode_produk) AS n_produk, TOTAL(n_baris) AS baris,
                       TOTAL(jumlah) AS jumlah, TOTAL(qty_satuan) AS qty_satuan, TOTAL(nilai_penjualan) AS nilai
                FROM agg_produk_harian {w} GROUP BY kode_satuan ORDER BY nilai DESC""", p)
    tot = sat["nilai"].sum()
    sat["share"] = sat["nilai"] / tot * 100 if tot else 0
    available = sat["kode_satuan"].tolist()
    if not satuan_fokus or satuan_fokus not in available:
        satuan_fokus = available[0] if available else None
    qty_month, qty_month_total = [], []
    if satuan_fokus:
        w2, p2 = f.where(skip=("satuan",))
        w2 = (w2 + " AND " if w2 else "WHERE ") + "kode_satuan = :fokus"
        p2["fokus"] = satuan_fokus
        qm = q(f"""SELECT bulan, kode_produk, TOTAL(qty_satuan) AS qty_satuan, TOTAL(jumlah) AS jumlah,
                          TOTAL(n_baris) AS baris
                   FROM agg_produk_harian {w2} GROUP BY bulan, kode_produk ORDER BY bulan""", p2)
        qm = _attach_names(qm)
        qm["label"] = qm["bulan"].map(bulan_label)
        qty_month = records(qm[["bulan", "label", "kode_produk", "nama_produk", "qty_satuan", "jumlah", "baris"]])
        qt = qm.groupby(["bulan", "label"], as_index=False)[["qty_satuan", "baris"]].sum()
        qty_month_total = records(qt)
    km = q(f"""SELECT bulan, kode_kategori, TOTAL(nilai_penjualan) AS nilai FROM agg_produk_harian {w}
               GROUP BY bulan, kode_kategori ORDER BY bulan""", p)
    km = _attach_names(km)
    km["label"] = km["bulan"].map(bulan_label)
    heat = q(f"""SELECT bulan, kode_produk, TOTAL(nilai_penjualan) AS nilai FROM agg_produk_harian {w}
                 GROUP BY bulan, kode_produk""", p)
    heat = _attach_names(heat)
    heat["label"] = heat["bulan"].map(bulan_label)
    price = q(f"""SELECT bulan, kode_produk, TOTAL(nilai_penjualan)/TOTAL(jumlah) AS harga_rata
                  FROM agg_produk_harian {w} GROUP BY bulan, kode_produk""", p)
    price = _attach_names(price)
    price["label"] = price["bulan"].map(bulan_label)
    return {
        "ranking": records(prod[["rank", "kode_produk", "nama_produk", "nama_kategori", "kode_satuan", "unit",
                                 "baris", "jumlah", "qty_satuan", "nilai", "share", "harga_rata", "margin_pct"]]),
        "kategori": by_kategori(f),
        "kategori_bulanan": records(km[["bulan", "label", "nama_kategori", "nilai"]]),
        "satuan": records(sat),
        "satuan_fokus": satuan_fokus,
        "qty_bulanan": qty_month,
        "qty_bulanan_total": qty_month_total,
        "heatmap": records(heat[["bulan", "label", "nama_produk", "nilai"]]),
        "harga_bulanan": records(price[["bulan", "label", "kode_produk", "nama_produk", "kode_satuan", "harga_rata"]]),
    }


# ---------------------------------------------------------------------------
# Karyawan
# ---------------------------------------------------------------------------
def karyawan_tab(f: Filters) -> dict:
    m = master()
    kar = m["karyawan"].merge(m["cabang"][["kode_cabang", "nama_cabang", "nama_kota"]], on="kode_cabang", how="left")
    if "cabang" in f.lists:
        kar = kar[kar["kode_cabang"].isin(f.lists["cabang"])]
    w, p = f.where()
    daily = q(f"""SELECT kode_kasir, kode_cabang, tanggal, bulan, COUNT(*) AS baris, TOTAL(nilai_penjualan) AS nilai
                  FROM fact_penjualan {w} GROUP BY kode_kasir, kode_cabang, tanggal""", p)
    nprod = q(f"SELECT kode_kasir, COUNT(DISTINCT kode_produk) AS n_produk FROM fact_penjualan {w} GROUP BY kode_kasir", p)
    act = (daily.groupby("kode_kasir").agg(baris=("baris", "sum"), nilai=("nilai", "sum"),
                                           hari_aktif=("tanggal", "nunique")).reset_index()
                .merge(nprod, on="kode_kasir", how="left"))
    df = kar.merge(act, left_on="kode_karyawan", right_on="kode_kasir", how="left")
    for c in ["baris", "nilai", "hari_aktif", "n_produk"]:
        df[c] = df[c].fillna(0)
    df["baris_per_hari"] = np.where(df["hari_aktif"] > 0, df["baris"] / df["hari_aktif"].replace(0, np.nan), 0)
    df["nilai_per_baris"] = np.where(df["baris"] > 0, df["nilai"] / df["baris"].replace(0, np.nan), 0)
    tot_cab = df.groupby("kode_cabang")["nilai"].transform("sum")
    df["share_cabang"] = np.where(tot_cab > 0, df["nilai"] / tot_cab * 100, 0)
    df["jk_label"] = df["jenis_kelamin"].map({"P": "Pria", "W": "Wanita"}).fillna(df["jenis_kelamin"])
    df = df.sort_values("nilai", ascending=False)

    dist = (kar.assign(jk_label=kar["jenis_kelamin"].map({"P": "Pria", "W": "Wanita"}))
               .groupby(["kode_cabang", "nama_cabang", "jk_label"]).size().rename("jumlah").reset_index())
    heat = daily.groupby(["kode_kasir", "bulan"], as_index=False)["baris"].sum()
    heat = heat.merge(kar[["kode_karyawan", "nama", "kode_cabang"]], left_on="kode_kasir", right_on="kode_karyawan")
    heat["label"] = heat["bulan"].map(bulan_label)
    heat["kasir_label"] = heat["kode_kasir"] + " · " + heat["nama"]
    # Distribusi baris per kasir-hari (untuk boxplot) — sudah diringkas, bukan baris mentah
    box = []
    for kode, g in daily.groupby("kode_kasir"):
        qs = g["baris"].quantile([0, .25, .5, .75, 1]).tolist()
        box.append({"kode_kasir": kode, "q": qs, "mean": float(g["baris"].mean()), "n_hari": int(len(g))})

    gender = (df.groupby("jk_label")
                .agg(kasir=("kode_karyawan", "size"),
                     kasir_aktif=("baris", lambda s: int((s > 0).sum())),
                     baris=("baris", "sum"), nilai=("nilai", "sum"),
                     median_baris_kasir_aktif=("baris", lambda s: float(s[s > 0].median()) if (s > 0).any() else 0.0),
                     median_nilai_kasir_aktif=("nilai", lambda s: float(s[s > 0].median()) if (s > 0).any() else 0.0))
                .reset_index())
    gender["nilai_per_kasir_aktif"] = gender["nilai"] / gender["kasir_aktif"].replace(0, np.nan)
    gender["baris_per_kasir_aktif"] = gender["baris"] / gender["kasir_aktif"].replace(0, np.nan)

    catatan = []
    nol = df[df["baris"] == 0]
    for _, r in nol.iterrows():
        catatan.append(f"{r['kode_karyawan']} ({r['nama']}, {r['nama_cabang']}) terdaftar sebagai karyawan, tetapi "
                       f"tidak memiliki baris transaksi sebagai kasir pada filter ini.")
    aktif = df[df["baris"] > 0]
    if len(aktif) > 2:
        med = aktif["baris"].median()
        out = aktif[aktif["baris"] > 1.5 * med]
        for _, r in out.iterrows():
            catatan.append(f"{r['kode_karyawan']} ({r['nama']}) mencatat {int(r['baris']):,} baris, sekitar "
                           f"{r['baris'] / med:.1f}x median kasir ({med:,.0f}). Data tidak menjelaskan penyebabnya "
                           f"(misalnya shift ganda atau kode kasir dipakai bersama), sehingga ini tidak dapat "
                           f"ditafsirkan sebagai kinerja lebih baik.")
    catatan.append("Dump tidak memuat jam transaksi, shift, atau nomor nota. Aktivitas kasir diukur dari jumlah baris "
                   "detail dan hari aktif, bukan produktivitas per jam.")
    catatan = [idn(c) for c in catatan]
    cols = ["kode_karyawan", "nama", "jk_label", "kode_cabang", "nama_cabang", "nama_kota", "baris", "nilai",
            "hari_aktif", "n_produk", "baris_per_hari", "nilai_per_baris", "share_cabang"]
    return {
        "kasir": records(df[cols]),
        "distribusi": records(dist),
        "heatmap": records(heat[["kasir_label", "kode_cabang", "bulan", "label", "baris"]]),
        "boxplot": box,
        "gender": records(gender),
        "catatan": catatan,
        "ringkas": {"karyawan": int(len(df)), "kasir_aktif": int((df["baris"] > 0).sum()),
                    "pria": int((df["jenis_kelamin"] == "P").sum()), "wanita": int((df["jenis_kelamin"] == "W").sum())},
    }


# ---------------------------------------------------------------------------
# Penjualan
# ---------------------------------------------------------------------------
def penjualan_tab(f: Filters) -> dict:
    w, p = f.where()
    d = q(f"""SELECT tanggal, kode_cabang, TOTAL(nilai_penjualan) AS nilai, TOTAL(n_baris) AS baris
              FROM agg_produk_harian {w} GROUP BY tanggal, kode_cabang ORDER BY tanggal""", p)
    daily = d.groupby("tanggal", as_index=False)[["nilai", "baris"]].sum()
    daily["ma7"] = daily["nilai"].rolling(7, min_periods=1).mean()
    d = _attach_names(d)
    wk = daily.copy()
    wk["dow"] = pd.to_datetime(wk["tanggal"]).dt.dayofweek
    dow = wk.groupby("dow").agg(rata=("nilai", "mean"), hari=("nilai", "size")).reset_index()
    dow["hari_label"] = dow["dow"].map(lambda i: HARI_ID[i])
    cm = q(f"""SELECT bulan, kode_cabang, TOTAL(nilai_penjualan) AS nilai FROM agg_produk_harian {w}
               GROUP BY bulan, kode_cabang ORDER BY bulan""", p)
    cm = _attach_names(cm)
    cm["label"] = cm["bulan"].map(bulan_label)
    ck = q(f"""SELECT kode_cabang, kode_kategori, TOTAL(nilai_penjualan) AS nilai FROM agg_produk_harian {w}
               GROUP BY kode_cabang, kode_kategori""", p)
    ck = _attach_names(ck)
    kota = q(f"""SELECT kode_kota, kode_propinsi, TOTAL(nilai_penjualan) AS nilai, TOTAL(n_baris) AS baris,
                        COUNT(DISTINCT kode_cabang) AS cabang_aktif
                 FROM agg_produk_harian {w} GROUP BY kode_kota""", p)
    m = master()
    kota = kota.merge(m["kota"][["kode_kota", "nama_kota", "nama_propinsi"]], on="kode_kota", how="left")
    cab = m["cabang"]
    if "cabang" in f.lists:
        cab = cab[cab["kode_cabang"].isin(f.lists["cabang"])]
    prov = (cab.groupby("nama_propinsi").agg(cabang_terdaftar=("kode_cabang", "size"),
                                             kota=("kode_kota", "nunique")).reset_index())
    pv = kota.groupby("nama_propinsi", as_index=False)[["nilai", "baris", "cabang_aktif"]].sum()
    prov = prov.merge(pv, on="nama_propinsi", how="left").fillna({"nilai": 0, "baris": 0, "cabang_aktif": 0})
    prov = prov.sort_values(["nilai", "cabang_terdaftar"], ascending=False)
    return {
        "harian": records(daily),
        "harian_cabang": records(d[["tanggal", "kode_cabang", "nama_cabang", "nilai"]]),
        "hari_minggu": records(dow),
        "cabang_bulanan": records(cm[["bulan", "label", "kode_cabang", "nama_cabang", "nilai"]]),
        "cabang_kategori": records(ck[["kode_cabang", "nama_cabang", "nama_kategori", "nilai"]]),
        "cabang": records(by_cabang(f)),
        "kota": records(kota.sort_values("nilai", ascending=False)),
        "propinsi": records(prov),
    }


SORTABLE = {"tanggal": "f.tanggal", "cabang": "c.nama_cabang", "kasir": "f.kode_kasir", "produk": "p.nama_produk",
            "kategori": "k.nama_kategori", "satuan": "f.kode_satuan", "jumlah": "f.jumlah_pembelian",
            "harga": "f.harga", "nilai": "f.nilai_penjualan"}


def detail(f: Filters, search: str, sort: str, order: str, page: int, size: int) -> dict:
    size = max(5, min(size, 100))
    page = max(1, page)
    w, p = f.where("f")
    joins = """FROM fact_penjualan f JOIN ms_produk p ON p.kode_produk=f.kode_produk
               JOIN ms_kategori k ON k.kode_kategori=f.kode_kategori
               JOIN ms_cabang c ON c.kode_cabang=f.kode_cabang
               LEFT JOIN ms_karyawan e ON e.kode_karyawan=f.kode_kasir"""
    if search:
        cond = ("(p.nama_produk LIKE :s OR f.kode_produk LIKE :s OR c.nama_cabang LIKE :s OR f.kode_kasir LIKE :s "
                "OR (e.nama_depan || ' ' || e.nama_belakang) LIKE :s OR k.nama_kategori LIKE :s OR f.tanggal LIKE :s)")
        w = (w + " AND " if w else "WHERE ") + cond
        p["s"] = f"%{search}%"
    col = SORTABLE.get(sort, "f.tanggal")
    direction = "DESC" if order.lower() == "desc" else "ASC"
    total = scalar(f"SELECT COUNT(*) {joins} {w}", p)
    p.update({"lim": size, "off": (page - 1) * size})
    rows = q(f"""SELECT f.id, f.tanggal, c.nama_cabang, f.kode_kasir, e.nama_depan || ' ' || e.nama_belakang AS nama_kasir,
                        f.kode_produk, p.nama_produk, k.nama_kategori, f.kode_satuan, f.unit, f.jumlah_pembelian,
                        f.qty_satuan, f.harga, f.tgl_harga, f.nilai_penjualan
                 {joins} {w} ORDER BY {col} {direction}, f.id ASC LIMIT :lim OFFSET :off""", p)
    return {"rows": records(rows), "total": int(total or 0), "page": page, "size": size,
            "pages": int(np.ceil((total or 0) / size)) if total else 0}
