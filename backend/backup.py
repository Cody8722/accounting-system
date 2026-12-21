"""
backup.py — 完整備份（格式 2.0）的匯出與還原。

匯出：帶錢包、所有記錄欄位、預算、定期、欠款、自訂分類；時間欄位原樣保留。
還原：
- 合併（merge）：已存在的（同一 `_id`，或之前匯入時記下的 `source_id`）略過，其餘新增。
- 整批還原（replace）：先刪掉這個帳號現有的錢包、記錄、預算、定期、欠款，再寫入備份。
- 每筆文件盡量沿用原本的 `_id`；`_id` 已被別的文件佔用（例如還原到另一個帳號）才
  換新 ID，並把原 ID 記在 `source_id`，下次合併同一份備份時才認得出是重複。
- 文件之間的關聯（`wallet_id`、`linked_income_id`、`source_transfer_id`、
  `source_restricted_id`、`debt_id`）一律依新舊 ID 對照表改寫；對不到的設為 None。
- 照片：zip 備份（`backup_zip.py`）裡有檔案的，寫到新記錄的資料夾（`photo_id`、
  檔名沿用）；沒有的話，同一帳號還原且記錄沿用原 `_id` 時，硬碟上還在的照片照樣掛回；
  都不是就拿掉那張照片的標記，不留指向不存在檔案的照片。

不做部分寫入保護（MongoDB 單機沒有交易）：整份檔案先全部驗證完，結構有錯直接回錯，
不會先刪資料；個別文件不合法只會被略過並計入 invalid。
"""

import json
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from bson import ObjectId

import db
from extensions import (
    LOCATIONS,
    validate_amount,
    validate_category,
    validate_date,
    validate_non_negative_amount,
    validate_wallet_name,
)
from routes.categories import validate_category_config
from routes.photos import _ALLOWED_TYPES, _clean_exif, _photo_dir
from routes.records import MAX_TZ_OFFSET_MIN, _geo_field

BACKUP_VERSION = "2.0"
MODES = ("merge", "replace")

# 記錄以外的集合，單次還原的文件數上限
MAX_OTHER_DOCS = 5000
# 一次查詢／寫入的批次大小
BATCH = 1000

# 關聯欄位：值是另一份文件的 _id，還原時要改寫
RECORD_REFS = (
    "wallet_id",
    "linked_income_id",
    "source_transfer_id",
    "source_restricted_id",
    "debt_id",
)
RECURRING_REFS = ("wallet_id",)
# 記錄之間的配對（解鎖、自動提領）：部分備份要把另一半一起帶上
PAIR_REFS = ("linked_income_id", "source_transfer_id", "source_restricted_id")

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_PHOTO_ID_RE = re.compile(r"^[0-9a-f]{24}$")
_PHOTO_EXTS = {ext for ext, _check in _ALLOWED_TYPES.values()}


class BackupError(ValueError):
    """整份備份不能用（結構錯誤、超過上限）；訊息可直接給使用者看。"""


def is_v2(data: Any) -> bool:
    return isinstance(data, dict) and str(data.get("version", "")).startswith("2")


def _collections() -> Dict[str, Any]:
    # 寫入順序：被參照的在前（錢包、欠款），記錄、定期、預算在後
    return {
        "wallets": db.wallets_collection,
        "debts": db.debts_collection,
        "records": db.accounting_records_collection,
        "recurring": db.recurring_collection,
        "budget": db.accounting_budget_collection,
    }


def _user_filter(user_oid: ObjectId) -> dict:
    # 歷史資料的 user_id 可能是字串
    return {"user_id": {"$in": [user_oid, str(user_oid)]}}


# ── 匯出 ─────────────────────────────────────────────────────


