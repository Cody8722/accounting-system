"""
配對記錄的完整性（docs/ROADMAP_v2.md 2c 技術修正）。

- 直接刪「支出現金不足，自動提領」的轉帳會讓支出指向不存在的記錄、現金變負：
  改為擋下並提示（使用者定案 2026-12-16），要刪請刪支出（提領會一起刪）。
- 轉帳與解鎖端點接受可選的 client_id，重送只生效一次（離線佇列能安全重送）。
- 全額受限（amount = 0）不寫主記錄，client_id 改寫在受限資金記錄上，重送不重複建立。
"""

import os
import sys
from datetime import datetime

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app
import auth as auth_module
import db as db_module

RECORDS = "/admin/api/accounting/records"


@pytest.fixture
def client():
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    with app.test_client() as c:
        yield c


@pytest.fixture
def user_id():
    return str(ObjectId())


@pytest.fixture
def headers(user_id):
    token = auth_module.generate_jwt(user_id, f"{user_id}@example.com", "Pairing")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def wallet(client, headers):
    r = client.post("/admin/api/wallets", json={"name": "配對"}, headers=headers)
    assert r.status_code == 201
    return r.get_json()["id"]


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _coll():
    return db_module.accounting_records_collection


def _income(client, headers, wallet, amount, location="bank", **extra):
    body = {
        "type": "income",
        "amount": amount,
        "category": "測試",
        "date": _today(),
        "wallet_id": wallet,
        "location": location,
        **extra,
    }
    return client.post(RECORDS, json=body, headers=headers)


