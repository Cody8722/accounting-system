"""
在明細改「借出／借入」記錄的金額時，欠款金額一起改（使用者 2026-12-26 定案）。

以前只改到記錄、欠款停在原金額，淨資產從此差一截，全部還清也補不回來。
- 改得比已還的少：拒絕，記錄與欠款都不變。
- 多人分帳：拒絕（不知道差額該算給誰）。
- 欠款已刪除、或只改備註：照常可以改。
"""

import os
import sys
from datetime import datetime

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app  # noqa: E402
import auth as auth_module  # noqa: E402
import db as db_module  # noqa: E402

DEBTS = "/admin/api/debts"
RECORDS = "/admin/api/accounting/records"
FLOW = {"record_flow": True, "location": "bank"}


@pytest.fixture
def client():
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    with app.test_client() as c:
        yield c


@pytest.fixture
def headers():
    uid = str(ObjectId())
    token = auth_module.generate_jwt(uid, f"{uid}@example.com", "DebtOpenEdit")
    return {"Authorization": f"Bearer {token}"}


def _create(client, headers, debt_type="lent", amount=400, **extra):
    body = {"debt_type": debt_type, "person": "Alice", "amount": amount}
    r = client.post(DEBTS, json={**body, **FLOW, **extra}, headers=headers)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def _repay(client, headers, debt_id, amount):
    body = {"amount": amount, "date": datetime.now().strftime("%Y-%m-%d")}
    r = client.post(f"{DEBTS}/{debt_id}/repay", json=body, headers=headers)
    assert r.status_code == 200, r.get_json()


def _debt(debt_id):
    return db_module.debts_collection.find_one({"_id": ObjectId(debt_id)})


def _open_record(debt_id):
    return db_module.accounting_records_collection.find_one(
        {"debt_id": ObjectId(debt_id), "category": {"$in": ["借出", "借入"]}}
    )


def _put(client, headers, record, **body):
    return client.put(f"{RECORDS}/{record['_id']}", json=body, headers=headers)


def _net(client, headers):
    r = client.get("/admin/api/stats/overview", headers=headers)
    assert r.status_code == 200
    return r.get_json()["net_balance"]


@pytest.mark.parametrize("debt_type", ["lent", "borrowed"])
@pytest.mark.parametrize("new_amount", [500, 250.5])
def test_amount_syncs_debt_and_keeps_net_worth(client, headers, debt_type, new_amount):
    debt_id = _create(client, headers, debt_type)
    assert _net(client, headers) == 0

    r = _put(client, headers, _open_record(debt_id), amount=new_amount)

    assert r.status_code == 200, r.get_json()
    assert _debt(debt_id)["amount"] == new_amount
    assert _net(client, headers) == 0
    _repay(client, headers, debt_id, new_amount)
    assert _debt(debt_id)["is_settled"] is True
    assert _net(client, headers) == 0


@pytest.mark.parametrize("debt_type,verb", [("lent", "收"), ("borrowed", "還")])
def test_below_paid_rejected(client, headers, debt_type, verb):
    debt_id = _create(client, headers, debt_type)
    _repay(client, headers, debt_id, 300)

    r = _put(client, headers, _open_record(debt_id), amount=299)

    assert r.status_code == 400
    assert f"已{verb} 300" in r.get_json()["error"]
    assert _debt(debt_id)["amount"] == 400
    assert _open_record(debt_id)["amount"] == 400


def test_lower_to_paid_settles_then_raise_unsettles(client, headers):
    debt_id = _create(client, headers)
    _repay(client, headers, debt_id, 300)

    assert _put(client, headers, _open_record(debt_id), amount=300).status_code == 200
    assert _debt(debt_id)["is_settled"] is True

    assert _put(client, headers, _open_record(debt_id), amount=450).status_code == 200
    debt = _debt(debt_id)
    assert (debt["amount"], debt["paid_amount"]) == (450, 300)
    assert debt["is_settled"] is False


def test_manual_settle_survives_amount_change(client, headers):
    """使用者手動結清（沒付滿）的欠款，改金額不會被改回未結清。"""
    debt_id = _create(client, headers)
    client.post(f"{DEBTS}/{debt_id}/settle", headers=headers)

    assert _put(client, headers, _open_record(debt_id), amount=500).status_code == 200

    assert _debt(debt_id)["is_settled"] is True


def test_members_amount_change_rejected_but_note_allowed(client, headers):
    members = [{"name": "Bob", "share": 200}, {"name": "Carol", "share": 200}]
    debt_id = _create(client, headers, members=members)
    record = _open_record(debt_id)

    r = _put(client, headers, record, amount=500)

    assert r.status_code == 400
    assert "多人分帳" in r.get_json()["error"]
    assert _open_record(debt_id)["amount"] == 400
    r = _put(client, headers, record, amount=400, description="聚餐")
    assert r.status_code == 200, r.get_json()
    assert _debt(debt_id)["amount"] == 400


def test_deleted_debt_record_still_editable(client, headers):
    debt_id = _create(client, headers)
    client.delete(f"{DEBTS}/{debt_id}", headers=headers)

    assert _put(client, headers, _open_record(debt_id), amount=500).status_code == 200


@pytest.mark.parametrize("debt_type", ["lent", "borrowed"])
def test_legacy_open_record_without_role_syncs(client, headers, debt_type):
    """debt_role 加入前建的借出／借入記錄沒有標記，也要同步。"""
    debt_id = _create(client, headers, debt_type)
    db_module.accounting_records_collection.update_one(
        {"_id": _open_record(debt_id)["_id"]}, {"$unset": {"debt_role": ""}}
    )

    assert _put(client, headers, _open_record(debt_id), amount=500).status_code == 200

    assert _debt(debt_id)["amount"] == 500


def test_legacy_repayment_with_edited_note_does_not_change_debt_amount(client, headers):
    """舊的還款記錄沒有標記、備註又被改過：不能誤認成借出記錄。"""
    debt_id = _create(client, headers)
    _repay(client, headers, debt_id, 100)
    query = {"debt_id": ObjectId(debt_id), "debt_role": "repayment"}
    record = db_module.accounting_records_collection.find_one(query)
    db_module.accounting_records_collection.update_one(
        {"_id": record["_id"]},
        {"$unset": {"debt_role": ""}, "$set": {"description": "自己改的"}},
    )

    assert _put(client, headers, record, amount=150).status_code == 200

    assert _debt(debt_id)["amount"] == 400
