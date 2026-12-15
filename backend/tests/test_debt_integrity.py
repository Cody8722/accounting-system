"""
欠款還款的資料正確性（路線圖 2d）

- 還款「先讀再寫」：兩個請求都讀到舊的 paid_amount，後寫的會蓋掉先寫的，少算一筆。
  用「讀到過期快照」的確定性測試重現（mongomock 的多執行緒並發本身不原子，不可靠）。
- 編輯欠款成員後，欠款層級的 paid_amount／is_settled 要跟著成員重算。
"""

import copy
import os
import sys
from unittest import mock

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-testing-only"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app  # noqa: E402
import auth as auth_module  # noqa: E402
import db as db_module  # noqa: E402

DEBTS = "/admin/api/debts"


@pytest.fixture
def client():
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    with app.test_client() as c:
        yield c


@pytest.fixture
def headers():
    uid = str(ObjectId())
    token = auth_module.generate_jwt(uid, f"{uid}@example.com", "Integrity")
    return {"Authorization": f"Bearer {token}"}


def _create(client, headers, **extra):
    body = {"debt_type": "lent", "person": "Alice", "amount": 500, **extra}
    r = client.post(DEBTS, json=body, headers=headers)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def _get(client, headers, debt_id):
    r = client.get(f"{DEBTS}/{debt_id}", headers=headers)
    assert r.status_code == 200
    return r.get_json()


def _with_stale_debt(debt_id, stale):
    """讓下一次以 _id 查這筆欠款的 find_one 回傳過期快照（模擬兩個請求同時讀）。"""
    coll = db_module.debts_collection
    real_find_one = coll.find_one
    calls = {"n": 0}

    def stale_find_one(query=None, *a, **kw):
        if query and query.get("_id") == ObjectId(debt_id) and calls["n"] == 0:
            calls["n"] += 1
            return copy.deepcopy(stale)
        return real_find_one(query, *a, **kw)

    return mock.patch.object(coll, "find_one", side_effect=stale_find_one)


class TestRepayNoLostUpdate:
    def test_stale_read_repay_keeps_both_payments(self, client, headers):
        debt_id = _create(client, headers)
        stale = copy.deepcopy(
            db_module.debts_collection.find_one({"_id": ObjectId(debt_id)})
        )

        r1 = client.post(
            f"{DEBTS}/{debt_id}/repay", json={"amount": 100}, headers=headers
        )
        assert r1.status_code == 200

        with _with_stale_debt(debt_id, stale):
            r2 = client.post(
                f"{DEBTS}/{debt_id}/repay", json={"amount": 150}, headers=headers
            )
        assert r2.status_code == 200

        d = _get(client, headers, debt_id)
        assert d["paid_amount"] == 250
        assert len(d["repayments"]) == 2
        assert d["is_settled"] is False

    def test_stale_read_still_settles_when_total_reaches_amount(self, client, headers):
        debt_id = _create(client, headers)
        stale = copy.deepcopy(
            db_module.debts_collection.find_one({"_id": ObjectId(debt_id)})
        )
        client.post(f"{DEBTS}/{debt_id}/repay", json={"amount": 300}, headers=headers)

        with _with_stale_debt(debt_id, stale):
            r2 = client.post(
                f"{DEBTS}/{debt_id}/repay", json={"amount": 200}, headers=headers
            )
        assert r2.get_json()["is_settled"] is True
        d = _get(client, headers, debt_id)
        assert d["paid_amount"] == 500
        assert d["is_settled"] is True

    def test_stale_read_member_repay_keeps_both_payments(self, client, headers):
        debt_id = _create(
            client,
            headers,
            amount=600,
            members=[{"name": "Bob", "share": 300}, {"name": "Carol", "share": 300}],
        )
        stale = copy.deepcopy(
            db_module.debts_collection.find_one({"_id": ObjectId(debt_id)})
        )
        r1 = client.post(
            f"{DEBTS}/{debt_id}/members/0/repay", json={"amount": 300}, headers=headers
        )
        assert r1.status_code == 200

        with _with_stale_debt(debt_id, stale):
            r2 = client.post(
                f"{DEBTS}/{debt_id}/members/1/repay",
                json={"amount": 300},
                headers=headers,
            )
        assert r2.status_code == 200
        assert r2.get_json()["is_settled"] is True

        d = _get(client, headers, debt_id)
        assert [m["paid_amount"] for m in d["members"]] == [300, 300]
        assert all(m["is_settled"] for m in d["members"])
        assert d["paid_amount"] == 600
        assert d["is_settled"] is True


