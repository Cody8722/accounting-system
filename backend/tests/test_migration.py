"""
遷移代碼（docs/ROADMAP_v2.md 階段 2.5b）。

定案：
- 刪除帳號（進垃圾桶）時給一組代碼，只顯示一次，資料庫只存雜湊
- 之後在垃圾桶畫面用 Email＋密碼可重新產生，舊的立即失效；Email 被接管就不能再產生
- 代碼單次有效；另一個已登入的帳號輸入代碼，把來源資料「合併」進來（照片一起複製）
- 搬過之後，原主人仍可用密碼還原舊帳號（新帳號拿的是複本）；還原會讓代碼失效
- 保留期滿的帳號代碼失效；來源到期照樣清除
"""

import re
from datetime import datetime, timedelta

import db
from tests.test_backup import _build_account, _uid
from tests.test_backup_zip import JPEG, _upload_photo, photo_root  # noqa: F401
from tests.test_balance_invariants import (
    ACCOUNTING,
    _income,
    assert_balances_consistent,
)

PASSWORD = "MyS3cur3P@ssw0rd!XyZ"
CODE_RE = re.compile(r"^[A-Z0-9]{4}(-[A-Z0-9]{4}){4}$")


def _register(client, prefix="mig"):
    user = {
        "email": f"{prefix}{datetime.now().timestamp()}@example.com",
        "password": PASSWORD,
        "name": "Mig",
    }
    assert client.post("/api/auth/register", json=user).status_code in (200, 201)
    res = client.post(
        "/api/auth/login", json={"email": user["email"], "password": PASSWORD}
    )
    return {"Authorization": f"Bearer {res.get_json()['token']}"}, user


def _delete(client, headers, days=30):
    res = client.post(
        "/api/user/delete-account",
        json={"password": PASSWORD, "retention_days": days},
        headers=headers,
    )
    assert res.status_code == 200, res.get_json()
    return res.get_json()


def _redeem(client, headers, code, expected=200):
    res = client.post("/api/user/migrate-in", json={"code": code}, headers=headers)
    assert res.status_code == expected, res.get_json()
    return res.get_json()


def _reissue(client, user, password=PASSWORD, expected=200):
    res = client.post(
        "/api/auth/migration-code",
        json={"email": user["email"], "password": password},
    )
    assert res.status_code == expected, res.get_json()
    return res.get_json()


def _records(client, headers):
    res = client.get(f"{ACCOUNTING}/records?limit=500", headers=headers)
    assert res.status_code == 200
    return res.get_json()["records"]


class TestIssue:
    def test_delete_returns_code_once_and_stores_only_hash(self, client):
        headers, _ = _register(client)
        uid = _uid(headers)
        body = _delete(client, headers)
        code = body["migration_code"]
        assert CODE_RE.match(code)
        doc = db.users_collection.find_one({"_id": uid})
        flat = repr(doc)
        assert code not in flat and code.replace("-", "") not in flat
        assert doc.get("migration_code_hash")

    def test_immediate_purge_has_no_code(self, client):
        headers, _ = _register(client)
        body = _delete(client, headers, days=0)
        assert body.get("migration_code") is None

    def test_reissue_replaces_old_code(self, client):
        src_headers, src_user = _register(client)
        _income(client, src_headers, 100, "cash")
        old = _delete(client, src_headers)["migration_code"]
        new = _reissue(client, src_user)["migration_code"]
        assert CODE_RE.match(new) and new != old

        target, _ = _register(client, "tgt")
        _redeem(client, target, old, expected=400)
        _redeem(client, target, new)

    def test_reissue_needs_password_and_trashed_account(self, client):
        headers, user = _register(client)
        # 還沒刪除的帳號不能產生（先不做「不刪帳號也能遷移」）
        _reissue(client, user, expected=401)
        _delete(client, headers)
        _reissue(client, user, password="wrong-Passw0rd!!", expected=401)

    def test_reissue_refused_after_retention_expired(self, client):
        headers, user = _register(client)
        uid = _uid(headers)
        _delete(client, headers)
        db.users_collection.update_one(
            {"_id": uid}, {"$set": {"purge_at": datetime.now() - timedelta(hours=1)}}
        )
        _reissue(client, user, expected=410)

    def test_reissue_impossible_after_email_takeover(self, client):
        headers, user = _register(client)
        code = _delete(client, headers)["migration_code"]
        assert client.post("/api/auth/register", json=user).status_code == 201
        _reissue(client, user, expected=401)
        # 被接管的帳號，原本的代碼仍是唯一取回資料的方式
        target, _ = _register(client, "tgt")
        _redeem(client, target, code)