def _linked_records(user_oid: ObjectId, start: str, end: str) -> List[dict]:
    """日期範圍內的記錄，加上配對到範圍外的另一半（往外指、被指到的都算，直到補齊）。"""
    coll = db.accounting_records_collection
    owner = _user_filter(user_oid)
    found = {
        d["_id"]: d for d in coll.find({**owner, "date": {"$gte": start, "$lte": end}})
    }
    frontier = list(found.values())
    while frontier:
        new_ids = list({d["_id"] for d in frontier})
        refs = list(
            {
                d[key]
                for d in frontier
                for key in PAIR_REFS
                if d.get(key) is not None and d[key] not in found
            }
        )
        queries = [{"_id": {"$in": chunk}} for chunk in _chunks(refs)]
        queries += [
            {key: {"$in": chunk}} for key in PAIR_REFS for chunk in _chunks(new_ids)
        ]
        frontier = []
        for query in queries:
            for doc in coll.find({**owner, **query}):
                if doc["_id"] not in found:
                    found[doc["_id"]] = doc
                    frontier.append(doc)
    return sorted(found.values(), key=lambda d: d["_id"])


def build_backup(
    user_oid: ObjectId,
    now: Optional[datetime] = None,
    date_range: Optional[Tuple[str, str]] = None,
) -> dict:
    """組出這個帳號的備份（尚未序列化；ObjectId、datetime 交給 json_util）。

    給 date_range（起、迄日 YYYY-MM-DD）時是部分備份：記錄只取範圍內加上配對的
    另一半，其他集合照樣整份；另記 `range`，還原時據此禁止整批還原。"""
    now = now or datetime.now()
    data: Dict[str, Any] = {
        "version": BACKUP_VERSION,
        "exported_at": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "account_id": str(user_oid),
    }
    if date_range is not None:
        data["range"] = {"start_date": date_range[0], "end_date": date_range[1]}
    for name, coll in _collections().items():
        if name == "records" and date_range is not None:
            cursor = _linked_records(user_oid, *date_range)
        else:
            cursor = coll.find(_user_filter(user_oid)).sort("_id", 1)
        docs = []
        for doc in cursor:
            doc.pop("user_id", None)
            docs.append(doc)
        data[name] = docs
    data["count"] = len(data["records"])
    user = db.users_collection.find_one({"_id": user_oid}, {"category_config": 1})
    data["category_config"] = (user or {}).get("category_config")
    return data


# ── 欄位清理 ─────────────────────────────────────────────────


def _oid(value: Any) -> Optional[ObjectId]:
    return value if isinstance(value, ObjectId) else None


def _dt(value: Any) -> Optional[datetime]:
    return value if isinstance(value, datetime) else None


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


# 原文件有這個欄位就照樣帶上（值不合法改成 None），沒有就不加，還原後欄位組成與原本一致


def _copy_datetimes(src: dict, out: dict, keys: Tuple[str, ...]) -> None:
    for key in keys:
        if key in src:
            out[key] = _dt(src[key])


def _copy_refs(src: dict, out: dict, keys: Tuple[str, ...]) -> None:
    for key in keys:
        if key in src:
            out[key] = _oid(src[key])


def _clean_photos(raw: Any) -> List[dict]:
    if not isinstance(raw, list):
        return []
    photos = []
    for p in raw[:20]:
        if not isinstance(p, dict):
            continue
        pid = p.get("id")
        filename = p.get("filename")
        content_type = p.get("content_type")
        if not isinstance(pid, str) or not _PHOTO_ID_RE.match(pid):
            continue
        if content_type not in _ALLOWED_TYPES:
            continue
        if filename != pid + _ALLOWED_TYPES[content_type][0]:
            continue
        photo = {
            "id": pid,
            "filename": filename,
            "original_filename": _text(p.get("original_filename"), 200),
            "content_type": content_type,
            "size_bytes": (
                p.get("size_bytes") if isinstance(p.get("size_bytes"), int) else 0
            ),
            "uploaded_at": _text(p.get("uploaded_at"), 40),
        }
        if isinstance(p.get("exif"), dict):
            exif = _clean_exif(json.dumps(p["exif"]))
            if exif:
                photo["exif"] = exif
        photos.append(photo)
    return photos


