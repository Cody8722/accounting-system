"""
完整備份（格式 2.0）匯出與還原（docs/ROADMAP_v2.md 的 2b）。

- 匯出帶錢包、所有記錄欄位、預算、定期、欠款、自訂分類
- 還原到另一個帳號後，三種餘額一致且等於原帳號；關聯（轉帳配對、受限資金、
  自動提領、欠款）都改指新 ID
- 時間欄位原樣保留（逐欄位比對）
- 合併：同一份備份再匯入不會重複；舊判重會誤丟的「同天同價同備註」不會被丟
- 整批還原：清掉現有資料；同帳號還原沿用原 ID，照片照樣掛回
- 壞資料：整份結構錯回 400 且不刪資料；個別文件不合法只略過
"""

import json
from datetime import datetime

import pytest
from bson import ObjectId, json_util

import backup
import db
from routes.io import BACKUP_JSON_OPTIONS
from tests.test_balance_invariants import (
    ACCOUNTING,
    _expense,
    _income,
    _post,
    _today,
    _wallet,
    assert_balances_consistent,
)

EXPORT_URL = f"{ACCOUNTING}/export?format=json"
IMPORT_URL = f"{ACCOUNTING}/import"


def _new_headers(client):
    user = {
        "email": f"backup{datetime.now().timestamp()}@example.com",
        "password": "MyS3cur3P@ssw0rd!XyZ",
        "name": "Backup",
    }
    assert client.post("/api/auth/register", json=user).status_code in (200, 201)
    res = client.post(
        "/api/auth/login", json={"email": user["email"], "password": user["password"]}
    )
    return {"Authorization": f"Bearer {res.get_json()['token']}"}


def _uid(headers):
    """從 Bearer token 解出 user_id（測試用，不驗簽）。"""
    import jwt

    token = headers["Authorization"].split(" ", 1)[1]
    payload = jwt.decode(token, options={"verify_signature": False})
    return ObjectId(payload["user_id"])


def _export(client, headers):
    res = client.get(EXPORT_URL, headers=headers)
    assert res.status_code == 200
    return res.get_data(as_text=True)


def _import(client, headers, text, mode=None, expected=200):
    url = IMPORT_URL + (f"?mode={mode}" if mode else "")
    res = client.post(
        url, data=text, headers={**headers, "Content-Type": "application/json"}
    )
    assert res.status_code == expected, res.get_json()
    return res.get_json()


def _load(text):
    return json_util.loads(text, json_options=BACKUP_JSON_OPTIONS)


def _dump(data):
    return json_util.dumps(data, json_options=BACKUP_JSON_OPTIONS)


def _build_account(client, headers):
    """建一個涵蓋各種關聯的帳號；回傳預期總額。"""
    a = _wallet(client, headers, "甲")
    b = _wallet(client, headers, "乙")
    _income(client, headers, 5000, "bank", a)
    _income(client, headers, 300, "cash", b)
    # 同一天同價同備註兩筆：舊判重會把第二筆當重複丟掉
    _expense(client, headers, 50, b, description="咖啡")
    _expense(client, headers, 50, b, description="咖啡")
    # 現金不足自動提領（多一筆 transfer，支出帶 source_transfer_id）
    _expense(client, headers, 320, a, confirm_withdrawal=True)
    _post(
        client,
        headers,
        f"{ACCOUNTING}/records/transfer",
        {
            "wallet_id": a,
            "from_location": "bank",
            "to_location": "cash",
            "amount": 200,
            "date": _today(),
        },
    )
    # 收入拆受限資金：一筆維持鎖定，一筆解鎖（linked_income_id、source_restricted_id）
    _income(client, headers, 100, "bank", a, restricted_amount=500)
    created = _income(client, headers, 800, "bank", a, restricted_amount=1000)
    _post(
        client,
        headers,
        f"{ACCOUNTING}/records/{created['restricted_id']}/unlock",
        {"date": _today()},
    )
    # 帶時間戳與座標
    _income(
        client,
        headers,
        10,
        "cash",
        a,
        occurred_at="2026-03-01T01:02:03Z",
        tz_offset_min=480,
        date="2026-03-01",
        geo={"lat": 25.0337, "lon": 121.5645, "accuracy": 12, "source": "gps"},
    )
    # 欠款：借出並記一筆、還一部分
    debt = _post(
        client,
        headers,
        "/admin/api/debts",
        {
            "debt_type": "lent",
            "person": "小明",
            "amount": 400,
            "date": _today(),
            "record_flow": True,
            "wallet_id": a,
            "location": "bank",
        },
    )
    _post(
        client,
        headers,
        f"/admin/api/debts/{debt['id']}/repay",
        {"amount": 150, "date": _today(), "wallet_id": a, "location": "bank"},
        expected=200,
    )
    _post(
        client,
        headers,
        "/admin/api/recurring",
        {
            "name": "房租",
            "amount": 9000,
            "type": "expense",
            "category": "居住",
            "day_of_month": 5,
            "wallet_id": b,
            "location": "bank",
        },
    )
    res = client.post(
        f"{ACCOUNTING}/budget",
        json={"budget": {"午餐": 3000}, "month": "2026-03"},
        headers=headers,
    )
    assert res.status_code == 200, res.get_json()
    # 5000 + 300 − 100 − 320 + 100（鎖定的 500 不算）+ 800 + 1000（解鎖收入）− 1000（解鎖支出）+ 10 − 400 + 150
    return 5540