class TestRedeem:
    def test_merges_everything_with_balances_and_links(self, client):
        src_headers, _ = _register(client)
        expected = _build_account(client, src_headers)
        src_count = len(_records(client, src_headers))
        code = _delete(client, src_headers)["migration_code"]

        target, _ = _register(client, "tgt")
        _income(client, target, 70, "cash")
        result = _redeem(client, target, code)

        assert result["details"]["records"]["imported"] == src_count
        assert len(_records(client, target)) == src_count + 1
        assert_balances_consistent(client, target, expected + 70)

    def test_accepts_lowercase_and_spaces(self, client):
        src_headers, _ = _register(client)
        _income(client, src_headers, 100, "cash")
        code = _delete(client, src_headers)["migration_code"]
        target, _ = _register(client, "tgt")
        _redeem(client, target, f"  {code.lower().replace('-', ' ')} ")
        assert len(_records(client, target)) == 1

    def test_single_use_and_marks_source(self, client):
        src_headers, _ = _register(client)
        src_uid = _uid(src_headers)
        _income(client, src_headers, 100, "cash")
        code = _delete(client, src_headers)["migration_code"]
        target, _ = _register(client, "tgt")
        _redeem(client, target, code)
        _redeem(client, target, code, expected=400)

        src = db.users_collection.find_one({"_id": src_uid})
        assert src["migrated_to"] == _uid(target)
        assert src.get("migrated_at")
        assert not src.get("migration_code_hash")
        # 來源資料不動，到期照樣清除
        assert db.accounting_records_collection.count_documents({"user_id": src_uid})
        assert src.get("purge_at")

    def test_invalid_code_rejected(self, client):
        target, _ = _register(client, "tgt")
        res = _redeem(client, target, "AAAA-BBBB-CCCC-DDDD-EEEE", expected=400)
        assert "代碼" in res["error"]
        _redeem(client, target, "", expected=400)
        res = client.post("/api/user/migrate-in", json={"code": 123}, headers=target)
        assert res.status_code == 400

    def test_requires_login(self, client):
        res = client.post("/api/user/migrate-in", json={"code": "x"})
        assert res.status_code == 401

    def test_expired_source_code_rejected(self, client):
        src_headers, _ = _register(client)
        src_uid = _uid(src_headers)
        code = _delete(client, src_headers)["migration_code"]
        db.users_collection.update_one(
            {"_id": src_uid},
            {"$set": {"purge_at": datetime.now() - timedelta(hours=1)}},
        )
        target, _ = _register(client, "tgt")
        _redeem(client, target, code, expected=400)

    def test_restore_invalidates_code(self, client):
        src_headers, src_user = _register(client)
        code = _delete(client, src_headers)["migration_code"]
        res = client.post(
            "/api/auth/restore-account",
            json={"email": src_user["email"], "password": PASSWORD},
        )
        assert res.status_code == 200
        target, _ = _register(client, "tgt")
        _redeem(client, target, code, expected=400)

    def test_owner_can_still_restore_after_migration(self, client):
        src_headers, src_user = _register(client)
        _income(client, src_headers, 100, "cash")
        code = _delete(client, src_headers)["migration_code"]
        target, _ = _register(client, "tgt")
        _redeem(client, target, code)

        res = client.post(
            "/api/auth/restore-account",
            json={"email": src_user["email"], "password": PASSWORD},
        )
        assert res.status_code == 200
        restored = {"Authorization": f"Bearer {res.get_json()['token']}"}
        assert len(_records(client, restored)) == 1
        assert len(_records(client, target)) == 1

    def test_photos_copied_to_target(self, client, photo_root):  # noqa: F811
        src_headers, _ = _register(client)
        rec = _income(client, src_headers, 100, "cash")
        photo = _upload_photo(client, src_headers, rec["id"])
        code = _delete(client, src_headers)["migration_code"]

        target, _ = _register(client, "tgt")
        result = _redeem(client, target, code)
        assert result["details"]["photos"]["imported"] == 1

        new = _records(client, target)[0]
        new_id = new["_id"]["$oid"]
        assert new_id != rec["id"]
        pid = new["photos"][0]["id"]
        img = client.get(f"{ACCOUNTING}/records/{new_id}/photos/{pid}", headers=target)
        assert img.status_code == 200
        assert img.get_data() == JPEG
        assert photo  # 上傳成功

    def test_reissue_endpoint_passes_csrf_without_auth(self, client, monkeypatch):
        """公開端點（沒有 token）要放進 CSRF 公開名單，真實環境才不會一律 403。"""
        headers, user = _register(client)
        _delete(client, headers)
        monkeypatch.setenv("TESTING", "false")
        res = client.post(
            "/api/auth/migration-code",
            json={"email": user["email"], "password": PASSWORD},
        )
        assert res.status_code == 200, res.get_json()
