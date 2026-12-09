"""
app.py — Phimart Interactive Analytics Dashboard (Flask).

Saat dijalankan pertama kali, aplikasi memanggil importer.ensure_database():
  * bila data/phi_minimart.db belum ada / tidak valid / file SQL berubah -> import ulang otomatis
  * bila sudah valid -> import dilewati
Paksa bangun ulang:  python app.py --rebuild   atau   python importer.py --rebuild
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:  # python-dotenv opsional
    pass

from flask import Flask, jsonify, request, send_from_directory

import importer

BASE_DIR = Path(__file__).resolve().parent
SQL_PATH = Path(os.getenv("PHIMART_SQL_PATH", BASE_DIR / "data" / "phi_minimart.sql"))
DB_PATH = Path(os.getenv("PHIMART_DB_PATH", BASE_DIR / "data" / "phi_minimart.db"))
os.environ["PHIMART_DB_PATH"] = str(DB_PATH)

import data_service as ds  # noqa: E402  (membaca PHIMART_DB_PATH)
import analisis_inferensia as inf  # noqa: E402

app = Flask(__name__, static_folder=str(BASE_DIR / "static"), static_url_path="/static")
app.json.sort_keys = False
app.json.ensure_ascii = False


@app.after_request
def _headers(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(ValueError)
def _bad_request(e):
    return jsonify({"error": str(e)}), 400


@app.errorhandler(Exception)
def _server_error(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return jsonify({"error": e.description}), e.code
    app.logger.exception("Kesalahan server")
    return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.get("/api/health")
def health():
    ok, reason = importer.check_db(SQL_PATH, DB_PATH)
    return jsonify({"status": "ok" if ok else "warning", "database": reason})


@app.get("/api/meta")
def api_meta():
    return jsonify(ds.meta())


@app.get("/api/overview")
def api_overview():
    return jsonify(ds.overview(ds.Filters(request.args)))


@app.get("/api/produk")
def api_produk():
    return jsonify(ds.produk_tab(ds.Filters(request.args), request.args.get("satuan_fokus")))


@app.get("/api/karyawan")
def api_karyawan():
    return jsonify(ds.karyawan_tab(ds.Filters(request.args)))


@app.get("/api/penjualan")
def api_penjualan():
    return jsonify(ds.penjualan_tab(ds.Filters(request.args)))


@app.get("/api/penjualan/detail")
def api_detail():
    a = request.args
    try:
        page, size = int(a.get("page", 1)), int(a.get("size", 25))
    except ValueError:
        raise ValueError("page/size harus bilangan bulat")
    return jsonify(ds.detail(ds.Filters(a), (a.get("q") or "").strip()[:100],
                             a.get("sort", "tanggal"), a.get("order", "asc"), page, size))


@app.get("/api/inferensia")
def api_inferensia():
    alpha = float(request.args.get("alpha", inf.ALPHA))
    if alpha not in (0.01, 0.05, 0.1):
        raise ValueError("alpha harus 0.01, 0.05, atau 0.1")
    return jsonify(inf.run_all(ds.Filters(request.args), alpha))


def prepare_database(force: bool = False) -> None:
    t = time.time()
    try:
        importer.ensure_database(SQL_PATH, DB_PATH, force=force)
    except importer.ImportError_ as e:
        print(f"\n[app] IMPORT DATABASE GAGAL:\n{e}\nAplikasi tidak dijalankan.", file=sys.stderr)
        sys.exit(2)
    ok, reason = importer.check_db(SQL_PATH, DB_PATH)
    if not ok:
        print(f"[app] Database tidak valid: {reason}", file=sys.stderr)
        sys.exit(2)
    print(f"[app] Database siap ({time.time() - t:.1f} detik): {DB_PATH}")

if __name__ != "__main__":
    # Dijalankan oleh gunicorn (Render): pastikan database ada & valid
    prepare_database()

if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(errors="replace")  # konsol Windows non-UTF-8
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Phimart Interactive Analytics Dashboard")
    ap.add_argument("--rebuild", action="store_true", help="bangun ulang database dari file SQL")
    ap.add_argument("--host", default=os.getenv("PHIMART_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("PHIMART_PORT", "5000")))
    args = ap.parse_args()
    prepare_database(force=args.rebuild)
    ds.master()  # pemanasan cache master data
    print(f"[app] Buka http://{args.host}:{args.port} di browser. Tekan CTRL+C untuk berhenti.")
    app.run(host=args.host, port=args.port, debug=os.getenv("FLASK_DEBUG") == "1", use_reloader=False)


