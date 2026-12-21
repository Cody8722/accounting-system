"""
migration.py — 遷移代碼：把垃圾桶帳號的資料搬到另一個帳號（docs/ROADMAP_v2.md 階段 2.5b）。

- 代碼在刪除帳號（進垃圾桶）時產生，只顯示一次；之後原主人用 Email＋密碼可重新產生，
  舊的立即失效。users 文件只存 SHA-256 雜湊（代碼本身是高熵隨機值，不需要慢速雜湊）。
- 兌換：另一個已登入的帳號輸入代碼，伺服器端用備份還原邏輯（backup.py）把來源資料
  「合併」進目標帳號，照片直接從硬碟複製。代碼單次有效；來源帳號標 migrated_to／
  migrated_at，資料不動、保留期照舊，原主人仍可還原。
- 只有垃圾桶中、保留期未滿的帳號代碼有效；還原帳號會清掉代碼。
"""

import hashlib
import logging
import secrets
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

import backup
import db
from bson import ObjectId
from routes.photos import MAX_PHOTO_SIZE, _photo_dir

logger = logging.getLogger(__name__)

# 去掉容易看錯的 0/O、1/I/L；20 碼約 98 bits
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 20
GROUP = 4
# 伺服器端遷移不經過上傳，不受匯入檔案的筆數上限限制，但仍設個保護上限
MAX_MIGRATION_RECORDS = 500_000


class MigrationError(ValueError):
    """代碼無效、已用過或已過期；訊息可直接給使用者看。"""


def normalize(code: str) -> str:
    """忽略大小寫、空白與連字號。"""
    return "".join(ch for ch in code.upper() if ch.isalnum())


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize(code).encode("utf-8")).hexdigest()


def generate_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[i : i + GROUP] for i in range(0, CODE_LENGTH, GROUP))


def issue_code(uid: ObjectId) -> str:
    """為垃圾桶帳號產生新代碼（取代舊的），回傳明文；明文不落地。"""
    code = generate_code()
    db.users_collection.update_one(
        {"_id": uid},
        {
            "$set": {
                "migration_code_hash": hash_code(code),
                "migration_code_created_at": datetime.now(),
            }
        },
    )
    return code


def clear_code(uid: ObjectId) -> None:
    db.users_collection.update_one(
        {"_id": uid},
        {"$unset": {"migration_code_hash": "", "migration_code_created_at": ""}},
    )


def _photo_source(source_uid: ObjectId):
    """從來源帳號的照片資料夾讀檔；檔名不乾淨或檔案太大的當作沒有。"""

    def read(orig_record_id: ObjectId, photo: dict) -> Optional[bytes]:
        name = photo.get("filename", "")
        if not name or Path(name).name != name:
            return None
        path = _photo_dir(source_uid, orig_record_id) / name
        try:
            if not path.is_file() or path.stat().st_size > MAX_PHOTO_SIZE:
                return None
            return path.read_bytes()
        except OSError:
            return None

    return read


def redeem(code: str, target_uid: ObjectId) -> Dict[str, Dict[str, int]]:
    """兌換代碼，把來源資料合併進 target_uid；回傳 backup.restore_backup 的統計。"""
    if not isinstance(code, str) or not normalize(code):
        raise MigrationError("請輸入遷移代碼")
    now = datetime.now()
    # 先原子地把代碼消耗掉，同一組代碼並發兌換只有一個會成功
    source = db.users_collection.find_one_and_update(
        {
            "migration_code_hash": hash_code(code),
            "deleted_at": {"$exists": True},
            "purge_at": {"$gt": now},
            "_id": {"$ne": target_uid},
        },
        {"$unset": {"migration_code_hash": "", "migration_code_created_at": ""}},
    )
    if source is None:
        raise MigrationError("遷移代碼無效、已使用或已過期")
    source_uid = source["_id"]
    try:
        data = backup.build_backup(source_uid)
        stats = backup.restore_backup(
            data,
            target_uid,
            "merge",
            MAX_MIGRATION_RECORDS,
            photo_source=_photo_source(source_uid),
        )
    except Exception:
        # 合併可重複執行（已搬過的會被認成重複），把代碼還回去讓使用者重試
        db.users_collection.update_one(
            {"_id": source_uid, "migration_code_hash": {"$exists": False}},
            {
                "$set": {
                    "migration_code_hash": source["migration_code_hash"],
                    "migration_code_created_at": source.get(
                        "migration_code_created_at"
                    ),
                }
            },
        )
        raise
    db.users_collection.update_one(
        {"_id": source_uid},
        {"$set": {"migrated_to": target_uid, "migrated_at": datetime.now()}},
    )
    logger.info(f"遷移帳號資料：{source_uid} → {target_uid}")
    return stats