def _expense_with_withdrawal(client, headers, wallet, amount):
    r = client.post(
        RECORDS,
        json={
            "type": "expense",
            "amount": amount,
            "category": "測試",
            "date": _today(),
            "wallet_id": wallet,
            "confirm_withdrawal": True,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.get_json()
    expense = _coll().find_one({"_id": ObjectId(r.get_json()["id"])})
    assert expense["source_transfer_id"] is not None
    return expense


def _transfer(client, headers, wallet, amount=300, **extra):
    return client.post(
        f"{RECORDS}/transfer",
        json={
            "wallet_id": wallet,
            "from_location": "bank",
            "to_location": "cash",
            "amount": amount,
            "date": _today(),
            **extra,
        },
        headers=headers,
    )


class TestAutoTransferDeleteBlocked:
    def test_deleting_auto_withdrawal_directly_is_blocked(
        self, client, headers, wallet
    ):
        _income(client, headers, wallet, 5000)
        expense = _expense_with_withdrawal(client, headers, wallet, 300)
        transfer_id = expense["source_transfer_id"]

        r = client.delete(f"{RECORDS}/{transfer_id}", headers=headers)

        assert r.status_code == 400
        assert "支出" in r.get_json()["error"]
        assert _coll().find_one({"_id": transfer_id}) is not None
        assert _coll().find_one({"_id": expense["_id"]})["source_transfer_id"] == (
            transfer_id
        )

    def test_deleting_expense_still_removes_its_withdrawal(
        self, client, headers, wallet
    ):
        _income(client, headers, wallet, 5000)
        expense = _expense_with_withdrawal(client, headers, wallet, 300)

        r = client.delete(f"{RECORDS}/{expense['_id']}", headers=headers)

        assert r.status_code == 200
        assert _coll().find_one({"_id": expense["source_transfer_id"]}) is None

    def test_manual_transfer_can_still_be_deleted(self, client, headers, wallet):
        _income(client, headers, wallet, 5000)
        r = _transfer(client, headers, wallet)
        assert r.status_code == 201

        r = client.delete(f"{RECORDS}/{r.get_json()['id']}", headers=headers)

        assert r.status_code == 200

    def test_orphan_auto_withdrawal_can_be_deleted(
        self, client, headers, wallet, user_id
    ):
        """舊資料：自動提領的支出早已不在，留下的提領要能刪掉。"""
        orphan = (
            _coll()
            .insert_one(
                {
                    "user_id": ObjectId(user_id),
                    "type": "transfer",
                    "wallet_id": ObjectId(wallet),
                    "from_location": "bank",
                    "to_location": "cash",
                    "amount": 1000,
                    "date": _today(),
                    "auto_generated": True,
                    "photos": [],
                }
            )
            .inserted_id
        )

        r = client.delete(f"{RECORDS}/{orphan}", headers=headers)

        assert r.status_code == 200
        assert _coll().find_one({"_id": orphan}) is None


class TestTransferClientId:
    def test_same_client_id_creates_one_transfer(self, client, headers, wallet):
        _income(client, headers, wallet, 5000)

        r1 = _transfer(client, headers, wallet, client_id="tr-cid-1")
        r2 = _transfer(client, headers, wallet, client_id="tr-cid-1")

        assert r1.status_code == 201
        assert r2.status_code == 200
        assert r2.get_json()["deduped"] is True
        assert r2.get_json()["id"] == r1.get_json()["id"]
        assert (
            _coll().count_documents({"wallet_id": ObjectId(wallet), "type": "transfer"})
            == 1
        )

    def test_without_client_id_creates_two(self, client, headers, wallet):
        _income(client, headers, wallet, 5000)

        assert _transfer(client, headers, wallet).status_code == 201
        assert _transfer(client, headers, wallet).status_code == 201

        assert (
            _coll().count_documents({"wallet_id": ObjectId(wallet), "type": "transfer"})
            == 2
        )

    def test_invalid_client_id_rejected(self, client, headers, wallet):
        _income(client, headers, wallet, 5000)

        r = _transfer(client, headers, wallet, client_id="  ")

        assert r.status_code == 400
        assert (
            _coll().count_documents({"wallet_id": ObjectId(wallet), "type": "transfer"})
            == 0
        )


class TestUnlockClientId:
    def _restricted(self, client, headers, wallet):
        r = _income(client, headers, wallet, 100, restricted_amount=500)
        assert r.status_code == 201
        return r.get_json()["restricted_id"]

    def test_resent_unlock_with_same_client_id_is_deduped(
        self, client, headers, wallet
    ):
        rid = self._restricted(client, headers, wallet)
        body = {"date": _today(), "client_id": "unlock-cid-1"}

        r1 = client.post(f"{RECORDS}/{rid}/unlock", json=body, headers=headers)
        r2 = client.post(f"{RECORDS}/{rid}/unlock", json=body, headers=headers)

        assert r1.status_code == 201
        assert r2.status_code == 200
        assert r2.get_json()["deduped"] is True
        assert r2.get_json()["expense_id"] == r1.get_json()["expense_id"]
        assert _coll().count_documents({"source_restricted_id": ObjectId(rid)}) == 1

    def test_second_unlock_without_client_id_still_rejected(
        self, client, headers, wallet
    ):
        rid = self._restricted(client, headers, wallet)

        r1 = client.post(
            f"{RECORDS}/{rid}/unlock", json={"date": _today()}, headers=headers
        )
        r2 = client.post(
            f"{RECORDS}/{rid}/unlock", json={"date": _today()}, headers=headers
        )

        assert r1.status_code == 201
        assert r2.status_code == 400

    def test_invalid_client_id_rejected(self, client, headers, wallet):
        rid = self._restricted(client, headers, wallet)

        r = client.post(
            f"{RECORDS}/{rid}/unlock",
            json={"date": _today(), "client_id": 123},
            headers=headers,
        )

        assert r.status_code == 400
        assert _coll().find_one({"_id": ObjectId(rid)})["type"] == "restricted"


class TestExpenseClientIdWithdrawal:
    def _post(self, client, headers, wallet):
        return client.post(
            RECORDS,
            json={
                "type": "expense",
                "amount": 300,
                "category": "測試",
                "date": _today(),
                "wallet_id": wallet,
                "confirm_withdrawal": True,
                "client_id": "exp-wd-1",
            },
            headers=headers,
        )

    def test_withdrawal_linked_and_resend_adds_nothing(
        self, client, headers, wallet, user_id
    ):
        """帶 client_id 時先寫支出再寫提領，仍要正確連上；重送不再多提領。"""
        _income(client, headers, wallet, 5000)

        r1 = self._post(client, headers, wallet)
        r2 = self._post(client, headers, wallet)

        assert r1.status_code == 201
        assert r2.status_code == 200
        expense = _coll().find_one({"_id": ObjectId(r1.get_json()["id"])})
        transfers = list(
            _coll().find({"user_id": ObjectId(user_id), "type": "transfer"})
        )
        assert len(transfers) == 1
        assert expense["source_transfer_id"] == transfers[0]["_id"]
        assert transfers[0]["amount"] == 1000


class TestFullyRestrictedClientId:
    def test_resent_fully_restricted_income_creates_one(self, client, headers, wallet):
        body = {"restricted_amount": 800, "client_id": "full-restricted-1"}

        r1 = _income(client, headers, wallet, 0, **body)
        r2 = _income(client, headers, wallet, 0, **body)

        assert r1.status_code == 201
        assert r2.status_code == 200
        assert r2.get_json()["deduped"] is True
        assert r2.get_json()["restricted_id"] == r1.get_json()["restricted_id"]
        assert (
            _coll().count_documents(
                {"wallet_id": ObjectId(wallet), "type": "restricted"}
            )
            == 1
        )
