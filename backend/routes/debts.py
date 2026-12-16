"""
routes/debts.py — 欠款追蹤 API

GET    /admin/api/debts                              列出欠款
POST   /admin/api/debts                              新增欠款
GET    /admin/api/debts/<id>                         取得單筆欠款
PUT    /admin/api/debts/<id>                         更新欠款
DELETE /admin/api/debts/<id>                         刪除欠款
POST   /admin/api/debts/<id>/repay                   新增還款
POST   /admin/api/debts/<id>/members/<idx>/repay     分帳成員還款
POST   /admin/api/debts/<id>/settle                  切換結清狀態
PUT    /admin/api/debts/<id>/members/<idx>/pay       群組成員付款切換
"""

import json
import logging
from datetime import datetime

from bson import ObjectId, json_util
from pymongo import ReturnDocument
from flask import Blueprint, jsonify, request

import db
from extensions import (
    _cache_invalidate_user,
    limiter,
    require_auth,
    validate_amount,
    validate_category,
    validate_date,
    validate_location,
    validate_non_negative_amount,
    validate_objectid,
)
from routes.records import _get_location_balance, _resolve_wallet_id, _shortfall

logger = logging.getLogger(__name__)

bp = Blueprint("debts", __name__)

# 欠款產生的記帳分類：建立時（選擇入帳）與還款時
OPEN_CATEGORY = {"lent": "借出", "borrowed": "借入"}
REPAY_CATEGORY = {"lent": "債務收回", "borrowed": "債務償還"}


def _covers(paid, target):
    """已付是否已達應付（四捨五入到分再比，避免浮點相加差一點點）。"""
    return round(paid or 0, 2) >= round(target or 0, 2)


# 比較金額時容許的浮點誤差（不到半分）
_CENT_EPS = 0.005


def _remaining(target, paid):
    return max(0.0, round((target or 0) - (paid or 0), 2))


def _fmt_amount(value):
    text = f"{value:,.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _overpay_response(debt_type, remaining):
    """還款超過剩餘金額：回 400 並說明最多可還（收）多少。"""
    verb = "收" if debt_type == "lent" else "還"
    return (
        jsonify(
            {
                "error": f"超過剩餘金額，最多可{verb} {_fmt_amount(remaining)}",
                "max_amount": remaining,
            }
        ),
        400,
    )


def _paid_at_most(field, limit):
    """條件：已付欄位不超過 limit（舊文件可能沒有這個欄位，視為 0）。"""
    return {"$or": [{field: {"$lte": limit}}, {field: {"$exists": False}}]}


CASH_SHORT_MSG = "現金不足，請改從銀行付款，或先到錢包管理把錢領出來"


def _flow_target(data, user_oid, flow_type, amount):
    """解析欠款金流要記到哪個錢包與位置（銀行／現金）。

    兩者都沒帶 → (True, {})：維持舊行為（記錄不帶錢包與位置）。
    帶了就驗證；從現金付出且現金不夠時回 409，不讓現金變成負數。
    回傳 (True, 欄位 dict) 或 (False, (錯誤訊息, 狀態碼))。
    """
    wallet_raw = data.get("wallet_id")
    location_raw = data.get("location")
    if wallet_raw in (None, "") and location_raw in (None, ""):
        return True, {}
    valid, wallet_id = _resolve_wallet_id(wallet_raw, user_oid)
    if not valid:
        return False, (wallet_id, 400)
    valid, location = validate_location(location_raw, required=True)
    if not valid:
        return False, (location, 400)
    if flow_type == "expense" and location == "cash":
        balance = _get_location_balance(user_oid, wallet_id, "cash")
        if _shortfall(balance, amount) > 0:
            return False, (CASH_SHORT_MSG, 409)
    return True, {"wallet_id": wallet_id, "location": location}


