"""
importer.py — Konversi SQL dump MySQL/MariaDB (phi_minimart) ke SQLite.

Bukan sekadar ganti ekstensi: file .sql dibaca statement demi statement,
dialek MySQL diterjemahkan ke SQLite secara eksplisit, data di-insert per batch,
lalu hasilnya divalidasi (jumlah baris, checksum nilai, tipe data, relasi).

Penanganan dialek MySQL -> SQLite (eksplisit):
  * Komentar "-- ..."                       -> diabaikan (komentar)
  * /*!NNNNN SET ... */;                     -> diabaikan (variabel sesi MySQL, tidak ada padanan)
  * /*!40000 ALTER TABLE .. DISABLE KEYS */  -> diabaikan (optimasi MyISAM)
  * SET @x = ...; SET character_set_client   -> diabaikan (variabel sesi MySQL)
  * LOCK TABLES ... WRITE; UNLOCK TABLES;    -> diganti transaksi SQLite
  * DROP TABLE IF EXISTS `t`                 -> DROP TABLE IF EXISTS "t"
  * CREATE TABLE `t` (...) ENGINE=.. CHARSET -> diterjemahkan kolom per kolom:
        varchar(n)  -> TEXT   (panjang dicatat; dicek setelah import)
        int(n)      -> INTEGER
        datetime    -> TEXT   format ISO 'YYYY-MM-DD HH:MM:SS' (divalidasi)
        default NULL / NOT NULL / PRIMARY KEY (...) dipertahankan
        KEY nama (kolom..) -> CREATE INDEX terpisah
        ENGINE=..., DEFAULT CHARSET=... -> dibuang (tidak relevan di SQLite)
  * INSERT INTO `t` VALUES (...),(...);      -> di-parse dengan tokenizer
        (string bertanda kutip, escape backslash MySQL, NULL, angka)
        lalu executemany per batch dengan parameter binding.
  * Sintaks lain yang tidak dikenal          -> ImportError_ (import gagal, TIDAK diam-diam)

Jalankan:
    python importer.py            # import bila perlu (cek validitas)
    python importer.py --rebuild  # paksa bangun ulang
    python importer.py --check    # hanya cek status
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

IMPORTER_VERSION = "1.0.0"
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SQL = BASE_DIR / "data" / "phi_minimart.sql"
DEFAULT_DB = BASE_DIR / "data" / "phi_minimart.db"
BATCH_SIZE = 5000

EXPECTED_TABLES = [
    "ms_cabang", "ms_harga_harian", "ms_karyawan", "ms_kategori",
    "ms_kota", "ms_produk", "ms_propinsi", "tr_penjualan",
]


class ImportError_(Exception):
    """Error import yang harus menghentikan proses (tidak diabaikan)."""


def log(msg: str) -> None:
    print(f"[importer] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 1. Pembacaan statement
# ---------------------------------------------------------------------------
def iter_statements(path: Path):
    """Menghasilkan (nomor_baris, statement) dari dump mysqldump.

    mysqldump menulis satu statement per baris untuk INSERT (extended insert),
    dan CREATE TABLE multi-baris diakhiri ';'. Baris dibaca dalam mode biner
    lalu didekode latin-1 (sesuai DEFAULT CHARSET=latin1 di dump) sehingga tidak
    ada byte yang hilang. CRLF ditangani.
    """
    buf: list[str] = []
    start = 0
    in_string = False
    with open(path, "rb") as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = raw.decode("latin-1").rstrip("\r\n")
            if not buf:
                stripped = line.strip()
                if stripped == "" or stripped.startswith("--"):
                    continue
                start = lineno
            buf.append(line)
            # lacak status string agar ';' di dalam string tidak dianggap akhir statement
            in_string = _scan_string_state(line, in_string)
            if not in_string and line.rstrip().endswith(";"):
                yield start, "\n".join(buf)
                buf = []
    if buf:
        raise ImportError_(f"Statement tidak lengkap di akhir file (mulai baris {start}).")


def _scan_string_state(line: str, in_string: bool) -> bool:
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if in_string:
            if c == "\\":
                i += 2
                continue
            if c == "'":
                if i + 1 < n and line[i + 1] == "'":
                    i += 2
                    continue
                in_string = False
        elif c == "'":
            in_string = True
        i += 1
    return in_string


# ---------------------------------------------------------------------------
# 2. Penerjemahan CREATE TABLE
# ---------------------------------------------------------------------------
TYPE_MAP = [
    (re.compile(r"^varchar\((\d+)\)$", re.I), "TEXT", "varchar"),
    (re.compile(r"^char\((\d+)\)$", re.I), "TEXT", "char"),
    (re.compile(r"^(?:int|integer|bigint|smallint|tinyint|mediumint)(?:\((\d+)\))?$", re.I), "INTEGER", "int"),
    (re.compile(r"^datetime$", re.I), "TEXT", "datetime"),
    (re.compile(r"^date$", re.I), "TEXT", "date"),
    (re.compile(r"^(?:decimal|numeric)\((\d+),(\d+)\)$", re.I), "NUMERIC", "decimal"),
    (re.compile(r"^(?:double|float)$", re.I), "REAL", "real"),
    (re.compile(r"^text$", re.I), "TEXT", "text"),
]

CREATE_RE = re.compile(r"^CREATE TABLE `(?P<name>\w+)` \((?P<body>.*)\)(?P<opts>[^)]*);$", re.S)
COL_RE = re.compile(r"^`(?P<col>\w+)` (?P<type>[a-z]+(?:\(\d+(?:,\d+)?\))?)(?P<rest>.*)$", re.I)
PK_RE = re.compile(r"^PRIMARY KEY\s+\((?P<cols>[^)]*)\)$", re.I)
KEY_RE = re.compile(r"^(?:UNIQUE\s+)?KEY `(?P<name>\w+)` \((?P<cols>[^)]*)\)$", re.I)
OPTS_OK_RE = re.compile(r"^\s*(?:ENGINE=\w+|DEFAULT CHARSET=\w+|CHARSET=\w+|COLLATE=\w+|AUTO_INCREMENT=\d+|\s)*$", re.I)


def translate_create(stmt: str) -> dict:
    m = CREATE_RE.match(stmt.strip())
    if not m:
        raise ImportError_(f"CREATE TABLE tidak dikenali:\n{stmt[:300]}")
    name = m.group("name")
    if not OPTS_OK_RE.match(m.group("opts")):
        raise ImportError_(f"Opsi tabel tidak didukung pada {name}: {m.group('opts')!r}")

    columns, pk, indexes = [], None, []
    for part in [p.strip().rstrip(",") for p in m.group("body").split("\n") if p.strip()]:
        if part.startswith("`"):
            cm = COL_RE.match(part)
            if not cm:
                raise ImportError_(f"Definisi kolom tidak dikenali di {name}: {part}")
            col, mtype, rest = cm.group("col"), cm.group("type"), cm.group("rest").strip()
            sqlite_type = kind = None
            length = None
            for rx, st, k in TYPE_MAP:
                tm = rx.match(mtype)
                if tm:
                    sqlite_type, kind = st, k
                    if k in ("varchar", "char") and tm.group(1):
                        length = int(tm.group(1))
                    break
            if sqlite_type is None:
                raise ImportError_(f"Tipe data MySQL tidak didukung: {name}.{col} {mtype}")
            rest_l = rest.lower()
            # hanya klausa yang dipahami yang diterima
            leftover = re.sub(r"\b(not null|default null|null)\b", "", rest_l).strip()
            if leftover:
                raise ImportError_(f"Klausa kolom tidak didukung: {name}.{col} -> {rest!r}")
            notnull = "not null" in rest_l
            columns.append({"name": col, "mysql_type": mtype, "sqlite_type": sqlite_type,
                            "kind": kind, "length": length, "not_null": notnull})
        elif PK_RE.match(part):
            pk = [c.strip(" `") for c in PK_RE.match(part).group("cols").split(",")]
        elif KEY_RE.match(part):
            km = KEY_RE.match(part)
            indexes.append({"name": km.group("name"), "unique": part.upper().startswith("UNIQUE"),
                            "cols": [c.strip(" `") for c in km.group("cols").split(",")]})
        else:
            raise ImportError_(f"Baris CREATE TABLE tidak didukung di {name}: {part}")

    col_sql = [f'"{c["name"]}" {c["sqlite_type"]}{" NOT NULL" if c["not_null"] else ""}' for c in columns]
    if pk:
        col_sql.append("PRIMARY KEY (" + ", ".join(f'"{c}"' for c in pk) + ")")
    ddl = f'CREATE TABLE "{name}" (\n  ' + ",\n  ".join(col_sql) + "\n)"
    idx_sql = []
    for ix in indexes:
        iname = f"idx_{name}_{ix['name']}"
        idx_sql.append(f'CREATE {"UNIQUE " if ix["unique"] else ""}INDEX "{iname}" ON "{name}" ('
                       + ", ".join(f'"{c}"' for c in ix["cols"]) + ")")
    return {"name": name, "columns": columns, "pk": pk, "ddl": ddl, "indexes": idx_sql}


# ---------------------------------------------------------------------------
# 3. Parser VALUES (...),(...)
# ---------------------------------------------------------------------------
INSERT_RE = re.compile(r"^INSERT INTO `(?P<name>\w+)` VALUES ", re.I)
NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?$")
MYSQL_ESCAPES = {"0": "\0", "b": "\b", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a",
                 "\\": "\\", "'": "'", '"': '"', "%": "\\%", "_": "\\_"}


def parse_values(s: str, pos: int, table: str, lineno: int):
    """Parse daftar tuple mulai dari s[pos]. Menghasilkan list tuple Python."""
    rows = []
    n = len(s)
    while True:
        if pos >= n or s[pos] != "(":
            raise ImportError_(f"{table} baris {lineno}: diharapkan '(' pada posisi {pos}")
        pos += 1
        row = []
        while True:
            c = s[pos]
            if c == "'":
                pos += 1
                out = []
                seg = pos
                while True:
                    c2 = s[pos]
                    if c2 == "\\":
                        out.append(s[seg:pos])
                        esc = s[pos + 1]
                        if esc not in MYSQL_ESCAPES:
                            raise ImportError_(f"{table} baris {lineno}: escape tidak dikenal \\{esc}")
                        out.append(MYSQL_ESCAPES[esc])
                        pos += 2
                        seg = pos
                    elif c2 == "'":
                        if pos + 1 < n and s[pos + 1] == "'":
                            out.append(s[seg:pos] + "'")
                            pos += 2
                            seg = pos
                        else:
                            out.append(s[seg:pos])
                            pos += 1
                            break
                    else:
                        pos += 1
                row.append("".join(out))
            else:
                end = pos
                while s[end] not in ",)":
                    end += 1
                tok = s[pos:end].strip()
                if tok.upper() == "NULL":
                    row.append(None)
                elif NUM_RE.match(tok):
                    row.append(int(tok) if re.fullmatch(r"-?\d+", tok) else float(tok))
                else:
                    raise ImportError_(f"{table} baris {lineno}: literal tidak dikenali {tok!r}")
                pos = end
            c = s[pos]
            if c == ",":
                pos += 1
                continue
            if c == ")":
                pos += 1
                break
            raise ImportError_(f"{table} baris {lineno}: karakter tak terduga {c!r}")
        rows.append(tuple(row))
        c = s[pos] if pos < n else ""
        if c == ",":
            pos += 1
            continue
        if c == ";":
            return rows
        raise ImportError_(f"{table} baris {lineno}: akhir tuple tak terduga {c!r}")


# ---------------------------------------------------------------------------
# 4. Klasifikasi statement yang diabaikan secara eksplisit
# ---------------------------------------------------------------------------
IGNORED_PATTERNS = [
    (re.compile(r"^/\*!\d{5} SET .*\*/;$", re.S), "variabel sesi MySQL (/*!SET*/)"),
    (re.compile(r"^/\*!40000 ALTER TABLE `\w+` (?:DISABLE|ENABLE) KEYS \*/;$"), "DISABLE/ENABLE KEYS MyISAM"),
    (re.compile(r"^SET @saved_cs_client\s+= @@character_set_client;$"), "variabel sesi MySQL"),
    (re.compile(r"^SET character_set_client = \w+;$"), "variabel sesi MySQL"),
    (re.compile(r"^SET character_set_client = @saved_cs_client;$"), "variabel sesi MySQL"),
    (re.compile(r"^LOCK TABLES `\w+` WRITE;$"), "LOCK TABLES (diganti transaksi)"),
    (re.compile(r"^UNLOCK TABLES;$"), "UNLOCK TABLES (diganti commit)"),
]
DROP_RE = re.compile(r"^DROP TABLE IF EXISTS `(\w+)`;$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 5. Import utama
# ---------------------------------------------------------------------------
def run_import(sql_path: Path = DEFAULT_SQL, db_path: Path = DEFAULT_DB) -> dict:
    if not sql_path.exists():
        raise ImportError_(f"File SQL sumber tidak ditemukan: {sql_path}")
    t0 = time.time()
    tmp_path = db_path.with_suffix(".db.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    log(f"Sumber: {sql_path} ({sql_path.stat().st_size:,} byte)")
    src_hash = sha256_file(sql_path)

    # Pemeriksaan dialek
    with open(sql_path, "rb") as fh:
        head = fh.read(4096).decode("latin-1")
    dialect = "MySQL/MariaDB (mysqldump)" if "MySQL dump" in head or "MariaDB dump" in head else None
    if dialect is None:
        raise ImportError_("Header dump tidak dikenali sebagai mysqldump MySQL/MariaDB.")
    server = re.search(r"Server version\s+([\w.\-]+)", head)
    log(f"Dialek terdeteksi: {dialect}, server {server.group(1) if server else '?'}")

    con = sqlite3.connect(tmp_path)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA foreign_keys=OFF")

    schemas: dict[str, dict] = {}
    expected_rows: dict[str, int] = {}
    checksums: dict[str, dict] = {}
    ignored: dict[str, int] = {}
    issues: list[str] = []

    try:
        for lineno, stmt in iter_statements(sql_path):
            s = stmt.strip()
            m = INSERT_RE.match(s)
            if m:
                name = m.group("name")
                if name not in schemas:
                    raise ImportError_(f"INSERT ke tabel {name} sebelum CREATE TABLE (baris {lineno})")
                rows = parse_values(s, m.end(), name, lineno)
                ncol = len(schemas[name]["columns"])
                bad = [r for r in rows if len(r) != ncol]
                if bad:
                    raise ImportError_(f"{name} baris {lineno}: jumlah kolom {len(bad[0])} != {ncol}")
                _update_checksums(checksums.setdefault(name, {}), schemas[name], rows)
                ph = ",".join("?" * ncol)
                for i in range(0, len(rows), BATCH_SIZE):
                    con.executemany(f'INSERT INTO "{name}" VALUES ({ph})', rows[i:i + BATCH_SIZE])
                expected_rows[name] = expected_rows.get(name, 0) + len(rows)
                continue
            if s.upper().startswith("CREATE TABLE"):
                sch = translate_create(s)
                schemas[sch["name"]] = sch
                con.execute(sch["ddl"])
                expected_rows.setdefault(sch["name"], 0)
                log(f"Tabel dibuat: {sch['name']} ({len(sch['columns'])} kolom)")
                continue
            dm = DROP_RE.match(s)
            if dm:
                con.execute(f'DROP TABLE IF EXISTS "{dm.group(1)}"')
                continue
            for rx, label in IGNORED_PATTERNS:
                if rx.match(s):
                    ignored[label] = ignored.get(label, 0) + 1
                    break
            else:
                raise ImportError_(f"Statement tidak didukung (baris {lineno}):\n{s[:300]}")
        con.commit()

        missing = [t for t in EXPECTED_TABLES if t not in schemas]
        if missing:
            raise ImportError_(f"Tabel wajib tidak ditemukan di dump: {missing}")

        log("Membuat indeks asli dari dump ...")
        for sch in schemas.values():
            for ix in sch["indexes"]:
                con.execute(ix)

        validation = validate(con, schemas, expected_rows, checksums, issues)

        log("Membangun tabel turunan fact_penjualan (pencocokan harga as-of) ...")
        derived = build_derived(con)
        validation["derived"] = derived

        meta = {
            "importer_version": IMPORTER_VERSION,
            "source_file": sql_path.name,
            "source_sha256": src_hash,
            "source_size": sql_path.stat().st_size,
            "dialect": dialect,
            "server_version": server.group(1) if server else None,
            "imported_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "duration_sec": None,
            "row_counts": expected_rows,
            "ignored_statements": ignored,
            "validation": validation,
            "schemas": {k: {"columns": v["columns"], "pk": v["pk"]} for k, v in schemas.items()},
        }
        meta["duration_sec"] = round(time.time() - t0, 2)
        con.execute('CREATE TABLE "_import_meta" (key TEXT PRIMARY KEY, value TEXT)')
        con.executemany('INSERT INTO "_import_meta" VALUES (?, ?)',
                        [(k, json.dumps(v, ensure_ascii=False)) for k, v in meta.items()])
        con.commit()
        con.execute("ANALYZE")
        con.commit()
        con.close()
        con = None
        sqlite3.connect(tmp_path).execute("VACUUM").connection.close()
        os.replace(tmp_path, db_path)
        log(f"Selesai dalam {meta['duration_sec']} detik -> {db_path}")
        return meta
    except Exception:
        if con is not None:
            con.close()
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _update_checksums(acc: dict, schema: dict, rows: list[tuple]) -> None:
    """Checksum dari sisi sumber: jumlah nilai integer & jumlah non-NULL per kolom."""
    for j, col in enumerate(schema["columns"]):
        a = acc.setdefault(col["name"], {"non_null": 0, "sum": 0})
        for r in rows:
            v = r[j]
            if v is not None:
                a["non_null"] += 1
                if col["kind"] == "int":
                    a["sum"] += v


DT_RE = r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"


def validate(con, schemas, expected_rows, checksums, issues) -> dict:
    log("Validasi jumlah baris, checksum, tipe data, relasi ...")
    result = {"tables": {}, "relations": {}, "ok": True}
    con.create_function("REGEXP_OK", 2, lambda p, v: 1 if v is None or re.match(p, v) else 0)
    for name, sch in schemas.items():
        actual = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        exp = expected_rows.get(name, 0)
        t = {"expected_rows": exp, "actual_rows": actual, "row_match": exp == actual, "columns": {}}
        if exp != actual:
            result["ok"] = False
            issues.append(f"{name}: baris sumber {exp} != SQLite {actual}")
        for col in sch["columns"]:
            c = col["name"]
            nn, = con.execute(f'SELECT COUNT("{c}") FROM "{name}"').fetchone()
            info = {"non_null": nn}
            src = checksums.get(name, {}).get(c, {"non_null": 0, "sum": 0})
            if nn != src["non_null"]:
                result["ok"] = False
                issues.append(f"{name}.{c}: jumlah non-NULL berubah")
            if col["kind"] == "int":
                s, bad = con.execute(
                    f'SELECT TOTAL("{c}"), SUM(typeof("{c}") NOT IN ("integer","null")) FROM "{name}"').fetchone()
                info["sum"] = int(s)
                info["sum_match"] = int(s) == src["sum"]
                if not info["sum_match"] or (bad or 0) > 0:
                    result["ok"] = False
                    issues.append(f"{name}.{c}: checksum/tipe integer tidak cocok")
            elif col["kind"] == "datetime":
                bad, = con.execute(f'SELECT COUNT(*) FROM "{name}" WHERE REGEXP_OK(?, "{c}")=0', (DT_RE,)).fetchone()
                info["invalid_datetime"] = bad
                if bad:
                    result["ok"] = False
                    issues.append(f"{name}.{c}: {bad} nilai datetime tidak valid")
            elif col["kind"] in ("varchar", "char") and col["length"]:
                over, = con.execute(f'SELECT COUNT(*) FROM "{name}" WHERE length("{c}") > ?',
                                    (col["length"],)).fetchone()
                info["over_length"] = over
                if over:
                    issues.append(f"{name}.{c}: {over} nilai melebihi varchar({col['length']}) (peringatan)")
            if col["not_null"]:
                nulls = actual - nn
                if nulls:
                    result["ok"] = False
                    issues.append(f"{name}.{c}: NOT NULL dilanggar ({nulls})")
            t["columns"][c] = info
        if sch["pk"]:
            cols = ", ".join(f'"{c}"' for c in sch["pk"])
            dup, = con.execute(f'SELECT COUNT(*) FROM (SELECT {cols} FROM "{name}" GROUP BY {cols} HAVING COUNT(*)>1)').fetchone()
            t["pk_duplicates"] = dup
            if dup:
                result["ok"] = False
        result["tables"][name] = t

    # Relasi (dump MyISAM tidak punya FOREIGN KEY; relasi logis diperiksa)
    rels = [
        ("tr_penjualan", "kode_cabang", "ms_cabang", "kode_cabang"),
        ("tr_penjualan", "kode_produk", "ms_produk", "kode_produk"),
        ("tr_penjualan", "kode_kasir", "ms_karyawan", "kode_karyawan"),
        ("ms_harga_harian", "kode_produk", "ms_produk", "kode_produk"),
        ("ms_harga_harian", "kode_cabang", "ms_cabang", "kode_cabang"),
        ("ms_produk", "kode_kategori", "ms_kategori", "kode_kategori"),
        ("ms_cabang", "kode_kota", "ms_kota", "kode_kota"),
        ("ms_kota", "kode_propinsi", "ms_propinsi", "kode_propinsi"),
        ("ms_karyawan", "kode_cabang", "ms_cabang", "kode_cabang"),
    ]
    for ct, cc, pt, pc in rels:
        orphan, = con.execute(
            f'SELECT COUNT(*) FROM "{ct}" c WHERE c."{cc}" IS NOT NULL AND NOT EXISTS '
            f'(SELECT 1 FROM "{pt}" p WHERE p."{pc}" = c."{cc}")').fetchone()
        result["relations"][f"{ct}.{cc} -> {pt}.{pc}"] = orphan
        if orphan:
            issues.append(f"Relasi {ct}.{cc} -> {pt}.{pc}: {orphan} baris tanpa pasangan (peringatan)")
    result["issues"] = issues
    for i in issues:
        log("  ! " + i)
    if not result["ok"]:
        raise ImportError_("Validasi gagal:\n  " + "\n  ".join(issues))
    log("Validasi lolos.")
    return result


def build_derived(con) -> dict:
    """Tabel turunan untuk analitik. Tabel sumber TIDAK diubah.

    fact_penjualan = tr_penjualan + atribut master + harga as-of:
      harga diambil dari ms_harga_harian dengan kode_produk & kode_cabang sama dan
      tgl_berlaku TERAKHIR yang <= tgl_transaksi.
    qty_satuan = jumlah_pembelian * unit (kuantitas dalam kode_satuan produk).
    """
    con.execute('CREATE INDEX "idx_hh_asof" ON "ms_harga_harian" ("kode_produk","kode_cabang","tgl_berlaku")')
    con.execute("""
        CREATE TABLE fact_penjualan AS
        SELECT
            t.rowid                         AS id,
            t.tgl_transaksi                 AS tgl_transaksi,
            substr(t.tgl_transaksi,1,10)    AS tanggal,
            substr(t.tgl_transaksi,1,7)     AS bulan,
            t.kode_cabang, t.kode_kasir, t.kode_item, t.kode_produk,
            t.jumlah_pembelian,
            p.kode_kategori, p.kode_satuan, p.unit,
            t.jumlah_pembelian * p.unit     AS qty_satuan,
            c.kode_kota, k.kode_propinsi,
            (SELECT h.tgl_berlaku FROM ms_harga_harian h
               WHERE h.kode_produk=t.kode_produk AND h.kode_cabang=t.kode_cabang
                 AND h.tgl_berlaku<=t.tgl_transaksi
               ORDER BY h.tgl_berlaku DESC LIMIT 1) AS tgl_harga
        FROM tr_penjualan t
        LEFT JOIN ms_produk p ON p.kode_produk=t.kode_produk
        LEFT JOIN ms_cabang c ON c.kode_cabang=t.kode_cabang
        LEFT JOIN ms_kota   k ON k.kode_kota=c.kode_kota
    """)
    con.execute("ALTER TABLE fact_penjualan ADD COLUMN harga INTEGER")
    con.execute("ALTER TABLE fact_penjualan ADD COLUMN modal INTEGER")
    con.execute("ALTER TABLE fact_penjualan ADD COLUMN biaya_cabang INTEGER")
    con.execute("""
        UPDATE fact_penjualan SET (harga, modal, biaya_cabang) = (
            SELECT h.harga_berlaku_cabang, h.modal_cabang, h.biaya_cabang FROM ms_harga_harian h
            WHERE h.kode_produk=fact_penjualan.kode_produk AND h.kode_cabang=fact_penjualan.kode_cabang
              AND h.tgl_berlaku=fact_penjualan.tgl_harga)
        WHERE tgl_harga IS NOT NULL
    """)
    con.execute("ALTER TABLE fact_penjualan ADD COLUMN nilai_penjualan INTEGER")
    con.execute("ALTER TABLE fact_penjualan ADD COLUMN nilai_modal INTEGER")
    con.execute("UPDATE fact_penjualan SET nilai_penjualan = jumlah_pembelian*harga, nilai_modal = jumlah_pembelian*modal")
    for cols in [("tanggal",), ("kode_kasir", "tanggal")]:
        con.execute(f'CREATE INDEX "idx_fact_{"_".join(cols)}" ON fact_penjualan ({",".join(cols)})')
    # Agregat harian per cabang x produk (dipakai sebagian besar grafik; semua filter
    # tanggal/cabang/kategori/produk/satuan tetap berlaku karena grain-nya produk-harian).
    con.execute("""
        CREATE TABLE agg_produk_harian AS
        SELECT tanggal, bulan, kode_cabang, kode_kota, kode_propinsi, kode_produk, kode_kategori,
               kode_satuan, COUNT(*) AS n_baris, SUM(jumlah_pembelian) AS jumlah,
               SUM(qty_satuan) AS qty_satuan, SUM(nilai_penjualan) AS nilai_penjualan,
               SUM(nilai_modal) AS nilai_modal, COUNT(DISTINCT kode_kasir) AS n_kasir
        FROM fact_penjualan
        GROUP BY tanggal, kode_cabang, kode_produk
    """)
    con.execute('CREATE INDEX "idx_agg_tanggal" ON agg_produk_harian (tanggal)')
    a_rows, a_qty, a_val = con.execute(
        "SELECT TOTAL(n_baris), TOTAL(jumlah), TOTAL(nilai_penjualan) FROM agg_produk_harian").fetchone()
    f_val, = con.execute("SELECT TOTAL(nilai_penjualan) FROM fact_penjualan").fetchone()
    if int(a_rows) != con.execute("SELECT COUNT(*) FROM fact_penjualan").fetchone()[0] or a_val != f_val:
        raise ImportError_("agg_produk_harian tidak konsisten dengan fact_penjualan")
    total, = con.execute("SELECT COUNT(*) FROM fact_penjualan").fetchone()
    src, = con.execute("SELECT COUNT(*) FROM tr_penjualan").fetchone()
    no_price, = con.execute("SELECT COUNT(*) FROM fact_penjualan WHERE harga IS NULL").fetchone()
    qty_src, = con.execute("SELECT TOTAL(jumlah_pembelian) FROM tr_penjualan").fetchone()
    qty_fact, = con.execute("SELECT TOTAL(jumlah_pembelian) FROM fact_penjualan").fetchone()
    con.commit()
    if total != src or qty_src != qty_fact:
        raise ImportError_("fact_penjualan tidak konsisten dengan tr_penjualan")
    log(f"fact_penjualan: {total:,} baris, tanpa harga cocok: {no_price:,}")
    return {"rows": total, "rows_without_price": no_price, "qty_match": qty_src == qty_fact}


# ---------------------------------------------------------------------------
# 6. Cek status & ensure
# ---------------------------------------------------------------------------
def read_meta(db_path: Path = DEFAULT_DB) -> dict | None:
    if not db_path.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute('SELECT key, value FROM "_import_meta"').fetchall()
        con.close()
        return {k: json.loads(v) for k, v in rows}
    except sqlite3.Error:
        return None


def check_db(sql_path: Path = DEFAULT_SQL, db_path: Path = DEFAULT_DB) -> tuple[bool, str]:
    meta = read_meta(db_path)
    if meta is None:
        return False, "Database SQLite belum ada atau tidak memiliki metadata import."
    if meta.get("importer_version") != IMPORTER_VERSION:
        return False, "Versi importer berubah."
    if not meta.get("validation", {}).get("ok"):
        return False, "Import sebelumnya tidak lolos validasi."
    if sql_path.exists():
        st = sql_path.stat()
        if st.st_size != meta.get("source_size") or sha256_file(sql_path) != meta.get("source_sha256"):
            return False, "File SQL sumber berubah (hash berbeda)."
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        for t, n in meta["row_counts"].items():
            if con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] != n:
                con.close()
                return False, f"Jumlah baris {t} tidak sesuai metadata."
        con.execute("SELECT 1 FROM fact_penjualan LIMIT 1")
        ok, = con.execute("PRAGMA quick_check").fetchone()
        con.close()
        if ok != "ok":
            return False, "PRAGMA quick_check gagal."
    except sqlite3.Error as e:
        return False, f"Database rusak: {e}"
    return True, "Database valid dan sesuai dengan file SQL sumber."


def ensure_database(sql_path: Path = DEFAULT_SQL, db_path: Path = DEFAULT_DB, force: bool = False) -> dict:
    if not force:
        ok, reason = check_db(sql_path, db_path)
        if ok:
            log(reason + " Import dilewati.")
            return read_meta(db_path)
        if not sql_path.exists() and db_path.exists():
            log("File SQL sumber tidak ada; memakai database yang ada.")
            return read_meta(db_path)
        log(f"Perlu import: {reason}")
    return run_import(sql_path, db_path)


def main():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(errors="replace")  # konsol Windows non-UTF-8
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Import SQL dump phi_minimart ke SQLite")
    ap.add_argument("--sql", default=str(DEFAULT_SQL))
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--rebuild", action="store_true", help="paksa bangun ulang database")
    ap.add_argument("--check", action="store_true", help="hanya cek status database")
    a = ap.parse_args()
    sql_path, db_path = Path(a.sql), Path(a.db)
    if a.check:
        ok, reason = check_db(sql_path, db_path)
        print(("VALID: " if ok else "TIDAK VALID: ") + reason)
        sys.exit(0 if ok else 1)
    try:
        meta = ensure_database(sql_path, db_path, force=a.rebuild)
    except ImportError_ as e:
        log(f"IMPORT GAGAL: {e}")
        sys.exit(2)
    print("\nRingkasan jumlah baris (sumber = SQLite):")
    for t, info in meta["validation"]["tables"].items():
        print(f"  {t:<18} {info['expected_rows']:>9,} = {info['actual_rows']:>9,}  "
              f"{'OK' if info['row_match'] else 'BEDA'}")
    print("Relasi (baris tanpa pasangan):")
    for k, v in meta["validation"]["relations"].items():
        print(f"  {k:<55} {v}")
    d = meta["validation"]["derived"]
    print(f"fact_penjualan: {d['rows']:,} baris; tanpa harga cocok: {d['rows_without_price']:,}")


if __name__ == "__main__":
    main()
