"""
統計頁的銀行／現金維度（docs/ROADMAP_v2.md「統計頁銀行／現金」）：
GET /admin/api/accounting/stats 多回 location_stats，本期收入、支出各按
銀行（bank）／現金（cash）／未分類位置（none，舊資料）拆開；套用同樣的期間與
wallet_ids／categories 篩選。內部轉移、受限資金不算收支。
"""

import os
import sys

import pytest
from bson import ObjectId

os.environ["TESTING"] = "true"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app  # noqa: E402
import auth as auth_module  # noqa: E402
import db as db_module  # noqa: E402

STATS = "/admin/api/accounting/stats"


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
    token = auth_module.generate_jwt(user_id, f"{user_id}@example.com", "Stats")
    return {"Authorization": f"Bearer {token}"}


def _rec(user_id, rtype, amount, location=None, date="2026-03-10", **extra):
    doc = {
        "user_id": ObjectId(user_id),
        "type": rtype,
        "amount": amount,
        "category": "測試",
        "date": date,
        **extra,
    }
    if location is not None:
        doc["location"] = location
    return doc


def _stats(client, headers, query=""):
    r = client.get(
        f"{STATS}?start_date=2026-03-01&end_date=2026-03-31{query}", headers=headers
    )
    assert r.status_code == 200
    return r.get_json()


def test_splits_income_and_expense_by_location(client, headers, user_id):
    db_module.accounting_records_collection.insert_many(
        [
            _rec(user_id, "income", 1000, "bank"),
            _rec(user_id, "income", 200, "cash"),
            _rec(user_id, "expense", 300, "bank"),
            _rec(user_id, "expense", 50, "cash"),
            _rec(user_id, "expense", 70, "cash"),
            _rec(user_id, "expense", 5),  # 舊資料沒有位置
            # 不算收支的類型
            _rec(
                user_id,
                "transfer",
                100,
                from_location="bank",
                to_location="cash",
            ),
            _rec(user_id, "restricted", 400, "bank"),
            # 期間外
            _rec(user_id, "income", 9999, "bank", date="2026-04-01"),
        ]
    )

    body = _stats(client, headers)

    assert body["location_stats"] == {
        "income": {"bank": 1000, "cash": 200, "none": 0},
        "expense": {"bank": 300, "cash": 120, "none": 5},
    }
    # 原有欄位不變
    assert body["total_income"] == 1200
    assert body["total_expense"] == 425


def test_location_stats_follow_wallet_filter(client, headers, user_id):
    w1, w2 = ObjectId(), ObjectId()
    db_module.accounting_records_collection.insert_many(
        [
            _rec(user_id, "expense", 10, "cash", wallet_id=w1),
            _rec(user_id, "expense", 20, "bank", wallet_id=w2),
        ]
    )

    body = _stats(client, headers, f"&wallet_ids={w1}")

    assert body["location_stats"]["expense"] == {"bank": 0, "cash": 10, "none": 0}


def test_empty_period_has_zeroes(client, headers):
    body = _stats(client, headers)
    zero = {"bank": 0, "cash": 0, "none": 0}
    assert body["location_stats"] == {"income": zero, "expense": zero}
