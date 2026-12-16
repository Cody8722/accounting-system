"""
編輯記錄時連動配對記錄（docs/ROADMAP_v2.md 2c，使用者 2026-12-16 定案）。

- 支出改大、現金不足：同新增，回 409 cash_insufficient，確認後提領調大。
- 有提領的支出改小或改成收入：提領跟著縮到剛好夠，不需要就刪掉。
- 收入改支出：位置改由系統判斷（現金），不沿用收入選的。
- 支出改錢包／日期：自動提領跟著搬。
- 解鎖後的收入與解鎖支出：金額雙向同步、錢包一起搬，日期各自獨立。
- 還沒解鎖的受限資金跟著拆分出它的收入搬錢包、位置、日期。
- 有配對記錄的收入／支出不能改類型。
"""

import os
import sys
from datetime import datetime, timedelta

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app
import auth as auth_module
import db as db_module
from routes.records import _get_location_balance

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
    token = auth_module.generate_jwt(user_id, f"{user_id}@example.com", "Cascade")
    return {"Authorization": f"Bearer {token}"}


def _new_wallet(client, headers, name):
    r = client.post("/admin/api/wallets", json={"name": name}, headers=headers)
    assert r.status_code == 201
    return r.get_json()["id"]


@pytest.fixture
def wallet(client, headers):
    return _new_wallet(client, headers, "連動A")


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _yesterday():
    return (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")


def _coll():
    return db_module.accounting_records_collection


def _get(record_id):
    return _coll().find_one({"_id": ObjectId(record_id)})


def _income(client, headers, wallet, amount, location="bank", **extra):
    r = client.post(
        RECORDS,
        json={
            "type": "income",
            "amount": amount,
            "category": "測試",
            "date": _today(),
            "wallet_id": wallet,
            "location": location,
            **extra,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def _expense(client, headers, wallet, amount, confirm=True):
    r = client.post(
        RECORDS,
        json={
            "type": "expense",
            "amount": amount,
            "category": "測試",
            "date": _today(),
            "wallet_id": wallet,
            "confirm_withdrawal": confirm,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def _put(client, headers, record_id, **body):
    return client.put(f"{RECORDS}/{record_id}", json=body, headers=headers)


def _cash(user_id, wallet):
    return _get_location_balance(ObjectId(user_id), ObjectId(wallet), "cash")


def _transfers(user_id):
    return list(_coll().find({"user_id": ObjectId(user_id), "type": "transfer"}))


class TestEditExpenseWithdrawal:
    def test_raising_amount_without_cash_asks_to_withdraw(
        self, client, headers, wallet, user_id
    ):
        _income(client, headers, wallet, 5000, location="bank")
        _income(client, headers, wallet, 500, location="cash")
        eid = _expense(client, headers, wallet, 300)

        r = _put(client, headers, eid, amount=900)

        assert r.status_code == 409
        body = r.get_json()
        assert body["error"] == "cash_insufficient"
        assert body["withdrawal_amount"] == 1000
        assert _get(eid)["amount"] == 300
        assert _transfers(user_id) == []

    def test_confirmed_raise_creates_withdrawal(self, client, headers, wallet, user_id):
        _income(client, headers, wallet, 5000, location="bank")
        _income(client, headers, wallet, 500, location="cash")
        eid = _expense(client, headers, wallet, 300)

        r = _put(client, headers, eid, amount=900, confirm_withdrawal=True)

        assert r.status_code == 200, r.get_json()
        transfers = _transfers(user_id)
        assert len(transfers) == 1
        assert transfers[0]["amount"] == 1000
        assert _get(eid)["source_transfer_id"] == transfers[0]["_id"]
        assert _cash(user_id, wallet) == 600

    def test_raise_beyond_existing_withdrawal_grows_it(
        self, client, headers, wallet, user_id
    ):
        _income(client, headers, wallet, 5000, location="bank")
        eid = _expense(client, headers, wallet, 300)  # 提領 1000

        r = _put(client, headers, eid, amount=1500)
        assert r.status_code == 409
        assert r.get_json()["withdrawal_amount"] == 1000  # 只需再多領 1000

        r = _put(client, headers, eid, amount=1500, confirm_withdrawal=True)
        assert r.status_code == 200
        transfers = _transfers(user_id)
        assert len(transfers) == 1
        assert transfers[0]["amount"] == 2000

    def test_lowering_amount_shrinks_withdrawal(self, client, headers, wallet, user_id):
        _income(client, headers, wallet, 5000, location="bank")
        eid = _expense(client, headers, wallet, 1500)  # 提領 2000

        r = _put(client, headers, eid, amount=300)

        assert r.status_code == 200, r.get_json()
        transfers = _transfers(user_id)
        assert len(transfers) == 1
        assert transfers[0]["amount"] == 1000

    def test_withdrawal_removed_when_no_longer_needed(
        self, client, headers, wallet, user_id
    ):
        _income(client, headers, wallet, 5000, location="bank")
        eid = _expense(client, headers, wallet, 300)  # 提領 1000
        _income(client, headers, wallet, 2000, location="cash")

        r = _put(client, headers, eid, amount=250)

        assert r.status_code == 200, r.get_json()
        assert _transfers(user_id) == []
        assert _get(eid)["source_transfer_id"] is None
        assert _cash(user_id, wallet) == 1750

    def test_expense_to_income_removes_withdrawal(
        self, client, headers, wallet, user_id
    ):
        _income(client, headers, wallet, 5000, location="bank")
        eid = _expense(client, headers, wallet, 300)

        r = _put(client, headers, eid, type="income")

        assert r.status_code == 200, r.get_json()
        assert _transfers(user_id) == []
        assert _get(eid)["source_transfer_id"] is None

    def test_description_only_edit_never_asks(self, client, headers, wallet, user_id):
        _income(client, headers, wallet, 100, location="cash")
        eid = _expense(client, headers, wallet, 100)
        # 現金之後被其他記錄扣成負的，改備註不該跳提領
        _coll().insert_one(
            {
                "user_id": ObjectId(user_id),
                "type": "expense",
                "amount": 500,
                "wallet_id": ObjectId(wallet),
                "location": "cash",
                "date": _today(),
            }
        )

        r = _put(client, headers, eid, description="只改備註")

        assert r.status_code == 200, r.get_json()
        assert _transfers(user_id) == []

    def test_withdrawal_follows_wallet_and_date(self, client, headers, wallet, user_id):
        other = _new_wallet(client, headers, "連動B")
        _income(client, headers, wallet, 5000, location="bank")
        _income(client, headers, other, 5000, location="bank")
        eid = _expense(client, headers, wallet, 300)

        r = _put(client, headers, eid, wallet_id=other, date=_yesterday())

        assert r.status_code == 200, r.get_json()
        transfers = _transfers(user_id)
        assert len(transfers) == 1
        assert transfers[0]["wallet_id"] == ObjectId(other)
        assert transfers[0]["date"] == _yesterday()
        assert _cash(user_id, wallet) == 0
        assert _cash(user_id, other) == 700

    def test_full_form_resubmit_without_changes_never_asks(
        self, client, headers, wallet, user_id
    ):
        """前端儲存時會把金額、錢包、類型全部重送；值沒變就不該重新檢查現金。"""
        _income(client, headers, wallet, 100, location="cash")
        eid = _expense(client, headers, wallet, 100)
        _coll().insert_one(
            {
                "user_id": ObjectId(user_id),
                "type": "expense",
                "amount": 500,
                "wallet_id": ObjectId(wallet),
                "location": "cash",
                "date": _today(),
            }
        )

        r = _put(
            client,
            headers,
            eid,
            type="expense",
            amount=100,
            category="測試",
            date=_today(),
            description="只改備註",
            wallet_id=wallet,
        )

        assert r.status_code == 200, r.get_json()
        assert _transfers(user_id) == []


class TestIncomeToExpenseLocation:
    def test_location_decided_by_system(self, client, headers, wallet):
        _income(client, headers, wallet, 2000, location="cash")
        iid = _income(client, headers, wallet, 300, location="bank")["id"]

        r = _put(client, headers, iid, type="expense")

        assert r.status_code == 200, r.get_json()
        assert _get(iid)["location"] == "cash"

    def test_asks_to_withdraw_when_cash_short(self, client, headers, wallet, user_id):
        _income(client, headers, wallet, 5000, location="bank")
        iid = _income(client, headers, wallet, 300, location="bank")["id"]

        r = _put(client, headers, iid, type="expense")
        assert r.status_code == 409
        assert _get(iid)["type"] == "income"

        r = _put(client, headers, iid, type="expense", confirm_withdrawal=True)
        assert r.status_code == 200
        record = _get(iid)
        assert record["location"] == "cash"
        assert record["source_transfer_id"] is not None
        assert len(_transfers(user_id)) == 1


class TestUnlockedPairSync:
    def _unlocked(self, client, headers, wallet):
        rid = _income(client, headers, wallet, 100, restricted_amount=500)[
            "restricted_id"
        ]
        r = client.post(
            f"{RECORDS}/{rid}/unlock", json={"date": _today()}, headers=headers
        )
        assert r.status_code == 201
        return rid, r.get_json()["expense_id"]

    def test_income_amount_syncs_expense(self, client, headers, wallet):
        income_id, expense_id = self._unlocked(client, headers, wallet)

        r = _put(client, headers, income_id, amount=600)

        assert r.status_code == 200, r.get_json()
        assert _get(expense_id)["amount"] == 600

    def test_expense_amount_syncs_income(self, client, headers, wallet):
        income_id, expense_id = self._unlocked(client, headers, wallet)

        r = _put(client, headers, expense_id, amount=450)

        assert r.status_code == 200, r.get_json()
        assert _get(income_id)["amount"] == 450

    def test_wallet_moves_both(self, client, headers, wallet):
        other = _new_wallet(client, headers, "解鎖B")
        income_id, expense_id = self._unlocked(client, headers, wallet)

        r = _put(client, headers, expense_id, wallet_id=other)

        assert r.status_code == 200, r.get_json()
        assert _get(income_id)["wallet_id"] == ObjectId(other)
        assert _get(expense_id)["wallet_id"] == ObjectId(other)

    def test_income_location_moves_expense(self, client, headers, wallet):
        income_id, expense_id = self._unlocked(client, headers, wallet)

        r = _put(client, headers, income_id, location="cash")

        assert r.status_code == 200, r.get_json()
        assert _get(expense_id)["location"] == "cash"

    def test_dates_stay_independent(self, client, headers, wallet):
        income_id, expense_id = self._unlocked(client, headers, wallet)
        before = _get(expense_id)["date"]

        r = _put(client, headers, income_id, date=_yesterday())

        assert r.status_code == 200, r.get_json()
        assert _get(expense_id)["date"] == before

    def test_unlock_expense_edit_never_asks_to_withdraw(
        self, client, headers, wallet, user_id
    ):
        income_id, expense_id = self._unlocked(client, headers, wallet)

        r = _put(client, headers, expense_id, amount=5000)

        assert r.status_code == 200, r.get_json()
        assert _transfers(user_id) == []

    def test_type_change_rejected(self, client, headers, wallet):
        income_id, expense_id = self._unlocked(client, headers, wallet)

        assert _put(client, headers, income_id, type="expense").status_code == 400
        assert _put(client, headers, expense_id, type="income").status_code == 400


class TestRestrictedFollowsIncome:
    def test_wallet_location_date_follow(self, client, headers, wallet):
        other = _new_wallet(client, headers, "受限B")
        created = _income(client, headers, wallet, 100, restricted_amount=500)

        r = _put(
            client,
            headers,
            created["id"],
            wallet_id=other,
            location="cash",
            date=_yesterday(),
        )

        assert r.status_code == 200, r.get_json()
        restricted = _get(created["restricted_id"])
        assert restricted["wallet_id"] == ObjectId(other)
        assert restricted["location"] == "cash"
        assert restricted["date"] == _yesterday()

    def test_amount_change_leaves_restricted_amount(self, client, headers, wallet):
        created = _income(client, headers, wallet, 100, restricted_amount=500)

        assert _put(client, headers, created["id"], amount=200).status_code == 200

        assert _get(created["restricted_id"])["amount"] == 500

    def test_type_change_rejected(self, client, headers, wallet):
        created = _income(client, headers, wallet, 100, restricted_amount=500)

        r = _put(client, headers, created["id"], type="expense")

        assert r.status_code == 400
        assert _get(created["id"])["type"] == "income"
