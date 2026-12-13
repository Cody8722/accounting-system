"""
test_debt_flows.py — 欠款金流記到錢包與位置（欠款畫面用）。

重點：還款／借出入帳可指定錢包、銀行／現金與分類；現金不夠付不准寫入且欠款不變；
不帶錢包維持舊行為；借出時一併記支出，收回後淨資產與借出前相同（修正淨值偏一個本金）。
"""

import os
import sys
from datetime import datetime

import pytest
from bson import ObjectId

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db as db_module

DEBTS = "/admin/api/debts"
RECORDS = "/admin/api/accounting/records"


def _today():
    return datetime.now().strftime("%Y-%m-%d")


@pytest.fixture
def wallet(client, auth_headers):
    r = client.post(
        "/admin/api/wallets", json={"name": "欠款測試"}, headers=auth_headers
    )
    assert r.status_code == 201
    return r.get_json()["id"]


def _income(client, headers, wallet_id, amount, location):
    r = client.post(
        RECORDS,
        json={
            "type": "income",
            "amount": amount,
            "category": "薪水",
            "date": _today(),
            "location": location,
            "wallet_id": wallet_id,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.get_json()


def _create(client, headers, **over):
    payload = {
        "debt_type": "borrowed",
        "person": "Bob",
        "amount": 300,
        "date": _today(),
    }
    payload.update(over)
    return client.post(DEBTS, json=payload, headers=headers)


def _debt_records(debt_id):
    return list(
        db_module.accounting_records_collection.find({"debt_id": ObjectId(debt_id)})
    )


def _overview(client, headers):
    r = client.get("/admin/api/stats/overview", headers=headers)
    assert r.status_code == 200
    return r.get_json()


@pytest.mark.integration
class TestRepayFlow:
    def test_repay_records_wallet_location_and_category(
        self, client, auth_headers, wallet
    ):
        _income(client, auth_headers, wallet, 1000, "bank")
        debt_id = _create(client, auth_headers).get_json()["id"]
        r = client.post(
            f"{DEBTS}/{debt_id}/repay",
            json={
                "amount": 300,
                "date": _today(),
                "wallet_id": wallet,
                "location": "bank",
                "category": "晚餐",
            },
            headers=auth_headers,
        )
        assert r.status_code == 200, r.get_json()
        assert r.get_json()["is_settled"] is True
        [rec] = _debt_records(debt_id)
        assert rec["type"] == "expense"
        assert rec["wallet_id"] == ObjectId(wallet)
        assert rec["location"] == "bank"
        assert rec["category"] == "晚餐"

    def test_repay_default_category(self, client, auth_headers, wallet):
        _income(client, auth_headers, wallet, 1000, "bank")
        debt_id = _create(client, auth_headers).get_json()["id"]
        client.post(
            f"{DEBTS}/{debt_id}/repay",
            json={"amount": 100, "wallet_id": wallet, "location": "bank"},
            headers=auth_headers,
        )
        assert _debt_records(debt_id)[0]["category"] == "債務償還"

    def test_repay_from_cash_insufficient_rejected_and_debt_unchanged(
        self, client, auth_headers, wallet
    ):
        _income(client, auth_headers, wallet, 50, "cash")
        debt_id = _create(client, auth_headers).get_json()["id"]
        r = client.post(
            f"{DEBTS}/{debt_id}/repay",
            json={"amount": 300, "wallet_id": wallet, "location": "cash"},
            headers=auth_headers,
        )
        assert r.status_code == 409
        debt = client.get(f"{DEBTS}/{debt_id}", headers=auth_headers).get_json()
        assert debt["paid_amount"] == 0
        assert debt["repayments"] == []
        assert _debt_records(debt_id) == []

    def test_collect_into_cash_has_no_balance_check(self, client, auth_headers, wallet):
        debt_id = _create(client, auth_headers, debt_type="lent").get_json()["id"]
        r = client.post(
            f"{DEBTS}/{debt_id}/repay",
            json={"amount": 300, "wallet_id": wallet, "location": "cash"},
            headers=auth_headers,
        )
        assert r.status_code == 200
        [rec] = _debt_records(debt_id)
        assert (rec["type"], rec["category"], rec["location"]) == (
            "income",
            "債務收回",
            "cash",
        )

    def test_repay_without_wallet_keeps_old_behaviour(self, client, auth_headers):
        debt_id = _create(client, auth_headers).get_json()["id"]
        r = client.post(
            f"{DEBTS}/{debt_id}/repay", json={"amount": 100}, headers=auth_headers
        )
        assert r.status_code == 200
        [rec] = _debt_records(debt_id)
        assert "wallet_id" not in rec and "location" not in rec

    def test_repay_invalid_location_rejected(self, client, auth_headers, wallet):
        debt_id = _create(client, auth_headers).get_json()["id"]
        r = client.post(
            f"{DEBTS}/{debt_id}/repay",
            json={"amount": 100, "wallet_id": wallet, "location": "moon"},
            headers=auth_headers,
        )
        assert r.status_code == 400
        assert _debt_records(debt_id) == []

    def test_member_repay_records_wallet_location(self, client, auth_headers, wallet):
        debt_id = client.post(
            DEBTS,
            json={
                "debt_type": "lent",
                "person": "聚餐",
                "amount": 600,
                "members": [{"name": "A", "share": 300}, {"name": "B", "share": 300}],
            },
            headers=auth_headers,
        ).get_json()["id"]
        r = client.post(
            f"{DEBTS}/{debt_id}/members/0/repay",
            json={"amount": 300, "wallet_id": wallet, "location": "bank"},
            headers=auth_headers,
        )
        assert r.status_code == 200
        [rec] = _debt_records(debt_id)
        assert rec["location"] == "bank" and rec["wallet_id"] == ObjectId(wallet)


@pytest.mark.integration
class TestOpenFlow:
    def test_lent_with_flow_records_expense_and_keeps_net_worth(
        self, client, auth_headers, wallet
    ):
        _income(client, auth_headers, wallet, 1000, "bank")
        net_before = _overview(client, auth_headers)["net_balance"]

        r = _create(
            client,
            auth_headers,
            debt_type="lent",
            amount=400,
            record_flow=True,
            wallet_id=wallet,
            location="bank",
        )
        assert r.status_code == 201, r.get_json()
        debt_id = r.get_json()["id"]
        [rec] = _debt_records(debt_id)
        assert (rec["type"], rec["category"], rec["amount"]) == ("expense", "借出", 400)
        assert _overview(client, auth_headers)["net_balance"] == net_before

        client.post(
            f"{DEBTS}/{debt_id}/repay",
            json={"amount": 400, "wallet_id": wallet, "location": "bank"},
            headers=auth_headers,
        )
        after = _overview(client, auth_headers)
        assert after["net_balance"] == net_before
        assert after["receivable"] == 0

    def test_borrowed_with_flow_records_income(self, client, auth_headers, wallet):
        r = _create(
            client, auth_headers, record_flow=True, wallet_id=wallet, location="cash"
        )
        assert r.status_code == 201
        [rec] = _debt_records(r.get_json()["id"])
        assert (rec["type"], rec["category"], rec["location"]) == (
            "income",
            "借入",
            "cash",
        )

    def test_lent_from_cash_insufficient_rejected_and_no_debt(
        self, client, auth_headers, wallet
    ):
        before = len(client.get(DEBTS, headers=auth_headers).get_json())
        r = _create(
            client,
            auth_headers,
            debt_type="lent",
            amount=999999,
            record_flow=True,
            wallet_id=wallet,
            location="cash",
        )
        assert r.status_code == 409
        assert len(client.get(DEBTS, headers=auth_headers).get_json()) == before

    def test_record_flow_without_target_rejected(self, client, auth_headers):
        r = _create(client, auth_headers, record_flow=True)
        assert r.status_code == 400

    def test_without_flow_creates_no_record(self, client, auth_headers):
        r = _create(client, auth_headers)
        assert r.status_code == 201
        assert _debt_records(r.get_json()["id"]) == []

    def test_invalid_date_rejected(self, client, auth_headers):
        assert _create(client, auth_headers, date="2026-13-40").status_code == 400