def _comparable(doc, id_of):
    """去掉 _id／user_id／source_id，關聯改成對方的「原 ID」以便兩個帳號比對。
    巢狀的關聯（例如欠款還款紀錄的 record_id）也一併換。"""

    def conv(value):
        if isinstance(value, ObjectId):
            return id_of(value)
        if isinstance(value, list):
            return [conv(v) for v in value]
        if isinstance(value, dict):
            return {k: conv(v) for k, v in value.items()}
        return value

    out = {}
    for key, value in doc.items():
        if key in ("_id", "user_id", "source_id"):
            continue
        out[key] = conv(value)
    return out


class TestExportFormat:
    def test_export_contains_every_collection(self, client, auth_headers):
        _build_account(client, auth_headers)
        data = _load(_export(client, auth_headers))
        assert data["version"] == backup.BACKUP_VERSION
        assert data["count"] == len(data["records"])
        for key in ("wallets", "records", "budget", "recurring", "debts"):
            assert data[key], key
        assert all("user_id" not in d for d in data["records"])
        types = {r["type"] for r in data["records"]}
        assert types == {"income", "expense", "transfer", "restricted"}
        assert any(isinstance(r.get("occurred_at"), datetime) for r in data["records"])
        assert any(r.get("geo") for r in data["records"])

    def test_export_text_uses_extended_json(self, client, auth_headers):
        _income(client, auth_headers, 10, "cash")
        raw = json.loads(_export(client, auth_headers))
        assert "$oid" in raw["records"][0]["_id"]
        assert "$date" in raw["records"][0]["created_at"]


