"""
routes/io.py — 匯出 / 匯入 API

GET  /admin/api/accounting/export  匯出記帳記錄（CSV / Excel）或完整備份（JSON，格式 2.0；
     `format=zip` 為 JSON 加照片，串流送出）
POST /admin/api/accounting/import  匯入備份：
     - 格式 2.0（完整備份）：`?mode=merge`（預設，合併）或 `?mode=replace`（整批還原）
     - zip（含照片）：multipart 欄位 `file`，上限 `backup_zip.MAX_ZIP_BYTES`
     - 舊格式 1.0（只有記錄六個欄位）：只能合併
"""

import csv
import logging
from datetime import datetime
from io import BytesIO, StringIO
from urllib.parse import quote

import openpyxl
from bson import ObjectId, json_util
from bson.json_util import RELAXED_JSON_OPTIONS
from flask import Blueprint, Response, jsonify, request
from openpyxl.styles import Alignment, Font, PatternFill
from werkzeug.exceptions import RequestEntityTooLarge

import backup
import backup_zip
import db
from extensions import (
    _cache_invalidate_user,
    limiter,
    require_auth,
    validate_amount,
    validate_category,
    validate_date,
    validate_record_type,
)

logger = logging.getLogger(__name__)

bp = Blueprint("io", __name__)

# 單次匯入的筆數上限（每筆要查重再寫入，過多會長時間卡住後端）
MAX_IMPORT_RECORDS = 20000

# 備份 JSON 的 ObjectId／時間用 Extended JSON（{"$oid"}、{"$date"}）表示，讀回來是
# naive UTC datetime，與資料庫存的一致
BACKUP_JSON_OPTIONS = RELAXED_JSON_OPTIONS.with_options(tz_aware=False)

# 試算表會把這些開頭的儲存格當公式執行（\t、\r 是繞過檢查的常見手法）
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def neutralize_formula(value):
    """匯出 CSV 時，字串若以公式字元開頭就加上單引號，讓試算表當成純文字。

    只處理字串；數字、None 原樣回傳。
    """
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _dump_backup(backup_data: dict) -> bytes:
    return json_util.dumps(
        backup_data,
        json_options=BACKUP_JSON_OPTIONS,
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")


def _backup_range():
    """備份（json／zip）的日期範圍：(範圍或 None, 錯誤訊息或 None)。起訖都給才算。"""
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    if not (start_date and end_date):
        return None, None
    for value in (start_date, end_date):
        valid, err = validate_date(value)
        if not valid:
            return None, err
    if start_date > end_date:
        return None, "開始日期不能晚於結束日期"
    return (start_date, end_date), None


def _backup_filename(prefix: str, date_range, ext: str) -> str:
    if date_range:
        return f"{prefix}_{date_range[0]}_至_{date_range[1]}.{ext}"
    return f"{prefix}_{datetime.now().strftime('%Y%m%d')}.{ext}"


def _export_zip():
    """備份＋照片，串流送出 zip（不先在記憶體或硬碟組好整份檔案）。"""
    date_range, err = _backup_range()
    if err:
        return jsonify({"error": err}), 400
    user_oid = ObjectId(request.user_id)
    backup_data = backup.build_backup(user_oid, date_range=date_range)
    entries = backup_zip.photo_entries(user_oid, backup_data["records"])
    filename = _backup_filename("記帳備份含照片", date_range, "zip")
    logger.info(
        f"匯出 zip 備份：{backup_data['count']} 筆記錄、{len(entries)} 張照片"
        f" (user: {request.email})"
    )
    return Response(
        backup_zip.stream_zip(_dump_backup(backup_data), entries),
        mimetype="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=\"backup.zip\"; filename*=UTF-8''{quote(filename)}",
        },
    )


def _restore_response(mode: str, stats: dict):
    _cache_invalidate_user(request.user_id)
    rec = stats["records"]
    logger.info(f"還原備份 (mode={mode}): {stats} (user: {request.email})")
    return (
        jsonify(
            {
                "version": backup.BACKUP_VERSION,
                "mode": mode,
                "imported": rec["imported"],
                "duplicates": rec["duplicates"],
                "invalid": rec["invalid"],
                "total": rec["imported"] + rec["duplicates"] + rec["invalid"],
                "details": stats,
            }
        ),
        200,
    )


def _import_zip(mode: str):
    """multipart 上傳的 zip 備份（欄位 file）；檔案由 werkzeug 放在暫存檔。"""
    try:
        upload = request.files.get("file")
    except RequestEntityTooLarge:
        limit_mb = backup_zip.MAX_ZIP_BYTES // (1024 * 1024)
        return jsonify({"error": f"備份檔超過 {limit_mb}MB，無法匯入"}), 413
    if upload is None:
        return jsonify({"error": "請上傳 zip 備份檔（欄位 file）"}), 400
    user_oid = ObjectId(request.user_id)
    try:
        data, zf, photos = backup_zip.open_backup_zip(
            upload.stream, BACKUP_JSON_OPTIONS
        )
        with zf:
            stats = backup.restore_backup(
                data, user_oid, mode, MAX_IMPORT_RECORDS, photo_source=photos
            )
    except backup.BackupError as e:
        return jsonify({"error": str(e)}), 400
    return _restore_response(mode, stats)


