"""
含照片的完整備份 zip（docs/ROADMAP_v2.md 的 2b 第三部分）。

- 匯出：zip 內有 backup.json 與每張照片（photos/<record_id>/<檔名>），串流分段送出
- 還原到另一個帳號：照片寫到新記錄的資料夾，內容與原檔相同，照片標記沿用
- 同一份 zip 合併兩次不會多出照片；同帳號整批還原照片仍在
- 壞檔：不是 zip、少 backup.json、舊格式、照片簽章不對、路徑穿越、超過上限
"""

import zipfile
from io import BytesIO

import pytest
from bson import ObjectId

import backup_zip
import db
from tests.test_backup import _load, _new_headers, _uid
from tests.test_balance_invariants import ACCOUNTING, _income

EXPORT_ZIP_URL = f"{ACCOUNTING}/export?format=zip"
IMPORT_URL = f"{ACCOUNTING}/import"
JPEG = b"\xff\xd8\xff\xe0" + b"photo-bytes" * 20


@pytest.fixture
def photo_root(tmp_path, monkeypatch):
    import routes.photos as photos

    monkeypatch.setattr(photos, "PHOTO_STORAGE_PATH", tmp_path)
    return tmp_path


def _upload_photo(client, headers, rid, data=JPEG):
    res = client.post(
        f"{ACCOUNTING}/records/{rid}/photos",
        data={"photos": (BytesIO(data), "a.jpg", "image/jpeg")},
        headers=headers,
        content_type="multipart/form-data",
    )
    assert res.status_code == 201, res.get_json()
    return res.get_json()


def _export_zip(client, headers):
    res = client.get(EXPORT_ZIP_URL, headers=headers)
    assert res.status_code == 200
    assert res.mimetype == "application/zip"
    return res.get_data()


def _import_zip(client, headers, blob, mode=None, expected=200):
    url = IMPORT_URL + (f"?mode={mode}" if mode else "")
    res = client.post(
        url,
        data={"file": (BytesIO(blob), "backup.zip")},
        headers=headers,
        content_type="multipart/form-data",
    )
    assert res.status_code == expected, res.get_json()
    return res.get_json()


def _make_zip(entries):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _account_with_photo(client, headers):
    rid = _income(client, headers, 10, "cash")["id"]
    _upload_photo(client, headers, rid)
    doc = db.accounting_records_collection.find_one({"_id": ObjectId(rid)})
    return ObjectId(rid), doc["photos"][0]


class TestExportZip:
    def test_zip_has_backup_json_and_photos(self, client, auth_headers, photo_root):
        rid, photo = _account_with_photo(client, auth_headers)
        blob = _export_zip(client, auth_headers)
        with zipfile.ZipFile(BytesIO(blob)) as zf:
            assert zf.testzip() is None
            data = _load(zf.read("backup.json").decode("utf-8"))
            assert data["version"] == "2.0"
            assert zf.read(f"photos/{rid}/{photo['filename']}") == JPEG

    def test_photo_missing_on_disk_is_skipped(self, client, auth_headers, photo_root):
        rid, photo = _account_with_photo(client, auth_headers)
        folder = photo_root / str(_uid(auth_headers)) / str(rid)
        (folder / photo["filename"]).unlink()
        with zipfile.ZipFile(BytesIO(_export_zip(client, auth_headers))) as zf:
            assert zf.namelist() == ["backup.json"]

    def test_stream_is_sent_in_chunks(self, tmp_path):
        paths = []
        for i in range(3):
            p = tmp_path / f"{i}.jpg"
            p.write_bytes(b"\xff\xd8\xff" + bytes(2 * 1024 * 1024))
            paths.append((f"photos/{'a' * 24}/{str(ObjectId())}.jpg", p))
        chunks = list(backup_zip.stream_zip(b'{"version": "2.0"}', paths))
        assert len([c for c in chunks if c]) > 3
        assert max(len(c) for c in chunks) < 3 * 1024 * 1024
        with zipfile.ZipFile(BytesIO(b"".join(chunks))) as zf:
            assert zf.testzip() is None
            assert len(zf.namelist()) == 4


