"""
欠款還款產生的記帳記錄，在明細被刪除或修改時連動欠款（docs/ROADMAP_v2.md 2c，
使用者 2026-12-16 定案「刪除退回、金額也同步」）。

- 刪除：欠款已付金額退回，還款紀錄移除；原本因這筆而結清的，變回未結清。
- 改金額：欠款已付跟著調整；超過剩餘金額就拒絕並提示最多可改成多少。
- 改日期：欠款的還款紀錄日期跟著改。
- 不能改類型；建立欠款時的「借出／借入」記錄不受影響。
- 舊資料（還款紀錄沒有 record_id）以金額＋日期對上。
"""

import os
import sys
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app  # noqa: E402
import auth as auth_module  # noqa: E402
import db as db_module  # noqa: E402

DEBTS = "/admin/api/debts"
RECORDS = "/admin/api/accounting/records"


@pytest.fixture
def client():
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    with app.test_client() as c:
        yield c


@pytest.fixture
def headers():
    uid = str(ObjectId())
    token = auth_module.generate_jwt(uid, f"{uid}@example.com", "DebtCascade")
    return {"Authorization": f"Bearer {token}"}


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _yesterday():
    return (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")


def _create(client, headers, **extra):
    body = {"debt_type": "lent", "person": "Alice", "amount": 500, **extra}
    r = client.post(DEBTS, json=body, headers=headers)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def _repay(client, headers, debt_id, amount, member=None):
    path = (
        f"{DEBTS}/{debt_id}/repay"
        if member is None
        else f"{DEBTS}/{debt_id}/members/{member}/repay"
    )
    r = client.post(path, json={"amount": amount, "date": _today()}, headers=headers)
    assert r.status_code == 200, r.get_json()


def _debt(debt_id):
    return db_module.debts_collection.find_one({"_id": ObjectId(debt_id)})


def _repay_records(debt_id):
    return list(
        db_module.accounting_records_collection.find(
            {"debt_id": ObjectId(debt_id), "description": {"$regex": "^還款："}}
        ).sort("_id", 1)
    )


def _delete(client, headers, record):
    return client.delete(f"{RECORDS}/{record['_id']}", headers=headers)


def _put(client, headers, record, **body):
    return client.put(f"{RECORDS}/{record['_id']}", json=body, headers=headers)


def _members():
    return [{"name": "Bob", "share": 300}, {"name": "Carol", "share": 300}]


class TestDeleteRepaymentRecord:
    def test_delete_rolls_back_and_unsettles(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 200)
        _repay(client, headers, debt_id, 300)
        assert _debt(debt_id)["is_settled"] is True

        r = _delete(client, headers, _repay_records(debt_id)[1])

        assert r.status_code == 200
        debt = _debt(debt_id)
        assert debt["paid_amount"] == 200
        assert debt["is_settled"] is False
        assert [p["amount"] for p in debt["repayments"]] == [200]

    def test_delete_partial_keeps_unsettled(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 100)

        assert _delete(client, headers, _repay_records(debt_id)[0]).status_code == 200

        debt = _debt(debt_id)
        assert debt["paid_amount"] == 0
        assert debt["is_settled"] is False
        assert debt["repayments"] == []

    def test_manual_settle_survives_delete(self, client, headers):
        """使用者手動結清（沒付滿）的欠款，刪一筆還款不會被改回未結清。"""
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 100)
        _repay(client, headers, debt_id, 100)
        db_module.debts_collection.update_one(
            {"_id": ObjectId(debt_id)}, {"$set": {"is_settled": True}}
        )

        assert _delete(client, headers, _repay_records(debt_id)[0]).status_code == 200

        debt = _debt(debt_id)
        assert debt["paid_amount"] == 100
        assert debt["is_settled"] is True

    def test_member_delete_rolls_back_member(self, client, headers):
        debt_id = _create(client, headers, amount=600, members=_members())
        _repay(client, headers, debt_id, 300, member=0)
        _repay(client, headers, debt_id, 300, member=1)
        assert _debt(debt_id)["is_settled"] is True

        carol = [r for r in _repay_records(debt_id) if "Carol" in r["description"]]
        assert _delete(client, headers, carol[0]).status_code == 200

        debt = _debt(debt_id)
        assert debt["paid_amount"] == 300
        assert debt["members"][1]["paid_amount"] == 0
        assert debt["members"][1]["is_settled"] is False
        assert debt["members"][0]["is_settled"] is True
        assert debt["is_settled"] is False

    def test_legacy_record_without_link_matched_by_amount_and_date(
        self, client, headers
    ):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 200)
        _repay(client, headers, debt_id, 300)
        # 模擬舊資料：還款紀錄沒有 record_id、記帳記錄沒有 debt_role
        db_module.debts_collection.update_one(
            {"_id": ObjectId(debt_id)},
            {"$unset": {"repayments.0.record_id": "", "repayments.1.record_id": ""}},
        )
        db_module.accounting_records_collection.update_many(
            {"debt_id": ObjectId(debt_id)},
            {"$unset": {"debt_role": "", "debt_member_idx": ""}},
        )

        assert _delete(client, headers, _repay_records(debt_id)[1]).status_code == 200

        debt = _debt(debt_id)
        assert debt["paid_amount"] == 200
        assert [p["amount"] for p in debt["repayments"]] == [200]

    def test_legacy_member_record_matched_by_name(self, client, headers):
        debt_id = _create(client, headers, amount=600, members=_members())
        _repay(client, headers, debt_id, 300, member=1)
        db_module.accounting_records_collection.update_many(
            {"debt_id": ObjectId(debt_id)},
            {"$unset": {"debt_role": "", "debt_member_idx": ""}},
        )

        assert _delete(client, headers, _repay_records(debt_id)[0]).status_code == 200

        debt = _debt(debt_id)
        assert debt["members"][1]["paid_amount"] == 0
        assert debt["paid_amount"] == 0

    def test_opening_record_delete_leaves_debt(self, client, headers):
        w = client.post("/admin/api/wallets", json={"name": "借出"}, headers=headers)
        assert w.status_code == 201
        debt_id = _create(
            client,
            headers,
            record_flow=True,
            wallet_id=w.get_json()["id"],
            location="bank",
        )
        _repay(client, headers, debt_id, 100)
        opening = db_module.accounting_records_collection.find_one(
            {"debt_id": ObjectId(debt_id), "category": "借出"}
        )
        assert opening is not None

        assert _delete(client, headers, opening).status_code == 200

        assert _debt(debt_id)["paid_amount"] == 100

    def test_record_of_deleted_debt_can_still_be_removed(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 100)
        record = _repay_records(debt_id)[0]
        db_module.debts_collection.delete_one({"_id": ObjectId(debt_id)})

        assert _delete(client, headers, record).status_code == 200


