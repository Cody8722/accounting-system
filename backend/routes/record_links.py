"""
routes/record_links.py — 配對記錄的連動（docs/ROADMAP_v2.md 2c）

記帳記錄之間的配對關係：
- 支出 `source_transfer_id` → 現金不足時自動產生的提領轉帳
- 收入拆出的受限資金 `linked_income_id` → 收入
- 解鎖後：受限資金本身變成收入（`unlocked_at`），另產生一筆支出 `source_restricted_id`

編輯其中一筆時，依使用者 2026-12-16 的定案連動另一筆；本模組只放這些規則與
共用的位置餘額計算，路由本身仍在 records.py。
"""

import math
from datetime import datetime

from flask import jsonify

import db

CASH_WITHDRAWAL_UNIT = 1000  # 支出現金不足時，從銀行提領的最小單位（無條件進位）
_CENT_EPS = 0.005

PAIRED_TYPE_MSG = "這筆記錄有配對的記錄（受限資金或解鎖），類型不能修改"


def _get_location_balance(user_oid, wallet_id, location, exclude_ids=None):
    """計算指定 (帳戶, 位置) 目前餘額：收入 − 支出 + 轉入 − 轉出。
    wallet_id 可為 None（未分類帳戶），與其他帳戶一樣視為獨立的一個桶。
    exclude_ids：計算時排除的記錄（編輯時排除自己與自己的提領，算「改之前」的餘額）。
    """
    skip = {"_id": {"$nin": list(exclude_ids)}} if exclude_ids else {}

    def _sum(match):
        agg = list(
            db.accounting_records_collection.aggregate(
                [
                    {"$match": {**match, **skip}},
                    {"$group": {"_id": None, "total": {"$sum": "$amount"}}},
                ]
            )
        )
        return agg[0]["total"] if agg else 0.0

    base = {"user_id": user_oid, "wallet_id": wallet_id, "location": location}
    income = _sum({**base, "type": "income"})
    expense = _sum({**base, "type": "expense"})
    transfer_in = _sum(
        {
            "user_id": user_oid,
            "wallet_id": wallet_id,
            "type": "transfer",
            "to_location": location,
        }
    )
    transfer_out = _sum(
        {
            "user_id": user_oid,
            "wallet_id": wallet_id,
            "type": "transfer",
            "from_location": location,
        }
    )
    return income - expense + transfer_in - transfer_out


def _shortfall(balance, amount):
    """餘額付 amount 還差多少（算到分，<= 0 代表夠付）。
    直接拿加總出來的浮點數比大小會誤判：100.1 + 200.2 < 300.3。
    """
    return round(amount - balance, 2)


def withdrawal_for(deficit):
    """缺額要提領多少：以提領單位無條件進位，不缺就是 0。"""
    if deficit <= 0:
        return 0
    return math.ceil(deficit / CASH_WITHDRAWAL_UNIT) * CASH_WITHDRAWAL_UNIT


def cash_insufficient_response(cash_balance, deficit, withdrawal):
    return (
        jsonify(
            {
                "error": "cash_insufficient",
                "message": (
                    f"現金不足，需從銀行提領 NT$ {withdrawal:,.0f} 補齊，是否確認？"
                ),
                "cash_balance": cash_balance,
                "deficit": deficit,
                "withdrawal_amount": withdrawal,
            }
        ),
        409,
    )


def _coll():
    return db.accounting_records_collection


def _final(update_data, existing, key):
    return update_data[key] if key in update_data else existing.get(key)


def _changed(update_data, existing, key):
    return key in update_data and update_data[key] != existing.get(key)


def _date_fields(update_data, existing):
    """配對記錄要跟著改日期時一起套的欄位：有新時間戳就帶上，只改日期就移除舊時間戳。"""
    if "date" not in update_data:
        return {}, {}
    fields = {"date": update_data["date"]}
    for key in ("occurred_at", "tz_offset_min"):
        if key in update_data:
            fields[key] = update_data[key]
    if "occurred_at" in fields or update_data["date"] == existing.get("date"):
        return fields, {}
    return fields, {"occurred_at": "", "tz_offset_min": ""}


