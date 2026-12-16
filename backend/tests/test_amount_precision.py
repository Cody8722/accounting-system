"""
金額小數位（路線圖 2d「後端不限金額小數位」）

現有規格（test_accounting.py::test_create_record_with_many_decimals）規定多位小數仍回 201，
所以不拒絕，而是收下後四捨五入到分；四捨五入後變成 0 的正數視為無效。
"""

import os
import sys
from datetime import datetime

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-testing-only"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app  # noqa: E402
import auth as auth_module  # noqa: E402
import db as db_module  # noqa: E402
from extensions import validate_amount, validate_non_negative_amount  # noqa: E402


class TestValidatorsRoundToCents:
    @pytest.mark.parametrize(
        "raw, expected",
        [(100.123456, 100.12), (0.125, 0.13), ("19.999", 20.0), (5, 5.0)],
    )
    def test_validate_amount_rounds(self, raw, expected):
        ok, value = validate_amount(raw)
        assert ok
        assert value == expected

    @pytest.mark.parametrize("raw", [0.001, 0.004, "0.0049"])
    def test_validate_amount_rejects_below_one_cent(self, raw):
        ok, _ = validate_amount(raw)
        assert not ok

    def test_non_negative_rounds_and_allows_zero(self):
        assert validate_non_negative_amount(33.335) == (True, 33.34)
        assert validate_non_negative_amount(0.001) == (True, 0.0)
        assert validate_non_negative_amount(0) == (True, 0.0)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    app.config["RATELIMIT_ENABLED"] = False
    with app.test_client() as c:
        yield c


@pytest.fixture
def headers():
    uid = str(ObjectId())
    token = auth_module.generate_jwt(uid, f"{uid}@example.com", "Precision")
    return {"Authorization": f"Bearer {token}"}


def test_record_amount_stored_rounded(client, headers):
    w = client.post("/admin/api/wallets", json={"name": "小數"}, headers=headers)
    assert w.status_code == 201
    r = client.post(
        "/admin/api/accounting/records",
        json={
            "wallet_id": w.get_json()["id"],
            "location": "bank",
            "type": "income",
            "amount": 100.123456,
            "category": "測試",
            "date": datetime.now().strftime("%Y-%m-%d"),
        },
        headers=headers,
    )
    assert r.status_code == 201, r.get_json()
    doc = db_module.accounting_records_collection.find_one(
        {"_id": ObjectId(r.get_json()["id"])}
    )
    assert doc["amount"] == 100.12


def test_debt_amount_stored_rounded(client, headers):
    r = client.post(
        "/admin/api/debts",
        json={"debt_type": "lent", "person": "A", "amount": 33.335},
        headers=headers,
    )
    assert r.status_code == 201
    doc = db_module.debts_collection.find_one({"_id": ObjectId(r.get_json()["id"])})
    assert doc["amount"] == 33.34