def clean_record(src: Any) -> Optional[dict]:
    if not isinstance(src, dict):
        return None
    rtype = src.get("type")
    if rtype not in ("income", "expense", "transfer", "restricted"):
        return None
    ok_amount, amount = validate_amount(src.get("amount"))
    ok_date, _ = validate_date(src.get("date"))
    if not (ok_amount and ok_date):
        return None
    out: Dict[str, Any] = {"type": rtype, "amount": amount, "date": src["date"]}

    category = src.get("category")
    ok_cat, clean_cat = validate_category(category)
    # 解鎖受限資金產生的收入／支出沒有分類（系統產生，靠 linked_income_id／
    # source_restricted_id 辨識），其餘收支一定要有分類
    unlock_pair = "linked_income_id" in src or "source_restricted_id" in src
    if rtype in ("income", "expense") and not ok_cat:
        if not (category is None and unlock_pair):
            return None
    if "category" in src or rtype in ("income", "expense"):
        out["category"] = clean_cat if ok_cat else None

    if rtype == "transfer":
        frm, to = src.get("from_location"), src.get("to_location")
        if frm not in LOCATIONS or to not in LOCATIONS or frm == to:
            return None
        out["from_location"] = frm
        out["to_location"] = to

    if "location" in src:
        out["location"] = src["location"] if src["location"] in LOCATIONS else None
    out["description"] = _text(src.get("description"), 500)
    if "expense_type" in src:
        expense_type = src["expense_type"]
        out["expense_type"] = (
            expense_type if expense_type in ("fixed", "variable", "onetime") else None
        )

    _copy_refs(src, out, RECORD_REFS)
    _copy_datetimes(src, out, ("created_at", "updated_at", "unlocked_at"))
    if out.get("created_at") is None:
        out["created_at"] = datetime.now()

    occurred_at = _dt(src.get("occurred_at"))
    tz = src.get("tz_offset_min")
    if (
        occurred_at is not None
        and isinstance(tz, int)
        and not isinstance(tz, bool)
        and abs(tz) <= MAX_TZ_OFFSET_MIN
    ):
        out["occurred_at"] = occurred_at
        out["tz_offset_min"] = tz

    if src.get("geo") is not None:
        out.update(_geo_field({"geo": src.get("geo")}))
    for flag in ("auto_generated", "debt_deleted"):
        if isinstance(src.get(flag), bool):
            out[flag] = src[flag]
    # 欠款產生的記錄是開帳還是還款、哪位成員（2c 刪改連動欠款用）
    if src.get("debt_role") in ("open", "repayment"):
        out["debt_role"] = src["debt_role"]
    member_idx = src.get("debt_member_idx")
    if isinstance(member_idx, int) and not isinstance(member_idx, bool):
        if member_idx >= 0:
            out["debt_member_idx"] = member_idx
    if "photos" in src:
        out["photos"] = _clean_photos(src["photos"])
    return out


def clean_wallet(src: Any) -> Optional[dict]:
    if not isinstance(src, dict):
        return None
    ok, name = validate_wallet_name(src.get("name"))
    if not ok:
        return None
    out = {
        "name": name,
        "icon": _text(src.get("icon"), 40) or None,
        "color": _text(src.get("color"), 40) or None,
        "is_default": src.get("is_default") is True,
        "archived": src.get("archived") is True,
    }
    if out["archived"]:
        out["is_default"] = False
    _copy_datetimes(src, out, ("created_at", "updated_at"))
    if out.get("created_at") is None:
        out["created_at"] = datetime.now()
    return out


def _clean_repayments(raw: Any) -> List[dict]:
    out = []
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict):
            continue
        ok_amount, amount = validate_amount(r.get("amount"))
        ok_date, _ = validate_date(r.get("date"))
        if ok_amount and ok_date:
            entry = {
                "amount": amount,
                "date": r["date"],
                "note": _text(r.get("note"), 100),
            }
            # 對應的記帳記錄（2c）；還原時跟其他關聯一樣依新舊 ID 改寫
            if "record_id" in r:
                entry["record_id"] = _oid(r["record_id"])
            out.append(entry)
    return out