class TestRestoreToAnotherAccount:
    def test_round_trip_keeps_balances_links_and_times(self, client, auth_headers):
        total = _build_account(client, auth_headers)
        assert_balances_consistent(client, auth_headers, total)
        text = _export(client, auth_headers)
        src = _load(text)

        other = _new_headers(client)
        body = _import(client, other, text)
        assert body["details"]["records"]["imported"] == len(src["records"])
        assert body["details"]["records"]["invalid"] == 0
        assert_balances_consistent(client, other, total)

        restored = _load(_export(client, other))
        # 同一份 ObjectId 不能被兩個帳號共用：全部換新，原 ID 記在 source_id
        new_to_orig = {}
        colls = backup._collections()
        for name in ("wallets", "records", "debts", "recurring", "budget"):
            for doc in colls[name].find(
                {"_id": {"$in": [d["_id"] for d in restored[name]]}}
            ):
                assert doc.get("source_id") is not None, name
                new_to_orig[doc["_id"]] = doc["source_id"]

        def orig(v):
            return new_to_orig.get(v, ("missing", v))

        for name in ("wallets", "records", "debts", "recurring", "budget"):
            got = sorted((_comparable(d, orig) for d in restored[name]), key=repr)
            want = sorted((_comparable(d, lambda v: v) for d in src[name]), key=repr)
            assert (
                got == want
            ), name  # 逐欄位比對，含 created_at／updated_at／occurred_at

    def test_merge_same_backup_twice_adds_nothing(self, client, auth_headers):
        total = _build_account(client, auth_headers)
        text = _export(client, auth_headers)
        other = _new_headers(client)
        _import(client, other, text)
        again = _import(client, other, text)
        assert again["imported"] == 0
        for name, stat in again["details"].items():
            assert stat["imported"] == 0, name
        assert_balances_consistent(client, other, total)

    def test_category_config_copied_when_target_has_none(self, client, auth_headers):
        db.users_collection.update_one(
            {"_id": _uid(auth_headers)},
            {
                "$set": {
                    "category_config": {
                        "expense": [
                            {
                                "group": "吃",
                                "icon": "ti-tools-kitchen-2",
                                "color": "#ff0000",
                                "items": ["拉麵"],
                            }
                        ],
                        "income": [
                            {
                                "group": "收",
                                "icon": "ti-coin",
                                "color": "#00ff00",
                                "items": ["薪水"],
                            }
                        ],
                        "leaf_colors": {},
                        "quick": {"expense": ["拉麵"], "income": []},
                    }
                }
            },
        )
        text = _export(client, auth_headers)
        other = _new_headers(client)
        _import(client, other, text)
        stored = db.users_collection.find_one({"_id": _uid(other)})["category_config"]
        assert stored["expense"][0]["items"] == ["拉麵"]


class TestMergeIntoSameAccount:
    def test_reimport_own_backup_is_all_duplicates(self, client, auth_headers):
        total = _build_account(client, auth_headers)
        text = _export(client, auth_headers)
        body = _import(client, auth_headers, text)
        assert body["imported"] == 0
        assert body["duplicates"] == body["total"]
        assert_balances_consistent(client, auth_headers, total)

    def test_deleted_record_comes_back_with_same_id(self, client, auth_headers):
        rid = _income(client, auth_headers, 70, "cash")["id"]
        text = _export(client, auth_headers)
        assert (
            client.delete(
                f"{ACCOUNTING}/records/{rid}", headers=auth_headers
            ).status_code
            == 200
        )
        body = _import(client, auth_headers, text)
        assert body["imported"] == 1
        doc = db.accounting_records_collection.find_one({"_id": ObjectId(rid)})
        assert doc is not None and "source_id" not in doc


class TestReplace:
    def test_replace_wipes_current_data(self, client, auth_headers):
        a = _wallet(client, auth_headers, "甲")
        _income(client, auth_headers, 1000, "bank", a)
        text = _export(client, auth_headers)
        _income(client, auth_headers, 999, "cash", a)
        _wallet(client, auth_headers, "之後才建")

        body = _import(client, auth_headers, text, mode="replace")
        assert body["mode"] == "replace"
        assert_balances_consistent(client, auth_headers, 1000)
        names = [
            w["name"]
            for w in client.get("/admin/api/wallets", headers=auth_headers).get_json()
        ]
        assert "之後才建" not in names

    def test_replace_same_account_keeps_photos(
        self, client, auth_headers, tmp_path, monkeypatch
    ):
        import routes.photos as photos

        monkeypatch.setattr(photos, "PHOTO_STORAGE_PATH", tmp_path)
        rid = _income(client, auth_headers, 10, "cash")["id"]
        jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64
        from io import BytesIO

        up = client.post(
            f"{ACCOUNTING}/records/{rid}/photos",
            data={"photos": (BytesIO(jpeg), "a.jpg", "image/jpeg")},
            headers=auth_headers,
            content_type="multipart/form-data",
        )
        assert up.status_code == 201, up.get_json()
        text = _export(client, auth_headers)

        _import(client, auth_headers, text, mode="replace")
        doc = db.accounting_records_collection.find_one({"_id": ObjectId(rid)})
        assert len(doc["photos"]) == 1
        folder = photos._photo_dir(doc["user_id"], doc["_id"])
        assert (folder / doc["photos"][0]["filename"]).is_file()

    def test_photos_dropped_when_restored_elsewhere(self, client, auth_headers):
        rid = ObjectId(_income(client, auth_headers, 10, "cash")["id"])
        pid = str(ObjectId())
        db.accounting_records_collection.update_one(
            {"_id": rid},
            {
                "$set": {
                    "photos": [
                        {
                            "id": pid,
                            "filename": pid + ".jpg",
                            "content_type": "image/jpeg",
                        }
                    ]
                }
            },
        )
        text = _export(client, auth_headers)
        other = _new_headers(client)
        _import(client, other, text)
        restored = db.accounting_records_collection.find_one({"source_id": rid})
        assert restored["photos"] == []

    def test_old_format_cannot_replace(self, client, auth_headers):
        text = json.dumps({"version": "1.0", "records": []})
        _import(client, auth_headers, text, mode="replace", expected=400)

    def test_bad_mode_rejected(self, client, auth_headers):
        _import(client, auth_headers, "{}", mode="wipe", expected=400)