@bp.route("/admin/api/accounting/export", methods=["GET"])
@limiter.limit("10 per hour")
@require_auth
def export_accounting_records():
    """匯出記帳記錄為 CSV 或 Excel 檔案"""
    if db.accounting_records_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500

    try:
        start_date = request.args.get("start_date")
        end_date = request.args.get("end_date")
        record_type = request.args.get("type")
        export_format = request.args.get("format", "csv")
        if export_format not in ("csv", "xlsx", "json", "zip"):
            export_format = "csv"
        if export_format == "zip":
            return _export_zip()
        backup_range = None
        if export_format == "json":
            backup_range, range_err = _backup_range()
            if range_err:
                return jsonify({"error": range_err}), 400

        query = {"user_id": ObjectId(request.user_id)}

        if export_format != "json":
            if start_date and end_date:
                valid_start, start_err = validate_date(start_date)
                valid_end, end_err = validate_date(end_date)
                if not valid_start or not valid_end:
                    return (
                        jsonify({"error": start_err if not valid_start else end_err}),
                        400,
                    )
                query["date"] = {"$gte": start_date, "$lte": end_date}

            if record_type:
                valid, type_err = validate_record_type(record_type)
                if not valid:
                    return jsonify({"error": type_err}), 400
                query["type"] = record_type

        headers = ["日期", "類型", "分類", "金額", "描述", "支出類型"]

        raw_records = list(
            db.accounting_records_collection.find(query).sort("date", -1)
        )
        record_count = len(raw_records)

        filename_base = "記帳備份" if export_format == "json" else "記帳記錄"
        if export_format == "json" and backup_range:
            filename_base += f"_{backup_range[0]}_至_{backup_range[1]}"
        elif export_format != "json" and start_date and end_date:
            filename_base += f"_{start_date}_至_{end_date}"
        else:
            filename_base += f"_{datetime.now().strftime('%Y%m%d')}"

        if export_format == "json":
            backup_data = backup.build_backup(
                ObjectId(request.user_id), date_range=backup_range
            )
            record_count = backup_data["count"]
            filename = filename_base + ".json"
            response = Response(
                _dump_backup(backup_data),
                mimetype="application/json",
                headers={
                    "Content-Disposition": f"attachment; filename=\"backup.json\"; filename*=UTF-8''{quote(filename)}",
                },
            )
        elif export_format == "xlsx":
            rows = []
            for record in raw_records:
                type_zh = {
                    "income": "收入",
                    "expense": "支出",
                    "transfer": "轉帳",
                    "restricted": "受限資金",
                }.get(record.get("type"), "支出")
                expense_type_zh = {
                    "fixed": "固定支出",
                    "variable": "變動支出",
                    "onetime": "一次性支出",
                }.get(record.get("expense_type", ""), "")
                rows.append(
                    [
                        record.get("date", ""),
                        type_zh,
                        record.get("category", ""),
                        record.get("amount", 0),
                        record.get("description", ""),
                        expense_type_zh,
                    ]
                )

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "記帳記錄"

            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(
                start_color="2563EB", end_color="2563EB", fill_type="solid"
            )
            header_align = Alignment(horizontal="center")

            ws.append(headers)
            for col_idx, cell in enumerate(ws[1], start=1):
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_align

            for row in rows:
                ws.append(row)

            # openpyxl 會把「=」開頭的字串寫成公式；明確標成文字，開啟時不會執行
            for data_row in ws.iter_rows(min_row=2):
                for cell in data_row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        cell.data_type = "s"

            ws.freeze_panes = "A2"

            col_widths = [12, 8, 12, 10, 30, 12]
            for i, width in enumerate(col_widths, start=1):
                ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = width

            xlsx_output = BytesIO()
            wb.save(xlsx_output)
            xlsx_output.seek(0)

            filename = filename_base + ".xlsx"
            response = Response(
                xlsx_output.read(),
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={
                    "Content-Disposition": f"attachment; filename=\"records.xlsx\"; filename*=UTF-8''{quote(filename)}",
                },
            )
        else:
            rows = []
            for record in raw_records:
                type_zh = {
                    "income": "收入",
                    "expense": "支出",
                    "transfer": "轉帳",
                    "restricted": "受限資金",
                }.get(record.get("type"), "支出")
                expense_type_zh = {
                    "fixed": "固定支出",
                    "variable": "變動支出",
                    "onetime": "一次性支出",
                }.get(record.get("expense_type", ""), "")
                rows.append(
                    [
                        record.get("date", ""),
                        type_zh,
                        record.get("category", ""),
                        record.get("amount", 0),
                        record.get("description", ""),
                        expense_type_zh,
                    ]
                )

            output = StringIO()
            writer = csv.writer(output)
            writer.writerow(headers)
            for row in rows:
                writer.writerow([neutralize_formula(cell) for cell in row])

            filename = filename_base + ".csv"
            output.seek(0)
            bom_output = "\ufeff" + output.getvalue()

            response = Response(
                bom_output.encode("utf-8"),
                mimetype="text/csv",
                headers={
                    "Content-Disposition": f"attachment; filename=\"records.csv\"; filename*=UTF-8''{quote(filename)}",
                    "Content-Type": "text/csv; charset=utf-8-sig",
                },
            )

        logger.info(
            f"匯出 {record_count} 筆記帳記錄 ({export_format}) (user: {request.email})"
        )
        return response

    except Exception as e:
        logger.error(f"匯出記帳記錄失敗: {e}")
        return jsonify({"error": "匯出失敗"}), 500