def _clean_members(raw: Any) -> List[dict]:
    out = []
    for m in raw if isinstance(raw, list) else []:
        if not isinstance(m, dict):
            continue
        name = _text(m.get("name"), 50)
        ok_share, share = validate_non_negative_amount(m.get("share", 0))
        ok_paid, paid = validate_non_negative_amount(m.get("paid_amount", 0))
        if name and ok_share and ok_paid:
            out.append(
                {
                    "name": name,
                    "share": share,
                    "paid_amount": paid,
                    "is_settled": m.get("is_settled") is True,
                }
            )
    return out


def clean_debt(src: Any) -> Optional[dict]:
    if not isinstance(src, dict):
        return None
    if src.get("debt_type") not in ("lent", "borrowed"):
        return None
    person = _text(src.get("person"), 50)
    ok_amount, amount = validate_amount(src.get("amount"))
    ok_date, _ = validate_date(src.get("date"))
    ok_paid, paid = validate_non_negative_amount(src.get("paid_amount", 0))
    if not (person and ok_amount and ok_date and ok_paid):
        return None
    out = {
        "debt_type": src["debt_type"],
        "person": person,
        "amount": amount,
        "reason": _text(src.get("reason"), 200),
        "date": src["date"],
        "paid_amount": paid,
        "is_settled": src.get("is_settled") is True,
        "repayments": _clean_repayments(src.get("repayments")),
        "members": _clean_members(src.get("members")),
    }
    _copy_datetimes(src, out, ("created_at", "updated_at"))
    if out.get("created_at") is None:
        out["created_at"] = datetime.now()
    return out


def clean_recurring(src: Any) -> Optional[dict]:
    if not isinstance(src, dict):
        return None
    name = _text(src.get("name"), 50)
    ok_amount, amount = validate_amount(src.get("amount"))
    day = src.get("day_of_month")
    if (
        not name
        or not ok_amount
        or src.get("type") not in ("income", "expense")
        or isinstance(day, bool)
        or not isinstance(day, int)
        or not 1 <= day <= 31
    ):
        return None
    out = {
        "name": name,
        "amount": amount,
        "type": src["type"],
        "category": _text(src.get("category"), 50) or "其他",
        "day_of_month": day,
        "description": _text(src.get("description"), 200),
        "location": src.get("location") if src.get("location") in LOCATIONS else None,
    }
    _copy_refs(src, out, RECURRING_REFS)
    out.setdefault("wallet_id", None)
    last = src.get("last_applied_month")
    if isinstance(last, str) and _MONTH_RE.match(last):
        out["last_applied_month"] = last
    _copy_datetimes(src, out, ("created_at", "updated_at"))
    if out.get("created_at") is None:
        out["created_at"] = datetime.now()
    return out


def clean_budget(src: Any) -> Optional[dict]:
    if not isinstance(src, dict):
        return None
    month = src.get("month")
    budget = src.get("budget")
    if not isinstance(month, str) or not _MONTH_RE.match(month):
        return None
    if not isinstance(budget, dict):
        return None
    clean = {}
    for key, val in budget.items():
        if not isinstance(key, str) or not key or "." in key or key.startswith("$"):
            continue
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            continue
        ok, amount = validate_non_negative_amount(val)
        if ok:
            clean[key[:50]] = amount
    out: Dict[str, Any] = {"month": month, "budget": clean}
    _copy_datetimes(src, out, ("updated_at",))
    return out


CLEANERS: Dict[str, Callable[[Any], Optional[dict]]] = {
    "wallets": clean_wallet,
    "debts": clean_debt,
    "records": clean_record,
    "recurring": clean_recurring,
    "budget": clean_budget,
}
REFS = {"records": RECORD_REFS, "recurring": RECURRING_REFS}


# ── 還原 ─────────────────────────────────────────────────────


def _chunks(items: List[Any]) -> List[List[Any]]:
    return [items[i : i + BATCH] for i in range(0, len(items), BATCH)]