def _flow_category(data, default):
    """還款可改分類（例如別人代墊的晚餐改記成「晚餐」）；沒帶用預設。"""
    raw = data.get("category")
    if raw in (None, ""):
        return True, default
    return validate_category(raw)


def _enrich_debt(item):
    """多人分帳欠款附加動態計算欄位"""
    members = item.get("members") or []
    if members:
        item["total_members"] = len(members)
        item["paid_members"] = sum(1 for m in members if m.get("is_settled", False))
        item["pending_receivable"] = sum(
            max(0, m.get("share", 0) - m.get("paid_amount", 0))
            for m in members
            if not m.get("is_settled", False)
        )
    return item


@bp.route("/admin/api/debts", methods=["GET"])
@limiter.limit("100 per minute")
@require_auth
def get_debts():
    """列出所有欠款記錄"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    try:
        user_oid = ObjectId(request.user_id)
        query = {"user_id": user_oid}

        debt_type = request.args.get("type")
        if debt_type in ("lent", "borrowed", "group"):
            query["debt_type"] = debt_type

        show_settled = request.args.get("show_settled", "false").lower() == "true"
        if not show_settled:
            query["is_settled"] = {"$ne": True}

        items = list(db.debts_collection.find(query).sort("created_at", -1))
        items = [_enrich_debt(i) for i in items]
        return json.loads(json_util.dumps(items)), 200
    except Exception as e:
        logger.error(f"取得欠款列表失敗: {e}")
        return jsonify({"error": "取得欠款失敗"}), 500


@bp.route("/admin/api/debts", methods=["POST"])
@limiter.limit("50 per minute")
@require_auth
def create_debt():
    """新增欠款記錄"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    try:
        data = request.get_json(silent=True)
        if not data:
            return jsonify({"error": "無效的請求資料"}), 400

        debt_type = data.get("debt_type")
        if debt_type not in ("lent", "borrowed"):
            return jsonify({"error": "debt_type 必須為 lent 或 borrowed"}), 400

        user_oid = ObjectId(request.user_id)
        now = datetime.now()

        if not data.get("person"):
            return jsonify({"error": "請輸入對象姓名或標題"}), 400
        valid, amount = validate_amount(data.get("amount", 0))
        if not valid:
            return jsonify({"error": "請輸入有效金額"}), 400

        raw_members = data.get("members") or []
        members = []
        for m in raw_members:
            name = str(m.get("name", "")).strip()[:50]
            if not name:
                continue
            valid, share = validate_non_negative_amount(m.get("share", 0))
            if not valid:
                return jsonify({"error": "分帳份額必須為有效的非負數字"}), 400
            members.append(
                {
                    "name": name,
                    "share": share,
                    "paid_amount": 0.0,
                    "is_settled": False,
                }
            )

        # 選擇入帳：借出時錢從錢包付出（支出「借出」），借入時錢進錢包（收入「借入」）。
        # 不選就只記欠款本身（例如別人代墊，沒有實際拿到錢）。
        open_type = "expense" if debt_type == "lent" else "income"
        open_flow = None
        if data.get("record_flow"):
            ok, target = _flow_target(data, user_oid, open_type, amount)
            if not ok:
                return jsonify({"error": target[0]}), target[1]
            if not target:
                return jsonify({"error": "請選擇錢包與位置（銀行或現金）"}), 400
            open_flow = target

        debt_date = data.get("date", now.strftime("%Y-%m-%d"))
        valid_date, date_err = validate_date(debt_date)
        if not valid_date:
            return jsonify({"error": date_err}), 400

        doc = {
            "user_id": user_oid,
            "debt_type": debt_type,
            "person": str(data["person"])[:50],
            "amount": amount,
            "reason": str(data.get("reason", ""))[:200],
            "date": debt_date,
            "paid_amount": 0.0,
            "is_settled": False,
            "repayments": [],
            "members": members,
            "created_at": now,
            "updated_at": now,
        }

        result = db.debts_collection.insert_one(doc)
        if open_flow is not None:
            db.accounting_records_collection.insert_one(
                {
                    "type": open_type,
                    "amount": amount,
                    "category": OPEN_CATEGORY[debt_type],
                    "date": debt_date,
                    "description": f"{'借給' if debt_type == 'lent' else '向'}"
                    f"{doc['person']}{'' if debt_type == 'lent' else '借'}",
                    "debt_id": result.inserted_id,
                    "debt_role": "open",
                    "auto_generated": True,
                    "photos": [],
                    "created_at": now,
                    "updated_at": now,
                    "user_id": user_oid,
                    **open_flow,
                }
            )
            _cache_invalidate_user(request.user_id)
        logger.info(f"新增欠款記錄 (type={debt_type}, user: {request.email})")
        return (
            jsonify({"id": str(result.inserted_id), "message": "欠款記錄已新增"}),
            201,
        )
    except Exception as e:
        logger.error(f"新增欠款失敗: {e}")
        return jsonify({"error": "新增欠款失敗"}), 500


