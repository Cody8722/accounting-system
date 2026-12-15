"""
backup_zip.py — 含照片的完整備份（zip）。

zip 內容：
- `backup.json`：與 JSON 備份相同的格式 2.0
- `photos/<record_id>/<photo_id>.<ext>`：照片檔，`record_id` 是備份裡記錄的原始 `_id`

匯出用串流：邊讀照片邊把 zip 的 bytes 送出去，記憶體用量只跟單張照片大小有關，
不隨照片數增加。照片本身已壓縮過，用 ZIP_STORED 不再壓縮；JSON 用 deflate。

匯入：上傳的檔案由 werkzeug 存在暫存檔（不放記憶體），這裡用 zipfile 隨機讀取。
zip 內的檔名不拿來組路徑——只認符合格式的條目，實際寫入路徑由還原端用新的
record_id 與驗證過的檔名組出來，所以 `../` 之類的條目沒有作用。
"""

import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from bson import ObjectId, json_util

from backup import BackupError, is_v2
from routes.photos import _ALLOWED_TYPES, MAX_PHOTO_SIZE, _photo_dir

JSON_NAME = "backup.json"
# 上傳上限（nginx 的 client_max_body_size 要一起調）
MAX_ZIP_BYTES = 512 * 1024 * 1024
MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_ZIP_ENTRIES = 100000
# 一次從照片檔讀多少 bytes（只影響記憶體用量）
_CHUNK = 1024 * 1024

_PHOTO_ENTRY_RE = re.compile(
    r"^photos/([0-9a-f]{24})/([0-9a-f]{24}\.(?:jpg|png|webp))$"
)
_EXT_CHECK = {ext: check for ext, check in _ALLOWED_TYPES.values()}


class _Sink:
    """不能 seek 的寫入目標：zipfile 寫進來的 bytes 先暫存，由產生器取走送出。"""

    def __init__(self):
        self._buf = bytearray()

    def write(self, data) -> int:
        self._buf += data
        return len(data)

    def flush(self) -> None:
        pass

    def pending(self) -> int:
        return len(self._buf)

    def take(self) -> bytes:
        out = bytes(self._buf)
        self._buf.clear()
        return out


def photo_entries(user_oid: ObjectId, records: List[dict]) -> List[Tuple[str, Path]]:
    """備份裡每張照片在 zip 的名稱與硬碟上的路徑；硬碟上找不到的略過。"""
    entries = []
    for rec in records:
        folder = _photo_dir(user_oid, rec["_id"])
        for p in rec.get("photos") or []:
            filename = p.get("filename") if isinstance(p, dict) else None
            if not isinstance(filename, str) or not _PHOTO_ENTRY_RE.match(
                f"photos/{rec['_id']}/{filename}"
            ):
                continue
            path = folder / filename
            if path.is_file():
                entries.append((f"photos/{rec['_id']}/{filename}", path))
    return entries


def _zip_info(name: str, compress_type: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=datetime.now().timetuple()[:6])
    info.compress_type = compress_type
    return info


def stream_zip(
    json_bytes: bytes, entries: Iterable[Tuple[str, Path]]
) -> Iterator[bytes]:
    """依序產出 zip 的 bytes；讀不到的照片（例如匯出途中被刪）略過。"""
    sink = _Sink()
    with zipfile.ZipFile(sink, "w") as zf:
        zf.writestr(_zip_info(JSON_NAME, zipfile.ZIP_DEFLATED), json_bytes)
        yield sink.take()
        for name, path in entries:
            try:
                src = open(path, "rb")
            except OSError:
                continue
            with src, zf.open(_zip_info(name, zipfile.ZIP_STORED), "w") as dst:
                while True:
                    chunk = src.read(_CHUNK)
                    if not chunk:
                        break
                    dst.write(chunk)
                    if sink.pending() >= _CHUNK:
                        yield sink.take()
            yield sink.take()
    yield sink.take()


class ZipPhotos:
    """從上傳的 zip 取照片；格式、大小、檔案簽章不對的一律當作沒有。"""

    def __init__(self, zf: zipfile.ZipFile, index: Dict[Tuple[str, str], Any]):
        self._zf = zf
        self._index = index

    def __call__(self, orig_record_id: ObjectId, photo: dict) -> Optional[bytes]:
        filename = photo.get("filename", "")
        info = self._index.get((str(orig_record_id), filename))
        if info is None:
            return None
        try:
            with self._zf.open(info) as f:
                data = f.read(MAX_PHOTO_SIZE + 1)
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError):
            return None
        ext = "." + filename.rsplit(".", 1)[-1]
        if len(data) > MAX_PHOTO_SIZE or not _EXT_CHECK[ext](data):
            return None
        return data


def open_backup_zip(fileobj, json_options) -> Tuple[dict, zipfile.ZipFile, ZipPhotos]:
    """打開上傳的 zip，回傳 (備份資料, ZipFile, 取照片的函式)；呼叫端負責關閉 ZipFile。"""
    try:
        zf = zipfile.ZipFile(fileobj)
    except (zipfile.BadZipFile, OSError, EOFError):
        raise BackupError("不是有效的 zip 備份檔")
    try:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise BackupError("zip 裡的檔案太多")
        json_info = next((i for i in infos if i.filename == JSON_NAME), None)
        if json_info is None:
            raise BackupError(f"zip 裡沒有 {JSON_NAME}")
        if json_info.file_size > MAX_JSON_BYTES:
            raise BackupError(f"{JSON_NAME} 太大")
        try:
            with zf.open(json_info) as f:
                raw = f.read(MAX_JSON_BYTES + 1)
            data = json_util.loads(raw.decode("utf-8"), json_options=json_options)
        except Exception:
            raise BackupError(f"{JSON_NAME} 格式錯誤")
        if not is_v2(data):
            raise BackupError(f"{JSON_NAME} 不是 2.0 格式的完整備份")
        index = {}
        for info in infos:
            m = _PHOTO_ENTRY_RE.match(info.filename)
            if m and 0 < info.file_size <= MAX_PHOTO_SIZE:
                index[(m.group(1), m.group(2))] = info
        return data, zf, ZipPhotos(zf, index)
    except BaseException:
        zf.close()
        raise