def _parse(data: dict, max_records: int) -> Dict[str, List[Tuple[Any, Any]]]:
    """驗證整份備份，回傳 {集合: [(原始 _id 或 None, 清理後文件或 None)]}。"""
    parsed = {}
    for name in CLEANERS:
        items = data.get(name, [])
        if items is None:
            items = []
        if not isinstance(items, list):
            raise BackupError(f"格式錯誤：{name} 必須是陣列")
        limit = max_records if name == "records" else MAX_OTHER_DOCS
        if len(items) > limit:
            raise BackupError(f"{name} 單次最多 {limit:,} 筆")
        parsed[name] = [
            (
                _oid(item.get("_id")) if isinstance(item, dict) else None,
                CLEANERS[name](item),
            )
            for item in items
        ]
    cfg = data.get("category_config")
    if cfg is not None and validate_category_config(cfg)[0] is None:
        raise BackupError("格式錯誤：分類設定不合法")
    return parsed


def _existing_owned(coll, user_oid: ObjectId, origs: List[ObjectId]) -> Dict[Any, Any]:
    """這個帳號已有的文件：原 ID（自己的 _id 或之前匯入記下的 source_id）→ 現在的 _id。"""
    found: Dict[Any, Any] = {}
    for chunk in _chunks(origs):
        query = {
            **_user_filter(user_oid),
            "$or": [{"_id": {"$in": chunk}}, {"source_id": {"$in": chunk}}],
        }
        for doc in coll.find(query, {"_id": 1, "source_id": 1}):
            found[doc["_id"]] = doc["_id"]
            if doc.get("source_id") is not None:
                found.setdefault(doc["source_id"], doc["_id"])
    return found


def _taken_ids(coll, origs: List[ObjectId]) -> set:
    taken = set()
    for chunk in _chunks(origs):
        for doc in coll.find({"_id": {"$in": chunk}}, {"_id": 1}):
            taken.add(doc["_id"])
    return taken


def _delete_all(user_oid: ObjectId, keep_photo_ids: set) -> None:
    """整批還原前清空帳號資料；照片檔只刪掉這次不會沿用原 ID 的記錄。"""
    from routes.records import _cleanup_record_photos

    records = db.accounting_records_collection
    for rec in records.find(
        {**_user_filter(user_oid), "photos.0": {"$exists": True}},
        {"_id": 1, "user_id": 1, "photos": 1},
    ):
        if rec["_id"] not in keep_photo_ids:
            _cleanup_record_photos(rec)
    for coll in _collections().values():
        coll.delete_many(_user_filter(user_oid))


# 取照片檔內容：(備份裡記錄的原始 _id, 照片標記) → bytes；沒有就回 None
PhotoSource = Callable[[ObjectId, dict], Optional[bytes]]


def _restore_photos(
    user_oid: ObjectId,
    new_id: ObjectId,
    orig: Optional[ObjectId],
    photos: List[dict],
    kept_id: bool,
    photo_source: Optional[PhotoSource],
    stat: Dict[str, int],
) -> List[dict]:
    """決定這筆記錄還原後留哪些照片標記；zip 裡有檔案的寫到新記錄的資料夾。"""
    folder = _photo_dir(user_oid, new_id)
    kept = []
    for photo in photos:
        data = photo_source(orig, photo) if photo_source and orig else None
        if data is not None:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / photo["filename"]).write_bytes(data)
            kept.append(photo)
            stat["imported"] += 1
        elif kept_id and (folder / photo["filename"]).is_file():
            kept.append(photo)
            stat["kept"] += 1
        else:
            stat["missing"] += 1
    return kept


