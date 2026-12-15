"""
錢包名稱不可重複、數量上限（路線圖 2d，2026-12-16 使用者定案：禁止同名＋上限 50 個）

- 名稱比對忽略頭尾空白與大小寫，和自己其他錢包（含已封存）同名就回 409
- 改名成自己原本的名字可以；改成別的錢包的名字不行
- 每個帳號最多 50 個錢包（含已封存）
- 已經同名的舊資料不動
"""

import os
import sys

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-testing-only"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app  # noqa: E402
import auth as auth_module  # noqa: E402
import db as db_module  # noqa: E402
from routes.wallets import MAX_WALLETS  # noqa: E402

WALLETS = "/admin/api/wallets"


@pytest.fixture
def client():
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    with app.test_client() as c:
        yield c


@pytest.fixture
def user():
    uid = str(ObjectId())
    token = auth_module.generate_jwt(uid, f"{uid}@example.com", "Wallet Limits")
    return {"id": uid, "headers": {"Authorization": f"Bearer {token}"}}


def _create(client, user, name):
    return client.post(WALLETS, json={"name": name}, headers=user["headers"])


def test_limit_is_50():
    assert MAX_WALLETS == 50


class TestDuplicateName:
    def test_same_name_rejected(self, client, user):
        assert _create(client, user, "零用錢").status_code == 201
        r = _create(client, user, "零用錢")
        assert r.status_code == 409
        assert "零用錢" in r.get_json()["error"]

    def test_case_and_whitespace_insensitive(self, client, user):
        assert _create(client, user, "Cash").status_code == 201
        assert _create(client, user, "  cash ").status_code == 409

    def test_archived_wallet_name_still_taken(self, client, user):
        wid = _create(client, user, "舊帳戶").get_json()["id"]
        r = client.put(
            f"{WALLETS}/{wid}", json={"archived": True}, headers=user["headers"]
        )
        assert r.status_code == 200
        assert _create(client, user, "舊帳戶").status_code == 409

    def test_other_user_can_use_same_name(self, client, user):
        assert _create(client, user, "零用錢").status_code == 201
        uid2 = str(ObjectId())
        token = auth_module.generate_jwt(uid2, f"{uid2}@example.com", "Other")
        other = {"headers": {"Authorization": f"Bearer {token}"}}
        assert _create(client, other, "零用錢").status_code == 201

    def test_rename_to_other_wallets_name_rejected(self, client, user):
        _create(client, user, "A")
        wid = _create(client, user, "B").get_json()["id"]
        r = client.put(f"{WALLETS}/{wid}", json={"name": "a"}, headers=user["headers"])
        assert r.status_code == 409
        doc = db_module.wallets_collection.find_one({"_id": ObjectId(wid)})
        assert doc["name"] == "B"

    def test_rename_to_own_name_allowed(self, client, user):
        wid = _create(client, user, "B").get_json()["id"]
        r = client.put(
            f"{WALLETS}/{wid}", json={"name": " B "}, headers=user["headers"]
        )
        assert r.status_code == 200

    def test_existing_duplicates_untouched_and_still_editable(self, client, user):
        """升級前就同名的舊資料：不搬遷，仍可改其他欄位。"""
        coll = db_module.wallets_collection
        ids = [
            coll.insert_one(
                {"user_id": ObjectId(user["id"]), "name": "重複", "archived": False}
            ).inserted_id
            for _ in range(2)
        ]
        r = client.put(
            f"{WALLETS}/{ids[0]}", json={"color": "#ff0000"}, headers=user["headers"]
        )
        assert r.status_code == 200
        r = client.put(
            f"{WALLETS}/{ids[0]}", json={"name": "不重複了"}, headers=user["headers"]
        )
        assert r.status_code == 200


class TestWalletLimit:
    def test_cannot_exceed_limit(self, client, user):
        coll = db_module.wallets_collection
        coll.insert_many(
            [
                {
                    "user_id": ObjectId(user["id"]),
                    "name": f"w{i}",
                    "archived": i % 2 == 0,
                }
                for i in range(MAX_WALLETS)
            ]
        )
        r = _create(client, user, "第 51 個")
        assert r.status_code == 400
        assert "50" in r.get_json()["error"]

    def test_under_limit_ok(self, client, user):
        coll = db_module.wallets_collection
        coll.insert_many(
            [
                {"user_id": ObjectId(user["id"]), "name": f"w{i}", "archived": False}
                for i in range(MAX_WALLETS - 1)
            ]
        )
        assert _create(client, user, "第 50 個").status_code == 201