@bp.route("/admin/api/accounting/import", methods=["POST"])
@limiter.limit("5 per hour")
@require_auth
def import_accounting_records():
    """從 JSON 備份檔匯入記帳記錄"""
    if db.accounting_records_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500

    try:
        mode = request.args.get("mode", "merge")
        if mode not in backup.MODES:
            return jsonify({"error": "匯入模式必須是 merge 或 replace"}), 400
        # zip（含照片）走 multipart；只有這條路放寬上傳上限，要在讀 body 之前設定
        if request.mimetype == "multipart/form-data":
            request.max_content_length = backup_zip.MAX_ZIP_BYTES
            return _import_zip(mode)

        # 用 json_util 解析，格式 2.0 的 {"$oid"}／{"$date"} 才能還原成 ObjectId／datetime。
        # 壞 JSON 回 400「格式錯誤」，不被下面的 except Exception 吞成 500
        try:
            data = json_util.loads(
                request.get_data(as_text=True), json_options=BACKUP_JSON_OPTIONS
            )
        except Exception:
            data = None

        if backup.is_v2(data):
            user_oid = ObjectId(request.user_id)
            try:
                stats = backup.restore_backup(data, user_oid, mode, MAX_IMPORT_RECORDS)
            except backup.BackupError as e:
                return jsonify({"error": str(e)}), 400
            return _restore_response(mode, stats)

        if mode != "merge":
            return (
                jsonify({"error": "舊格式備份只能合併，不能整批還原"}),
                400,
            )
        if (
            not isinstance(data, dict)
            or "records" not in data
            or not isinstance(data["records"], list)
        ):
            return jsonify({"error": "格式錯誤：需要包含 records 陣列"}), 400
        if len(data["records"]) > MAX_IMPORT_RECORDS:
            return (
                jsonify(
                    {"error": f"單次最多匯入 {MAX_IMPORT_RECORDS:,} 筆，請分批匯入"}
                ),
                400,
            )

        user_oid = ObjectId(request.user_id)
        imported = 0
        duplicates = 0
        invalid = 0

        for item in data["records"]:
            if not isinstance(item, dict):
                invalid += 1
                continue

            record_type = item.get("type", "")
            amount = item.get("amount")
            category = item.get("category", "")
            date = item.get("date", "")

            valid_type, _ = validate_record_type(record_type)
            valid_amount, _ = validate_amount(amount)
            valid_date, _ = validate_date(date)
            # 分類只收字串，並存整理（去頭尾空白）後的值
            valid_category, clean_category = validate_category(category)

            # 舊格式沒有銀行／現金與配對資訊，轉帳、受限資金寫進來會是壞資料
            if record_type in ("transfer", "restricted"):
                valid_type = False

            if not (valid_type and valid_amount and valid_date and valid_category):
                invalid += 1
                continue
            category = clean_category

            description = str(item.get("description", "")).strip()[:500]
            expense_type = item.get("expense_type", "")
            if expense_type not in ("fixed", "variable", "onetime"):
                expense_type = ""

            existing = db.accounting_records_collection.find_one(
                {
                    "user_id": user_oid,
                    "date": date,
                    "type": record_type,
                    "amount": float(amount),
                    "category": category,
                    "description": description,
                }
            )
            if existing:
                duplicates += 1
                continue

            db.accounting_records_collection.insert_one(
                {
                    "user_id": user_oid,
                    "type": record_type,
                    "amount": float(amount),
                    "category": category,
                    "date": date,
                    "description": description,
                    "expense_type": expense_type,
                    "photos": [],
                    "created_at": datetime.now(),
                }
            )
            imported += 1

        if imported:
            # 統計有 5 分鐘快取；新增資料後要清掉，否則統計頁看到舊數字
            _cache_invalidate_user(request.user_id)

        total = imported + duplicates + invalid
        logger.info(
            f"匯入記帳記錄: 新增={imported}, 重複={duplicates}, 無效={invalid} (user: {request.email})"
        )
        return (
            jsonify(
                {
                    "imported": imported,
                    "duplicates": duplicates,
                    "invalid": invalid,
                    "total": total,
                }
            ),
            200,
        )

    except Exception as e:
        logger.error(f"匯入記帳記錄失敗: {e}")
        return jsonify({"error": "匯入失敗"}), 500