def restore_backup(
    data: dict,
    user_oid: ObjectId,
    mode: str,
    max_records: int,
    photo_source: Optional[PhotoSource] = None,
) -> Dict[str, Dict[str, int]]:
    """還原備份，回傳各集合的 {imported, duplicates, invalid}，另加照片的
    {imported（從 zip 寫入）, kept（硬碟上原本就在）, missing（找不到檔案，標記拿掉）}。"""
    if mode not in MODES:
        raise BackupError("匯入模式必須是 merge 或 replace")
    if mode == "replace" and data.get("range") is not None:
        raise BackupError(
            "這份是只含部分日期的備份，整批還原會清掉範圍外的資料；請改用「合併」"
        )
    parsed = _parse(data, max_records)
    colls = _collections()
    same_account = data.get("account_id") == str(user_oid)

    if mode == "replace":
        keep = (
            {orig for orig, doc in parsed["records"] if orig and doc}
            if same_account
            else set()
        )
        _delete_all(user_oid, keep)

    # 第一輪：決定每份文件的新 _id（或認出是重複）
    id_map: Dict[ObjectId, ObjectId] = {}
    plans: Dict[str, List[Tuple[ObjectId, dict, Optional[ObjectId]]]] = {}
    stats: Dict[str, Dict[str, int]] = {}
    for name, items in parsed.items():
        coll = colls[name]
        stat = {"imported": 0, "duplicates": 0, "invalid": 0}
        origs = [orig for orig, doc in items if orig is not None and doc is not None]
        owned = _existing_owned(coll, user_oid, origs) if origs else {}
        taken = _taken_ids(coll, origs) if origs else set()
        existing_months = set()
        if name == "budget":
            existing_months = {
                d["month"] for d in coll.find(_user_filter(user_oid), {"month": 1})
            }
        plan = []
        for orig, doc in items:
            if doc is None:
                stat["invalid"] += 1
                continue
            if orig is not None and orig in owned:
                id_map[orig] = owned[orig]
                stat["duplicates"] += 1
                continue
            if name == "budget":
                if doc["month"] in existing_months:
                    stat["duplicates"] += 1
                    continue
                existing_months.add(doc["month"])
            new_id = orig if orig is not None and orig not in taken else ObjectId()
            taken.add(new_id)
            if orig is not None:
                id_map[orig] = new_id
            plan.append((new_id, doc, orig))
        plans[name] = plan
        stats[name] = stat

    # 第二輪：改寫關聯、寫入
    known_refs: Dict[ObjectId, bool] = {}

    def resolve(ref: ObjectId) -> Optional[ObjectId]:
        if ref in id_map:
            return id_map[ref]
        if ref not in known_refs:
            # 備份沒有、但這個帳號本來就有的文件（例如部分備份合併回原帳號）
            known_refs[ref] = any(
                c.find_one({"_id": ref, **_user_filter(user_oid)}, {"_id": 1})
                for c in colls.values()
            )
        return ref if known_refs[ref] else None

    photo_stat = {"imported": 0, "kept": 0, "missing": 0}
    stats["photos"] = photo_stat
    has_default = bool(
        db.wallets_collection.find_one(
            {**_user_filter(user_oid), "is_default": True}, {"_id": 1}
        )
    )
    for name, plan in plans.items():
        docs = []
        for new_id, doc, orig in plan:
            out = dict(doc)
            out["_id"] = new_id
            out["user_id"] = user_oid
            if orig is not None and orig != new_id:
                out["source_id"] = orig
            for key in REFS.get(name, ()):
                if out.get(key) is not None:
                    out[key] = resolve(out[key])
            if name == "debts":
                out["repayments"] = [
                    (
                        {**r, "record_id": resolve(r["record_id"])}
                        if r.get("record_id") is not None
                        else r
                    )
                    for r in out["repayments"]
                ]
            if name == "wallets" and out["is_default"]:
                out["is_default"] = not has_default
                has_default = True
            if name == "records" and "photos" in out:
                out["photos"] = _restore_photos(
                    user_oid,
                    new_id,
                    orig,
                    out["photos"],
                    same_account and orig == new_id,
                    photo_source,
                    photo_stat,
                )
            docs.append(out)
        for chunk in _chunks(docs):
            colls[name].insert_many(chunk)
        stats[name]["imported"] = len(docs)

    cfg = data.get("category_config")
    if cfg is not None:
        clean_cfg, _ = validate_category_config(cfg)
        user = db.users_collection.find_one({"_id": user_oid}, {"category_config": 1})
        if mode == "replace" or not (user or {}).get("category_config"):
            db.users_collection.update_one(
                {"_id": user_oid}, {"$set": {"category_config": clean_cfg}}
            )
    elif mode == "replace":
        db.users_collection.update_one(
            {"_id": user_oid}, {"$unset": {"category_config": ""}}
        )
    return stats
