"""
routes/debt_links.py — 欠款產生的記帳記錄被刪改時連動欠款（docs/ROADMAP_v2.md 2c）

使用者 2026-12-16 定案「刪除退回、金額也同步」：
- 在明細刪掉還款產生的記錄：欠款已付退回、還款紀錄移除，因這筆而結清的變回未結清
- 改金額：欠款已付跟著調整，超過剩餘就拒絕並提示最多可改成多少；改日期：還款紀錄跟著改
- 欠款產生的記錄（含建立時的借出／借入）不能改類型

使用者 2026-12-26 定案：在明細改「借出／借入」記錄的金額，欠款金額一起改；
改得比已還的少、或多人分帳（不知道差額算給誰）就拒絕。

記錄與欠款的對應：新資料記錄帶 `debt_role`（open／repayment）、成員還款帶
`debt_member_idx`，還款紀錄帶 `record_id`；舊資料沒有這些欄位時，以描述「還款：名字」
找成員、以金額＋日期找還款紀錄。
"""

import logging
from datetime import datetime

from flask import jsonify
from pymongo import ReturnDocument

import db
from routes.debts import (
    _CENT_EPS,
    _covers,
    _fmt_amount,
    _overpay_response,
    _paid_at_most,
    _remaining,
)

logger = logging.getLogger(__name__)

REPAY_PREFIX = "還款："
OPEN_TYPE = {"lent": "expense", "borrowed": "income"}
MEMBERS_AMOUNT_MSG = "這筆是多人分帳的欠款，金額不能在這裡修改"
TYPE_LOCKED_MSG = "這筆是欠款產生的記錄，類型不能修改"


def is_repayment_record(record):
    if not record.get("debt_id"):
        return False
    role = record.get("debt_role")
    if role:
        return role == "repayment"
    return str(record.get("description") or "").startswith(REPAY_PREFIX)


def _is_open_record(debt, record):
    """建立欠款時記的借出／借入。舊資料沒有 debt_role，用收支方向分辨
    （借出是支出、收回是收入；借入相反），備註使用者可能改過，不能拿來判斷。"""
    role = record.get("debt_role")
    if role:
        return role == "open"
    return record.get("type") == OPEN_TYPE.get(debt.get("debt_type"))


def _member_index(debt, record):
    members = debt.get("members") or []
    if not members:
        return None
    idx = record.get("debt_member_idx")
    if isinstance(idx, int) and 0 <= idx < len(members):
        return idx
    if record.get("debt_role"):
        # 新資料沒帶成員索引：是欠款層級的還款
        return None
    name = str(record.get("description") or "")[len(REPAY_PREFIX) :]
    return next((i for i, m in enumerate(members) if m.get("name") == name), None)


def _entry_index(debt, record):
    entries = debt.get("repayments") or []
    for i, entry in enumerate(entries):
        if entry.get("record_id") == record["_id"]:
            return i
    amount = record.get("amount") or 0
    for i, entry in enumerate(entries):
        if (
            "record_id" not in entry
            and abs((entry.get("amount") or 0) - amount) < _CENT_EPS
            and entry.get("date") == record.get("date")
        ):
            return i
    return None


def _flip(now_covered, settled, was_covered):
    """結清旗標：付滿就結清；付不滿且原本是因付滿而結清的才改回未結清
    （使用者手動結清、沒付滿的欠款不動）。"""
    if now_covered and not settled:
        return True
    if not now_covered and settled and was_covered:
        return False
    return settled


def _settle_updates(before, after, member_idx):
    sets = {}
    members = after.get("members") or []
    before_members = before.get("members") or []
    flags = [bool(m.get("is_settled", False)) for m in members]
    if member_idx is not None and member_idx < len(members):
        m = members[member_idx]
        bm = before_members[member_idx] if member_idx < len(before_members) else m
        flags[member_idx] = _flip(
            _covers(m.get("paid_amount"), m.get("share")),
            flags[member_idx],
            _covers(bm.get("paid_amount"), bm.get("share")),
        )
        if flags[member_idx] != bool(m.get("is_settled", False)):
            sets[f"members.{member_idx}.is_settled"] = flags[member_idx]
    settled = bool(after.get("is_settled"))
    if members:
        before_all = bool(before_members) and all(
            m.get("is_settled", False) for m in before_members
        )
        top = _flip(all(flags), settled, before_all)
    else:
        top = _flip(
            _covers(after.get("paid_amount"), after.get("amount")),
            settled,
            _covers(before.get("paid_amount"), before.get("amount")),
        )
    if top != settled:
        sets["is_settled"] = top
    return sets


def _normalized_paid(after, member_idx):
    """$inc 後把已付四捨五入到分、不讓它變負（舊資料可能本來就對不上）。"""
    sets = {}
    paid = after.get("paid_amount") or 0
    fixed = round(max(0.0, paid), 2)
    if fixed != paid:
        sets["paid_amount"] = fixed
    members = after.get("members") or []
    if member_idx is not None and member_idx < len(members):
        m_paid = members[member_idx].get("paid_amount") or 0
        m_fixed = round(max(0.0, m_paid), 2)
        if m_fixed != m_paid:
            sets[f"members.{member_idx}.paid_amount"] = m_fixed
    return sets


def _check_raise(debt, record, member_idx, delta):
    """金額改大時檢查剩餘：超過就回 400，提示這筆最多可改成多少。"""
    if delta <= 0:
        return None
    old_amount = record.get("amount") or 0
    if member_idx is not None:
        m = debt["members"][member_idx]
        remaining = _remaining(m.get("share", 0), m.get("paid_amount"))
    else:
        remaining = _remaining(debt.get("amount", 0), debt.get("paid_amount"))
    if delta - remaining > _CENT_EPS:
        return _overpay_response(
            debt.get("debt_type"), round(old_amount + remaining, 2)
        )
    return None