@bp.route("/admin/api/debts/<debt_id>", methods=["GET"])
@limiter.limit("100 per minute")
@require_auth
def get_single_debt(debt_id):
    """取得單筆欠款記錄"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    if not validate_objectid(debt_id):
        return jsonify({"error": "無效的 ID"}), 400
    try:
        item = db.debts_collection.find_one(
            {"_id": ObjectId(debt_id), "user_id": ObjectId(request.user_id)}
        )
        if not item:
            return jsonify({"error": "找不到該記錄或無權限存取"}), 404
        item = _enrich_debt(item)
        return json.loads(json_util.dumps(item)), 200
    except Exception as e:
        logger.error(f"取得單筆欠款失敗: {e}")
        return jsonify({"error": "取得欠款失敗"}), 500


@bp.route("/admin/api/debts/<debt_id>", methods=["PUT"])
@limiter.limit("50 per minute")
@require_auth
def update_debt(debt_id):
    """更新欠款記錄"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    if not validate_objectid(debt_id):
        return jsonify({"error": "無效的 ID"}), 400
    try:
        data = request.get_json(silent=True)
        if not data:
            return jsonify({"error": "無效的請求資料"}), 400

        user_oid = ObjectId(request.user_id)
        existing = db.debts_collection.find_one(
            {"_id": ObjectId(debt_id), "user_id": user_oid}
        )
        if not existing:
            return jsonify({"error": "找不到該記錄或無權限修改"}), 404

        update_fields = {}

        if "person" in data:
            update_fields["person"] = str(data["person"])[:50]
        if "amount" in data:
            valid, amount = validate_amount(data["amount"])
            if not valid:
                return jsonify({"error": "請輸入有效金額"}), 400
            update_fields["amount"] = amount
        if "reason" in data:
            update_fields["reason"] = str(data["reason"])[:200]
        if "date" in data:
            update_fields["date"] = data["date"]
        if "members" in data:
            members = []
            for m in data["members"] or []:
                name = str(m.get("name", "")).strip()[:50]
                if not name:
                    continue
                valid_share, share = validate_non_negative_amount(m.get("share", 0))
                valid_paid, paid = validate_non_negative_amount(m.get("paid_amount", 0))
                if not (valid_share and valid_paid):
                    return jsonify({"error": "分帳金額必須為有效的非負數字"}), 400
                members.append(
                    {
                        "name": name,
                        "share": share,
                        "paid_amount": paid,
                        "is_settled": bool(m.get("is_settled", False))
                        or (share > 0 and _covers(paid, share)),
                    }
                )
            update_fields["members"] = members
            # 成員改了，欠款層級的已付與結清要跟著重算
            if members:
                update_fields["paid_amount"] = round(
                    sum(m["paid_amount"] for m in members), 2
                )
                update_fields["is_settled"] = all(m["is_settled"] for m in members)

        if not update_fields:
            return jsonify({"error": "沒有可更新的欄位"}), 400

        db.debts_collection.update_one(
            {"_id": ObjectId(debt_id)},
            {"$set": {**update_fields, "updated_at": datetime.now()}},
        )
        logger.info(f"更新欠款記錄 {debt_id} (user: {request.email})")
        return jsonify({"message": "欠款記錄已更新"}), 200
    except Exception as e:
        logger.error(f"更新欠款失敗: {e}")
        return jsonify({"error": "更新欠款失敗"}), 500


