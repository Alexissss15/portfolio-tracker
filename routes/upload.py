import io
import threading
import pandas as pd
from flask import Blueprint, request, jsonify, render_template
from werkzeug.utils import secure_filename

from config import UPLOAD_DIR, ALLOWED_EXTENSIONS
from services.csv_importer import import_ib_csv
from services.csv_importer_bd import import_bd_csv, detect_bd
from services.csv_importer_tr import import_tr_csv, detect_tr
from services.market_data import enrich_portfolio
from models.portfolio import ACCOUNTS, Portfolio

bp = Blueprint("upload", __name__)


def _allowed(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _auto_detect_broker(content: bytes, filename: str = "") -> str:
    if filename.lower().endswith((".xlsx", ".xls")):
        return "BD"
    try:
        text = content.decode("utf-8-sig", errors="replace")
    except Exception:
        return "IB"
    if detect_bd(text):
        return "BD"
    if detect_tr(text):
        return "TR"
    return "IB"


@bp.route("/upload", methods=["GET"])
def upload_page():
    return render_template("upload.html", accounts=ACCOUNTS)


@bp.route("/api/upload", methods=["POST"])
def upload_csv():
    files  = request.files.getlist("file")
    broker = request.form.get("broker", "auto").strip().upper()

    if not files or all(f.filename == "" for f in files):
        return jsonify({"error": "No file selected"}), 400

    all_warnings    = []
    total_positions = 0
    total_trades    = 0
    total_symbols   = 0

    for file in files:
        if not file.filename:
            continue
        if not _allowed(file.filename):
            all_warnings.append(f"{file.filename} ignoré (pas un CSV)")
            continue

        content  = file.read()
        filename = secure_filename(file.filename)
        (UPLOAD_DIR / filename).write_bytes(content)

        detected = broker if broker != "AUTO" else _auto_detect_broker(content, file.filename)

        try:
            if detected == "BD":
                result = import_bd_csv(content, account="BD")
            elif detected == "TR":
                result = import_tr_csv(content, account="TR")
            else:
                result = import_ib_csv(content)
        except Exception as exc:
            all_warnings.append(f"{file.filename} : {exc}")
            continue

        s = result["summary"]
        total_positions = s.get("positions", total_positions)
        total_trades   += s.get("trades", 0)
        total_symbols   = s.get("total_symbols", total_symbols)
        all_warnings   += result.get("errors", [])

    def _bg_enrich():
        try:
            p = Portfolio.load()
            enrich_portfolio(p)
            p.save()
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("Background enrich failed: %s", exc)

    threading.Thread(target=_bg_enrich, daemon=True).start()

    return jsonify({
        "success":   True,
        "enriching": True,
        "summary": {
            "positions":     total_positions,
            "trades":        total_trades,
            "total_symbols": total_symbols,
        },
        "warnings": all_warnings,
    })


@bp.route("/api/debug/file", methods=["POST"])
def debug_file():
    file = request.files.get("file")
    if not file:
        return jsonify({"error": "no file"}), 400

    content = file.read()
    result = {"filename": file.filename, "size": len(content), "sheets": []}

    if content[:4] in (b'PK\x03\x04', b'\xd0\xcf\x11\xe0'):
        try:
            xl = pd.ExcelFile(io.BytesIO(content))
            result["type"] = "excel"
            result["sheet_names"] = xl.sheet_names
            for sheet in xl.sheet_names:
                raw = pd.read_excel(xl, sheet_name=sheet, header=None, dtype=str).fillna("")
                result["sheets"].append({
                    "name": sheet, "rows": len(raw), "cols": len(raw.columns),
                    "first_5_rows": raw.head(5).values.tolist(),
                })
        except Exception as e:
            result["error"] = str(e)
    else:
        try:
            for enc in ("utf-8-sig", "utf-8", "latin-1"):
                try:
                    text = content.decode(enc); break
                except Exception:
                    continue
            result["type"] = "csv"
            result["first_8_lines"] = text.splitlines()[:8]
        except Exception as e:
            result["error"] = str(e)

    return jsonify(result)