def _plan_withdrawal(existing, update_data, data, user_oid, now):
    """支出的自動提領跟著編輯調整。回傳 (錯誤回應或 None, 主記錄更新後要做的事)。

    - 改大／換錢包／收入改支出而現金不足：要確認（同新增），確認後提領調大或新增
    - 改小：提領縮到剛好夠，不需要就刪掉（使用者定案「提領跟著縮小」）
    - 改成收入：提領刪掉
    - 提領跟著支出搬錢包、改日期
    """
    old_type = existing.get("type")
    new_type = _final(update_data, existing, "type")
    transfer_id = existing.get("source_transfer_id")
    transfer = (
        _coll().find_one({"_id": transfer_id, "user_id": user_oid})
        if transfer_id
        else None
    )
    later = []

    def drop_transfer():
        update_data["source_transfer_id"] = None
        if transfer is not None:
            later.append(
                lambda: _coll().delete_one(
                    {"_id": transfer["_id"], "user_id": user_oid}
                )
            )

    if new_type == "income":
        if transfer_id:
            drop_transfer()
        return None, later
    if new_type != "expense":
        return None, later

    type_changed = new_type != old_type
    if type_changed:
        # 支出的位置一律由系統判斷，不沿用收入當初選的
        update_data["location"] = "cash"
    wallet_id = _final(update_data, existing, "wallet_id")
    date_set, date_unset = _date_fields(update_data, existing)
    # 前端儲存會把整張表單重送，要比的是值有沒有變，不是欄位有沒有帶
    relevant = (
        type_changed
        or _changed(update_data, existing, "amount")
        or _changed(update_data, existing, "wallet_id")
    )
    if not relevant or _final(update_data, existing, "location") != "cash":
        if transfer is not None and date_set:
            ops = {"$set": {**date_set, "updated_at": now}}
            if date_unset:
                ops["$unset"] = date_unset
            later.append(lambda: _coll().update_one({"_id": transfer["_id"]}, ops))
        return None, later

    exclude = [existing["_id"]] + ([transfer["_id"]] if transfer else [])
    cash = _get_location_balance(user_oid, wallet_id, "cash", exclude)
    deficit = _shortfall(cash, _final(update_data, existing, "amount"))
    need = withdrawal_for(deficit)
    have = transfer["amount"] if transfer else 0
    if need - have > _CENT_EPS and not data.get("confirm_withdrawal"):
        return cash_insufficient_response(cash, deficit, need - have), later

    if need <= 0:
        if transfer_id:
            drop_transfer()
        return None, later
    if transfer is not None:
        ops = {
            "$set": {
                "amount": need,
                "wallet_id": wallet_id,
                **date_set,
                "updated_at": now,
            }
        }
        if date_unset:
            ops["$unset"] = date_unset
        later.append(lambda: _coll().update_one({"_id": transfer["_id"]}, ops))
        return None, later

    # 新增提領：先寫轉帳再寫支出（同新增時的順序，失敗時多的是可回溯的轉帳）
    time_fields = {
        k: existing[k]
        for k in ("occurred_at", "tz_offset_min")
        if k in existing and k not in date_unset
    }
    time_fields.update(date_set)
    inserted = _coll().insert_one(
        {
            "user_id": user_oid,
            "type": "transfer",
            "wallet_id": wallet_id,
            "from_location": "bank",
            "to_location": "cash",
            "amount": need,
            "date": _final(update_data, existing, "date"),
            "description": "支出現金不足，自動提領",
            "auto_generated": True,
            "photos": [],
            "created_at": now,
            "updated_at": now,
            **time_fields,
        }
    )
    update_data["source_transfer_id"] = inserted.inserted_id
    return None, later


def prepare_edit(existing, update_data, data, user_oid):
    """編輯記錄前檢查並規劃配對記錄的連動。

    回傳 (錯誤回應或 None, finalize)：主記錄寫入成功後呼叫 finalize() 套用連動。
    update_data 可能被補上 location／source_transfer_id。
    """
    now = datetime.now()
    record_id = existing["_id"]
    old_type = existing.get("type")
    type_changed = _final(update_data, existing, "type") != old_type

    # 欠款產生的記錄：類型不能改；金額只先檢查剩餘，真正寫入欠款放在 finalize
    # （延遲 import：debts.py 會 import records.py，模組層 import 會循環）
    from routes import debt_links

    debt_error, debt_apply = debt_links.prepare_record_edit(
        existing, update_data, user_oid
    )
    if debt_error is not None:
        return debt_error, None

    if existing.get("source_restricted_id"):
        unlock_partner = {"_id": existing["source_restricted_id"], "user_id": user_oid}
    elif existing.get("unlocked_at"):
        unlock_partner = {"source_restricted_id": record_id, "user_id": user_oid}
    else:
        unlock_partner = None
    locked_restricted = {
        "user_id": user_oid,
        "linked_income_id": record_id,
        "type": "restricted",
    }
    has_locked = old_type == "income" and _coll().count_documents(locked_restricted) > 0

    if type_changed and (unlock_partner or has_locked):
        return (jsonify({"error": PAIRED_TYPE_MSG}), 400), None

    later = []
    if unlock_partner is None:
        error, later = _plan_withdrawal(existing, update_data, data, user_oid, now)
        if error is not None:
            return error, None
    else:
        # 解鎖收入與解鎖支出：金額雙向同步、錢包一起搬；日期各自獨立（收到日／交出日）
        sync = {
            k: update_data[k]
            for k in ("amount", "wallet_id")
            if _changed(update_data, existing, k)
        }
        if old_type == "income" and _changed(update_data, existing, "location"):
            sync["location"] = update_data["location"]
        if sync:
            later.append(
                lambda: _coll().update_one(
                    unlock_partner, {"$set": {**sync, "updated_at": now}}
                )
            )

    if has_locked:
        # 還沒解鎖的受限資金跟著拆出它的收入搬錢包、位置、日期；金額各自獨立
        follow = {
            k: update_data[k]
            for k in ("wallet_id", "location", "date")
            if _changed(update_data, existing, k)
        }
        if follow:
            later.append(
                lambda: _coll().update_many(
                    locked_restricted, {"$set": {**follow, "updated_at": now}}
                )
            )

    def finalize():
        for op in later:
            op()
        if debt_apply is not None:
            debt_apply()

    return None, finalize