class TestEditRepaymentRecord:
    def test_lower_amount_rolls_back_and_unsettles(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 500)

        r = _put(client, headers, _repay_records(debt_id)[0], amount=350)

        assert r.status_code == 200, r.get_json()
        debt = _debt(debt_id)
        assert debt["paid_amount"] == 350
        assert debt["is_settled"] is False
        assert debt["repayments"][0]["amount"] == 350

    def test_raise_within_remaining_settles(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 300)

        r = _put(client, headers, _repay_records(debt_id)[0], amount=500)

        assert r.status_code == 200, r.get_json()
        debt = _debt(debt_id)
        assert debt["paid_amount"] == 500
        assert debt["is_settled"] is True

    def test_raise_beyond_remaining_rejected(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 100)
        _repay(client, headers, debt_id, 300)
        record = _repay_records(debt_id)[1]

        r = _put(client, headers, record, amount=450)

        assert r.status_code == 400
        assert r.get_json()["max_amount"] == 400
        assert _debt(debt_id)["paid_amount"] == 400
        stored = db_module.accounting_records_collection.find_one(
            {"_id": record["_id"]}
        )
        assert stored["amount"] == 300

    def test_member_raise_beyond_share_rejected(self, client, headers):
        debt_id = _create(client, headers, amount=600, members=_members())
        _repay(client, headers, debt_id, 200, member=0)

        r = _put(client, headers, _repay_records(debt_id)[0], amount=350)

        assert r.status_code == 400
        assert r.get_json()["max_amount"] == 300
        assert _debt(debt_id)["members"][0]["paid_amount"] == 200

    def test_member_lower_amount_syncs_member(self, client, headers):
        debt_id = _create(client, headers, amount=600, members=_members())
        _repay(client, headers, debt_id, 300, member=0)

        r = _put(client, headers, _repay_records(debt_id)[0], amount=120)

        assert r.status_code == 200, r.get_json()
        debt = _debt(debt_id)
        assert debt["members"][0]["paid_amount"] == 120
        assert debt["members"][0]["is_settled"] is False
        assert debt["paid_amount"] == 120

    def test_date_change_syncs_repayment_entry(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 100)

        r = _put(client, headers, _repay_records(debt_id)[0], date=_yesterday())

        assert r.status_code == 200, r.get_json()
        assert _debt(debt_id)["repayments"][0]["date"] == _yesterday()

    def test_unchanged_amount_resubmit_does_nothing(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 500)

        r = _put(
            client,
            headers,
            _repay_records(debt_id)[0],
            amount=500,
            description="改備註",
        )

        assert r.status_code == 200, r.get_json()
        debt = _debt(debt_id)
        assert debt["paid_amount"] == 500
        assert debt["is_settled"] is True

    def test_type_change_rejected(self, client, headers):
        debt_id = _create(client, headers)
        _repay(client, headers, debt_id, 100)

        r = _put(client, headers, _repay_records(debt_id)[0], type="expense")

        assert r.status_code == 400
        assert _debt(debt_id)["paid_amount"] == 100