@bp.route("/admin/api/debts/<debt_id>", methods=["DELETE"])
@limiter.limit("50 per minute")
@require_auth
def delete_debt(debt_id):
    """刪除欠款記錄"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    if not validate_objectid(debt_id):
        return jsonify({"error": "無效的 ID"}), 400
    try:
        result = db.debts_collection.delete_one(
            {"_id": ObjectId(debt_id), "user_id": ObjectId(request.user_id)}
        )
        if result.deleted_count == 0:
            return jsonify({"error": "找不到該記錄或無權限刪除"}), 404

        if db.accounting_records_collection is not None:
            db.accounting_records_collection.update_many(
                {"debt_id": ObjectId(debt_id), "auto_generated": True},
                {"$set": {"debt_deleted": True}},
            )

        logger.info(f"刪除欠款記錄 {debt_id} (user: {request.email})")
        return jsonify({"message": "欠款記錄已刪除"}), 200
    except Exception as e:
        logger.error(f"刪除欠款失敗: {e}")
        return jsonify({"error": "刪除欠款失敗"}), 500


@bp.route("/admin/api/debts/<debt_id>/repay", methods=["POST"])
@limiter.limit("50 per minute")
@require_auth
def add_repayment(debt_id):
    """新增還款記錄"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    if not validate_objectid(debt_id):
        return jsonify({"error": "無效的 ID"}), 400
    try:
        data = request.get_json(silent=True)
        if not data:
            return jsonify({"error": "無效的請求資料"}), 400

        valid, repay_amount = validate_amount(data.get("amount", 0))
        if not valid:
            return jsonify({"error": "請輸入有效還款金額"}), 400

        repay_date = data.get("date", datetime.now().strftime("%Y-%m-%d"))
        valid_date, date_err = validate_date(repay_date)
        if not valid_date:
            return jsonify({"error": date_err}), 400

        user_oid = ObjectId(request.user_id)
        existing = db.debts_collection.find_one(
            {"_id": ObjectId(debt_id), "user_id": user_oid}
        )
        if not existing:
            return jsonify({"error": "找不到該記錄或無權限操作"}), 404
        if existing.get("members"):
            return jsonify({"error": "多人分帳請使用分帳成員還款功能"}), 400

        debt_type = existing.get("debt_type")
        total = existing.get("amount", 0)
        remaining = _remaining(total, existing.get("paid_amount"))
        if repay_amount - remaining > _CENT_EPS:
            return _overpay_response(debt_type, remaining)
        sync_type = "income" if debt_type == "lent" else "expense"
        ok, target = _flow_target(data, user_oid, sync_type, repay_amount)
        if not ok:
            return jsonify({"error": target[0]}), target[1]
        ok, sync_category = _flow_category(
            data, REPAY_CATEGORY.get(debt_type, "債務償還")
        )
        if not ok:
            return jsonify({"error": sync_category}), 400

        record_oid = ObjectId()
        repayment = {
            "amount": repay_amount,
            "date": repay_date,
            "note": str(data.get("note", ""))[:100],
            # 對應的記帳記錄：明細刪改那筆記錄時才找得到這一項（2c）
            "record_id": record_oid,
        }
        # 原子累加：不依賴先前讀到的 paid_amount，同時送來的還款不會互相蓋掉
        # 條件寫入：同時送出的還款各自沒超額、加起來卻超過時，後到的會被擋下
        updated = db.debts_collection.find_one_and_update(
            {
                "_id": ObjectId(debt_id),
                "user_id": user_oid,
                **_paid_at_most("paid_amount", total - repay_amount + _CENT_EPS),
            },
            {
                "$push": {"repayments": repayment},
                "$inc": {"paid_amount": repay_amount},
                "$set": {"updated_at": datetime.now()},
            },
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            current = db.debts_collection.find_one(
                {"_id": ObjectId(debt_id), "user_id": user_oid}
            )
            if not current:
                return jsonify({"error": "找不到該記錄或無權限操作"}), 404
            return _overpay_response(
                debt_type, _remaining(total, current.get("paid_amount"))
            )
        is_settled = bool(updated.get("is_settled")) or _covers(
            updated.get("paid_amount"), updated.get("amount")
        )
        if is_settled and not updated.get("is_settled"):
            # 還款只會讓已付變多，所以只會從未結清變結清，不會有後寫蓋回未結清的問題
            db.debts_collection.update_one(
                {"_id": ObjectId(debt_id)}, {"$set": {"is_settled": True}}
            )

        person = existing.get("person", "")
        try:
            sync_record = {
                "_id": record_oid,
                "type": sync_type,
                "amount": repay_amount,
                "category": sync_category,
                "date": repayment["date"],
                "description": f"還款：{person}",
                "debt_id": ObjectId(debt_id),
                "debt_role": "repayment",
                "auto_generated": True,
                "photos": [],
                "created_at": datetime.now(),
                "user_id": user_oid,
                **target,
            }
            db.accounting_records_collection.insert_one(sync_record)
            _cache_invalidate_user(request.user_id)
        except Exception as sync_err:
            logger.error(f"還款同步寫入記帳失敗: {sync_err}")
            return (
                jsonify(
                    {
                        "message": "還款記錄已新增，但記帳同步失敗，請手動補記",
                        "is_settled": is_settled,
                        "sync_failed": True,
                    }
                ),
                200,
            )

        logger.info(f"新增還款 {repay_amount} 到欠款 {debt_id} (user: {request.email})")
        return jsonify({"message": "還款記錄已新增", "is_settled": is_settled}), 200
    except Exception as e:
        logger.error(f"新增還款失敗: {e}")
        return jsonify({"error": "新增還款失敗"}), 500


@bp.route("/admin/api/debts/<debt_id>/members/<int:member_idx>/repay", methods=["POST"])
@limiter.limit("50 per minute")
@require_auth
def repay_member(debt_id, member_idx):
    """分帳成員還款"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    if not validate_objectid(debt_id):
        return jsonify({"error": "無效的 ID"}), 400
    try:
        data = request.get_json(silent=True)
        if not data:
            return jsonify({"error": "無效的請求資料"}), 400

        valid, repay_amount = validate_amount(data.get("amount", 0))
        if not valid:
            return jsonify({"error": "請輸入有效還款金額"}), 400

        repay_date = data.get("date", datetime.now().strftime("%Y-%m-%d"))
        valid_date, date_err = validate_date(repay_date)
        if not valid_date:
            return jsonify({"error": date_err}), 400

        user_oid = ObjectId(request.user_id)
        existing = db.debts_collection.find_one(
            {"_id": ObjectId(debt_id), "user_id": user_oid}
        )
        if not existing:
            return jsonify({"error": "找不到該記錄或無權限操作"}), 404

        members = existing.get("members") or []
        if member_idx < 0 or member_idx >= len(members):
            return jsonify({"error": "無效的成員索引"}), 400

        debt_type = existing.get("debt_type")
        sync_type = "income" if debt_type == "lent" else "expense"
        ok, target = _flow_target(data, user_oid, sync_type, repay_amount)
        if not ok:
            return jsonify({"error": target[0]}), target[1]
        ok, sync_category = _flow_category(
            data, REPAY_CATEGORY.get(debt_type, "債務償還")
        )
        if not ok:
            return jsonify({"error": sync_category}), 400

        member = members[member_idx]
        share = member.get("share", 0)
        remaining = _remaining(share, member.get("paid_amount"))
        if repay_amount - remaining > _CENT_EPS:
            return _overpay_response(debt_type, remaining)

        # 原子累加成員與欠款層級的已付，不依賴先前讀到的值；條件寫入擋掉同時超額
        prefix = f"members.{member_idx}"
        updated = db.debts_collection.find_one_and_update(
            {
                "_id": ObjectId(debt_id),
                "user_id": user_oid,
                prefix: {"$exists": True},
                **_paid_at_most(
                    f"{prefix}.paid_amount", share - repay_amount + _CENT_EPS
                ),
            },
            {
                "$inc": {
                    f"{prefix}.paid_amount": repay_amount,
                    "paid_amount": repay_amount,
                },
                "$set": {"updated_at": datetime.now()},
            },
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            current = db.debts_collection.find_one(
                {"_id": ObjectId(debt_id), "user_id": user_oid}
            )
            cur_members = (current or {}).get("members") or []
            if member_idx >= len(cur_members):
                return jsonify({"error": "找不到該記錄或無權限操作"}), 404
            return _overpay_response(
                debt_type,
                _remaining(share, cur_members[member_idx].get("paid_amount")),
            )
        upd_member = updated["members"][member_idx]
        if not upd_member.get("is_settled") and _covers(
            upd_member.get("paid_amount"), upd_member.get("share")
        ):
            db.debts_collection.update_one(
                {"_id": ObjectId(debt_id)}, {"$set": {f"{prefix}.is_settled": True}}
            )
        # 先寫自己的結清標記再重讀：兩位成員同時還清時，後讀的一方一定看得到兩個標記
        latest = db.debts_collection.find_one({"_id": ObjectId(debt_id)}) or updated
        latest_members = latest.get("members") or []
        all_settled = bool(latest_members) and all(
            m.get("is_settled", False) for m in latest_members
        )
        if all_settled and not latest.get("is_settled"):
            db.debts_collection.update_one(
                {"_id": ObjectId(debt_id)}, {"$set": {"is_settled": True}}
            )

        member_name = member.get("name", "")
        try:
            sync_record = {
                "type": sync_type,
                "amount": repay_amount,
                "category": sync_category,
                "date": repay_date,
                "description": f"還款：{member_name}",
                "debt_id": ObjectId(debt_id),
                "debt_role": "repayment",
                "debt_member_idx": member_idx,
                "auto_generated": True,
                "photos": [],
                "created_at": datetime.now(),
                "user_id": user_oid,
                **target,
            }
            db.accounting_records_collection.insert_one(sync_record)
            _cache_invalidate_user(request.user_id)
        except Exception as sync_err:
            logger.error(f"成員還款同步寫入記帳失敗: {sync_err}")
            return (
                jsonify(
                    {
                        "message": "還款已記錄，但記帳同步失敗，請手動補記",
                        "is_settled": all_settled,
                        "sync_failed": True,
                    }
                ),
                200,
            )

        logger.info(
            f"成員還款 {repay_amount} (debt={debt_id}, member={member_idx}, user: {request.email})"
        )
        return jsonify({"message": "還款已記錄", "is_settled": all_settled}), 200
    except Exception as e:
        logger.error(f"成員還款失敗: {e}")
        return jsonify({"error": "還款失敗"}), 500


@bp.route("/admin/api/debts/<debt_id>/settle", methods=["POST"])
@limiter.limit("50 per minute")
@require_auth
def toggle_settle_debt(debt_id):
    """切換欠款結清狀態"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    if not validate_objectid(debt_id):
        return jsonify({"error": "無效的 ID"}), 400
    try:
        user_oid = ObjectId(request.user_id)
        existing = db.debts_collection.find_one(
            {"_id": ObjectId(debt_id), "user_id": user_oid}
        )
        if not existing:
            return jsonify({"error": "找不到該記錄或無權限操作"}), 404

        new_settled = not existing.get("is_settled", False)
        db.debts_collection.update_one(
            {"_id": ObjectId(debt_id)},
            {"$set": {"is_settled": new_settled, "updated_at": datetime.now()}},
        )
        logger.info(
            f"切換欠款結清狀態 {debt_id} → {new_settled} (user: {request.email})"
        )
        return jsonify({"message": "狀態已更新", "is_settled": new_settled}), 200
    except Exception as e:
        logger.error(f"切換結清狀態失敗: {e}")
        return jsonify({"error": "更新狀態失敗"}), 500


@bp.route("/admin/api/debts/<debt_id>/members/<int:member_idx>/pay", methods=["PUT"])
@limiter.limit("50 per minute")
@require_auth
def toggle_member_pay(debt_id, member_idx):
    """群組分帳：切換成員已付款狀態"""
    if db.debts_collection is None:
        return jsonify({"error": "資料庫未初始化"}), 500
    if not validate_objectid(debt_id):
        return jsonify({"error": "無效的 ID"}), 400
    try:
        user_oid = ObjectId(request.user_id)
        existing = db.debts_collection.find_one(
            {"_id": ObjectId(debt_id), "user_id": user_oid}
        )
        if not existing:
            return jsonify({"error": "找不到該記錄或無權限操作"}), 404
        if existing.get("debt_type") != "group":
            return jsonify({"error": "此功能僅適用於群組分帳"}), 400

        members = existing.get("members", [])
        if member_idx < 0 or member_idx >= len(members):
            return jsonify({"error": "無效的成員索引"}), 400

        members[member_idx]["paid"] = not members[member_idx].get("paid", False)
        all_paid = all(m.get("paid", False) for m in members)

        db.debts_collection.update_one(
            {"_id": ObjectId(debt_id)},
            {
                "$set": {
                    "members": members,
                    "is_settled": all_paid,
                    "updated_at": datetime.now(),
                }
            },
        )
        return jsonify({"message": "成員付款狀態已更新", "is_settled": all_paid}), 200
    except Exception as e:
        logger.error(f"切換成員付款狀態失敗: {e}")
        return jsonify({"error": "更新狀態失敗"}), 500


def migrate_group_debts():
    """一次性遷移：將 debt_type='group' 的舊文件轉為 debt_type='lent' 新格式（幂等）"""
    if db.debts_collection is None:
        return
    try:
        old_docs = list(db.debts_collection.find({"debt_type": "group"}))
        if not old_docs:
            return
        migrated = 0
        for doc in old_docs:
            old_members = doc.get("members", [])
            new_members = []
            total_paid = 0.0
            for m in old_members:
                share = float(m.get("share", 0))
                paid = bool(m.get("paid", False))
                paid_amount = share if paid else 0.0
                total_paid += paid_amount
                new_members.append(
                    {
                        "name": m.get("name", ""),
                        "share": share,
                        "paid_amount": paid_amount,
                        "is_settled": paid,
                    }
                )
            all_settled = (
                all(m["is_settled"] for m in new_members) if new_members else False
            )
            db.debts_collection.update_one(
                {"_id": doc["_id"]},
                {
                    "$set": {
                        "debt_type": "lent",
                        "person": doc.get("title", "群組分帳"),
                        "amount": float(doc.get("total_amount", 0)),
                        "paid_amount": total_paid,
                        "is_settled": all_settled,
                        "repayments": [],
                        "members": new_members,
                    },
                    "$unset": {"title": "", "total_amount": ""},
                },
            )
            migrated += 1
        logger.info(f"[Migration] 群組分帳遷移完成：共遷移 {migrated} 筆")
    except Exception as e:
        logger.error(f"[Migration] 群組分帳遷移失敗: {e}")