class TestEditMembersRecomputesTotals:
    def test_edit_members_recomputes_paid_and_settled(self, client, headers):
        debt_id = _create(
            client,
            headers,
            amount=600,
            members=[{"name": "Bob", "share": 300}, {"name": "Carol", "share": 300}],
        )
        client.post(
            f"{DEBTS}/{debt_id}/members/0/repay", json={"amount": 300}, headers=headers
        )

        r = client.put(
            f"{DEBTS}/{debt_id}",
            json={
                "members": [
                    {"name": "Bob", "share": 300, "paid_amount": 300},
                    {"name": "Carol", "share": 300, "paid_amount": 120},
                ]
            },
            headers=headers,
        )
        assert r.status_code == 200
        d = _get(client, headers, debt_id)
        assert d["paid_amount"] == 420
        assert d["is_settled"] is False
        assert d["members"][0]["is_settled"] is True
        assert d["members"][1]["is_settled"] is False

    def test_edit_members_all_paid_settles_debt(self, client, headers):
        debt_id = _create(
            client,
            headers,
            amount=600,
            members=[{"name": "Bob", "share": 300}, {"name": "Carol", "share": 300}],
        )
        r = client.put(
            f"{DEBTS}/{debt_id}",
            json={
                "members": [
                    {"name": "Bob", "share": 300, "paid_amount": 300},
                    {"name": "Carol", "share": 300, "paid_amount": 300},
                ]
            },
            headers=headers,
        )
        assert r.status_code == 200
        d = _get(client, headers, debt_id)
        assert d["paid_amount"] == 600
        assert d["is_settled"] is True


class TestOverpaymentRejected:
    def test_repay_exact_remaining_settles(self, client, headers):
        debt_id = _create(client, headers)
        client.post(f"{DEBTS}/{debt_id}/repay", json={"amount": 200}, headers=headers)
        r = client.post(
            f"{DEBTS}/{debt_id}/repay", json={"amount": 300}, headers=headers
        )
        assert r.status_code == 200
        assert r.get_json()["is_settled"] is True

    def test_repay_over_remaining_rejected_with_max(self, client, headers):
        debt_id = _create(client, headers, debt_type="borrowed")
        client.post(f"{DEBTS}/{debt_id}/repay", json={"amount": 200}, headers=headers)
        r = client.post(
            f"{DEBTS}/{debt_id}/repay", json={"amount": 300.5}, headers=headers
        )
        assert r.status_code == 400
        body = r.get_json()
        assert body["max_amount"] == 300
        assert "最多可還 300" in body["error"]
        d = _get(client, headers, debt_id)
        assert d["paid_amount"] == 200
        assert len(d["repayments"]) == 1

    def test_lent_overpay_message_says_collect(self, client, headers):
        debt_id = _create(client, headers)
        r = client.post(
            f"{DEBTS}/{debt_id}/repay", json={"amount": 501}, headers=headers
        )
        assert r.status_code == 400
        assert "最多可收 500" in r.get_json()["error"]

    def test_overpay_does_not_create_ledger_record(self, client, headers):
        debt_id = _create(client, headers)
        before = db_module.accounting_records_collection.count_documents(
            {"debt_id": ObjectId(debt_id)}
        )
        client.post(f"{DEBTS}/{debt_id}/repay", json={"amount": 999}, headers=headers)
        after = db_module.accounting_records_collection.count_documents(
            {"debt_id": ObjectId(debt_id)}
        )
        assert after == before

    def test_stale_read_cannot_overpay(self, client, headers):
        """兩筆同時送出、各自都沒超額，但加起來超過：後到的那筆要被擋。"""
        debt_id = _create(client, headers)
        stale = copy.deepcopy(
            db_module.debts_collection.find_one({"_id": ObjectId(debt_id)})
        )
        r1 = client.post(
            f"{DEBTS}/{debt_id}/repay", json={"amount": 400}, headers=headers
        )
        assert r1.status_code == 200
        with _with_stale_debt(debt_id, stale):
            r2 = client.post(
                f"{DEBTS}/{debt_id}/repay", json={"amount": 400}, headers=headers
            )
        assert r2.status_code == 400
        assert r2.get_json()["max_amount"] == 100
        assert _get(client, headers, debt_id)["paid_amount"] == 400

    def test_member_over_share_rejected_with_max(self, client, headers):
        debt_id = _create(
            client,
            headers,
            amount=600,
            members=[{"name": "Bob", "share": 300}, {"name": "Carol", "share": 300}],
        )
        client.post(
            f"{DEBTS}/{debt_id}/members/0/repay", json={"amount": 100}, headers=headers
        )
        r = client.post(
            f"{DEBTS}/{debt_id}/members/0/repay", json={"amount": 250}, headers=headers
        )
        assert r.status_code == 400
        assert r.get_json()["max_amount"] == 200
        assert "最多可收 200" in r.get_json()["error"]
        d = _get(client, headers, debt_id)
        assert d["members"][0]["paid_amount"] == 100
        assert d["paid_amount"] == 100

    def test_member_stale_read_cannot_overpay(self, client, headers):
        debt_id = _create(
            client,
            headers,
            amount=600,
            members=[{"name": "Bob", "share": 300}, {"name": "Carol", "share": 300}],
        )
        stale = copy.deepcopy(
            db_module.debts_collection.find_one({"_id": ObjectId(debt_id)})
        )
        client.post(
            f"{DEBTS}/{debt_id}/members/0/repay", json={"amount": 200}, headers=headers
        )
        with _with_stale_debt(debt_id, stale):
            r2 = client.post(
                f"{DEBTS}/{debt_id}/members/0/repay",
                json={"amount": 200},
                headers=headers,
            )
        assert r2.status_code == 400
        assert r2.get_json()["max_amount"] == 100
