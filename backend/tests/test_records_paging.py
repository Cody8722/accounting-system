"""
記錄分頁要穩定（docs/ROADMAP_v2.md 2e）：明細頁改成把當月所有頁都抓回來，
同一天的多筆記錄跨頁時不能重複或漏掉，所以日期相同時要再以 _id 排序。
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

RECORDS = "/admin/api/accounting/records"
DATE = "2026-03-15"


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
    token = auth_module.generate_jwt(user_id, f"{user_id}@example.com", "Paging")
    return {"Authorization": f"Bearer {token}"}


def _seed(user_id, n):
    ids = [ObjectId() for _ in range(n)]
    # 故意打亂寫入順序：只靠「插入順序」排的話，跨頁就會亂
    order = ids[1::2] + ids[0::2]
    db_module.accounting_records_collection.insert_many(
        [
            {
                "_id": oid,
                "user_id": ObjectId(user_id),
                "type": "expense",
                "amount": 10,
                "category": "測試",
                "date": DATE,
                "location": "cash",
            }
            for oid in order
        ]
    )
    return ids


def _page(client, headers, page, order):
    r = client.get(
        f"{RECORDS}?page={page}&limit=3&start_date={DATE}&end_date={DATE}"
        f"&sort_by=date&sort_order={order}",
        headers=headers,
    )
    assert r.status_code == 200
    body = r.get_json()
    return [x["_id"]["$oid"] for x in body["records"]], body["total_pages"]


@pytest.mark.parametrize("order", ["desc", "asc"])
def test_same_day_records_page_without_gaps_or_repeats(client, headers, user_id, order):
    ids = _seed(user_id, 10)

    seen = []
    page, pages = 1, 1
    while page <= pages:
        got, pages = _page(client, headers, page, order)
        seen.extend(got)
        page += 1

    expected = sorted((str(i) for i in ids), reverse=(order == "desc"))
    assert seen == expected