def _apply(debt, record, user_oid, delta, entry_set, remove_entry):
    member_idx = _member_index(debt, record)
    entry_idx = None if member_idx is not None else _entry_index(debt, record)
    filt = {"_id": debt["_id"], "user_id": user_oid}
    update = {"$set": {"updated_at": datetime.now()}}
    if abs(delta) >= _CENT_EPS:
        inc = {"paid_amount": delta}
        if member_idx is not None:
            prefix = f"members.{member_idx}"
            inc[f"{prefix}.paid_amount"] = delta
            if delta > 0:
                share = debt["members"][member_idx].get("share", 0)
                filt.update(
                    _paid_at_most(f"{prefix}.paid_amount", share - delta + _CENT_EPS)
                )
        elif delta > 0:
            filt.update(
                _paid_at_most("paid_amount", debt.get("amount", 0) - delta + _CENT_EPS)
            )
        update["$inc"] = inc
    if entry_idx is not None:
        entries = list(debt.get("repayments") or [])
        if remove_entry:
            # 整個陣列寫回，並要求長度沒變：期間有新還款加入就不會被蓋掉
            filt["repayments"] = {"$size": len(entries)}
            update["$set"]["repayments"] = (
                entries[:entry_idx] + entries[entry_idx + 1 :]
            )
        for key, value in (entry_set or {}).items():
            update["$set"][f"repayments.{entry_idx}.{key}"] = value

    coll = db.debts_collection
    after = coll.find_one_and_update(filt, update, return_document=ReturnDocument.AFTER)
    if after is None:
        # 同時有別的還款把剩餘吃掉了：以最新資料重新提示
        latest = coll.find_one({"_id": debt["_id"], "user_id": user_oid}) or debt
        return _check_raise(latest, record, member_idx, delta) or (
            jsonify({"error": "欠款已變動，請重新整理後再試"}),
            409,
        )
    sets = {
        **_normalized_paid(after, member_idx),
        **_settle_updates(debt, after, member_idx),
    }
    if sets:
        coll.update_one({"_id": debt["_id"]}, {"$set": sets})
    return None


def _find_debt(record, user_oid):
    if db.debts_collection is None:
        return None
    return db.debts_collection.find_one({"_id": record["debt_id"], "user_id": user_oid})


def on_record_deleted(record, user_oid):
    """還款產生的記帳記錄被刪掉：欠款已付退回、還款紀錄移除。"""
    if not is_repayment_record(record):
        return
    for _ in range(2):  # 剛好有別的還款同時寫入（陣列長度變了）就重讀再試一次
        debt = _find_debt(record, user_oid)
        if debt is None:
            return
        if (
            _apply(debt, record, user_oid, -(record.get("amount") or 0), None, True)
            is None
        ):
            return


def _check_open_amount(debt, new_amount):
    """改借出／借入金額前檢查；回傳錯誤回應或 None。"""
    if debt.get("members"):
        return jsonify({"error": MEMBERS_AMOUNT_MSG}), 400
    paid = debt.get("paid_amount") or 0
    if paid - new_amount > _CENT_EPS:
        verb = "收" if debt.get("debt_type") == "lent" else "還"
        msg = f"這筆欠款已{verb} {_fmt_amount(paid)}，金額不能改得比它少"
        return jsonify({"error": msg}), 400
    return None


def _apply_open_amount(debt, new_amount, user_oid):
    """欠款金額改成和借出／借入記錄一樣，並重算結清（手動結清的不動）。"""
    coll = db.debts_collection
    after = coll.find_one_and_update(
        {
            "_id": debt["_id"],
            "user_id": user_oid,
            **_paid_at_most("paid_amount", new_amount + _CENT_EPS),
        },
        {"$set": {"amount": new_amount, "updated_at": datetime.now()}},
        return_document=ReturnDocument.AFTER,
    )
    if after is None:
        # 檢查之後剛好有還款進來、超過新金額，或欠款被刪了
        logger.warning(f"借出／借入金額未能同步到欠款 {debt['_id']}")
        return
    sets = _settle_updates({**after, "amount": debt.get("amount")}, after, None)
    if sets:
        coll.update_one({"_id": debt["_id"]}, {"$set": sets})


def prepare_record_edit(existing, update_data, user_oid):
    """編輯欠款產生的記錄前檢查；回傳 (錯誤回應或 None, 主記錄寫入後要做的事或 None)。

    先只檢查、不寫：同一次編輯還可能因為現金不足被擋（409），那時欠款不能先被改掉。
    """
    if not existing.get("debt_id"):
        return None, None
    if "type" in update_data and update_data["type"] != existing.get("type"):
        return (jsonify({"error": TYPE_LOCKED_MSG}), 400), None
    debt = _find_debt(existing, user_oid)
    if debt is None:
        return None, None

    old_amount = existing.get("amount") or 0
    new_amount = update_data.get("amount", old_amount)
    delta = round(new_amount - old_amount, 2)
    if not is_repayment_record(existing):
        if abs(delta) < _CENT_EPS or not _is_open_record(debt, existing):
            return None, None
        error = _check_open_amount(debt, new_amount)
        if error is not None:
            return error, None
        return None, lambda: _apply_open_amount(debt, new_amount, user_oid)

    entry_set = {}
    if abs(delta) >= _CENT_EPS:
        entry_set["amount"] = new_amount
    if "date" in update_data and update_data["date"] != existing.get("date"):
        entry_set["date"] = update_data["date"]
    if not entry_set:
        return None, None
    error = _check_raise(debt, existing, _member_index(debt, existing), delta)
    if error is not None:
        return error, None
    return None, lambda: _apply(debt, existing, user_oid, delta, entry_set, False)