class TestBadInput:
    def test_structural_error_does_not_delete_anything(self, client, auth_headers):
        _income(client, auth_headers, 123, "cash")
        bad = _dump({"version": "2.0", "records": [], "wallets": "oops"})
        _import(client, auth_headers, bad, mode="replace", expected=400)
        assert_balances_consistent(client, auth_headers, 123)

    def test_invalid_documents_are_skipped(self, client, auth_headers):
        data = {
            "version": "2.0",
            "records": [
                {"type": "transfer", "amount": 10, "date": "2026-01-01"},  # 缺位置
                {"type": "income", "amount": -1, "date": "2026-01-01", "category": "x"},
                {
                    "type": "income",
                    "amount": 5,
                    "date": "2026-01-01",
                    "category": "薪水",
                    "location": "cash",
                },
                "garbage",
            ],
            "wallets": [{"name": ""}],
        }
        body = _import(client, auth_headers, _dump(data))
        assert body["details"]["records"] == {
            "imported": 1,
            "duplicates": 0,
            "invalid": 3,
        }
        assert body["details"]["wallets"]["invalid"] == 1

    def test_unknown_fields_and_foreign_user_id_are_dropped(self, client, auth_headers):
        stranger = ObjectId()
        data = {
            "version": "2.0",
            "records": [
                {
                    "_id": ObjectId(),
                    "user_id": stranger,
                    "type": "expense",
                    "amount": 5,
                    "date": "2026-01-01",
                    "category": "午餐",
                    "evil": {"$where": "1"},
                    "wallet_id": ObjectId(),  # 對不到任何錢包
                }
            ],
        }
        _import(client, auth_headers, _dump(data))
        doc = db.accounting_records_collection.find_one(
            {"_id": data["records"][0]["_id"]}
        )
        assert doc["user_id"] != stranger
        assert "evil" not in doc
        assert doc["wallet_id"] is None

    def test_old_format_rejects_transfer_and_restricted(self, client, auth_headers):
        text = json.dumps(
            {
                "version": "1.0",
                "records": [
                    {
                        "type": "transfer",
                        "amount": 1,
                        "date": "2026-01-01",
                        "category": "x",
                    },
                    {
                        "type": "restricted",
                        "amount": 1,
                        "date": "2026-01-01",
                        "category": "x",
                    },
                ],
            }
        )
        body = _import(client, auth_headers, text)
        assert body["invalid"] == 2

    def test_broken_json_is_400(self, client, auth_headers):
        _import(client, auth_headers, "{not json", expected=400)

    def test_too_many_wallets_rejected(self, client, auth_headers, monkeypatch):
        monkeypatch.setattr(backup, "MAX_OTHER_DOCS", 1)
        data = {"version": "2.0", "wallets": [{"name": "a"}, {"name": "b"}]}
        _import(client, auth_headers, _dump(data), expected=400)