class TestRestoreZip:
    def test_restore_to_another_account_copies_photos(
        self, client, auth_headers, photo_root
    ):
        rid, photo = _account_with_photo(client, auth_headers)
        blob = _export_zip(client, auth_headers)
        other = _new_headers(client)
        body = _import_zip(client, other, blob)
        assert body["details"]["photos"] == {"imported": 1, "kept": 0, "missing": 0}

        restored = db.accounting_records_collection.find_one({"source_id": rid})
        assert restored["photos"][0]["id"] == photo["id"]
        path = photo_root / str(_uid(other)) / str(restored["_id"]) / photo["filename"]
        assert path.read_bytes() == JPEG
        res = client.get(
            f"{ACCOUNTING}/records/{restored['_id']}/photos/{photo['id']}",
            headers=other,
        )
        assert res.status_code == 200
        assert res.get_data() == JPEG

    def test_merge_same_zip_twice_adds_nothing(self, client, auth_headers, photo_root):
        _account_with_photo(client, auth_headers)
        blob = _export_zip(client, auth_headers)
        other = _new_headers(client)
        _import_zip(client, other, blob)
        again = _import_zip(client, other, blob)
        assert again["imported"] == 0
        assert again["details"]["photos"]["imported"] == 0
        files = list((photo_root / str(_uid(other))).rglob("*.jpg"))
        assert len(files) == 1

    def test_replace_same_account_keeps_photos(self, client, auth_headers, photo_root):
        rid, photo = _account_with_photo(client, auth_headers)
        blob = _export_zip(client, auth_headers)
        _income(client, auth_headers, 99, "cash")
        _import_zip(client, auth_headers, blob, mode="replace")
        doc = db.accounting_records_collection.find_one({"_id": rid})
        assert [p["id"] for p in doc["photos"]] == [photo["id"]]
        folder = photo_root / str(_uid(auth_headers)) / str(rid)
        assert (folder / photo["filename"]).read_bytes() == JPEG
        amounts = [
            r["amount"]
            for r in db.accounting_records_collection.find(
                {"user_id": _uid(auth_headers)}
            )
        ]
        assert amounts == [10]

    def test_photo_with_wrong_signature_is_dropped(
        self, client, auth_headers, photo_root
    ):
        rid, photo = _account_with_photo(client, auth_headers)
        with zipfile.ZipFile(BytesIO(_export_zip(client, auth_headers))) as zf:
            json_text = zf.read("backup.json")
        blob = _make_zip(
            {
                "backup.json": json_text,
                f"photos/{rid}/{photo['filename']}": b"<script>not an image",
            }
        )
        other = _new_headers(client)
        body = _import_zip(client, other, blob)
        assert body["details"]["photos"] == {"imported": 0, "kept": 0, "missing": 1}
        restored = db.accounting_records_collection.find_one({"source_id": rid})
        assert restored["photos"] == []

    def test_path_traversal_entries_are_ignored(self, client, auth_headers, photo_root):
        rid, photo = _account_with_photo(client, auth_headers)
        with zipfile.ZipFile(BytesIO(_export_zip(client, auth_headers))) as zf:
            json_text = zf.read("backup.json")
        blob = _make_zip(
            {
                "backup.json": json_text,
                "../evil.jpg": JPEG,
                f"photos/{rid}/../../evil.jpg": JPEG,
            }
        )
        other = _new_headers(client)
        body = _import_zip(client, other, blob)
        assert body["details"]["photos"]["missing"] == 1
        assert not list(photo_root.parent.glob("evil.jpg"))
        assert not list(photo_root.rglob("evil.jpg"))


class TestBadZip:
    @pytest.mark.parametrize(
        "blob, message",
        [
            (b"not a zip at all", "不是有效的 zip"),
            (_make_zip({"other.txt": b"x"}), "沒有 backup.json"),
            (_make_zip({"backup.json": b"{broken"}), "格式錯誤"),
            (
                _make_zip({"backup.json": b'{"version": "1.0", "records": []}'}),
                "不是 2.0",
            ),
        ],
    )
    def test_rejected_without_touching_data(self, client, auth_headers, blob, message):
        _income(client, auth_headers, 10, "cash")
        body = _import_zip(client, auth_headers, blob, mode="replace", expected=400)
        assert message in body["error"]
        assert db.accounting_records_collection.count_documents(
            {"user_id": _uid(auth_headers)}
        )

    def test_missing_file_field(self, client, auth_headers):
        res = client.post(
            IMPORT_URL,
            data={"other": (BytesIO(b"x"), "a.zip")},
            headers=auth_headers,
            content_type="multipart/form-data",
        )
        assert res.status_code == 400

    def test_too_large_returns_413(self, client, auth_headers, monkeypatch):
        monkeypatch.setattr(backup_zip, "MAX_ZIP_BYTES", 1024)
        blob = _make_zip({"backup.json": b"x" * 4096})
        body = _import_zip(client, auth_headers, blob, expected=413)
        assert "超過" in body["error"]
