"""
test_geo.py — 記帳地點座標 `geo`（路線圖 2f，地點部分）。

重點：合法座標正規化後存下；壞值略過且不擋記帳；沒帶時不產生欄位（向下兼容）；
編輯可只補座標或用 null 清除；欄位名是 `geo`，不影響銀行／現金的 `location`。
"""

import os
import sys
from datetime import datetime

import pytest
from bson import ObjectId

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db as db_module
from routes.records import _geo_field

URL = "/admin/api/accounting/records"
TAIPEI = {"lat": 25.0339639, "lon": 121.5644722, "accuracy": 18.25, "source": "gps"}


def _payload(**over):
    data = {
        "type": "income",
        "amount": 80,
        "category": "薪水",
        "date": datetime.now().strftime("%Y-%m-%d"),
        "description": "地點測試",
        "location": "bank",
    }
    data.update(over)
    return data


def _stored(record_id):
    return db_module.accounting_records_collection.find_one(
        {"_id": ObjectId(record_id)}
    )


class TestGeoFieldUnit:
    def test_valid_is_normalized(self):
        assert _geo_field({"geo": TAIPEI}) == {
            "geo": {
                "lat": 25.033964,
                "lon": 121.564472,
                "accuracy": 18.2,
                "source": "gps",
            }
        }

    def test_absent_returns_empty(self):
        assert _geo_field({}) == {}

    def test_null_clears(self):
        assert _geo_field({"geo": None}) == {"geo": None}

    def test_exif_source_without_accuracy(self):
        got = _geo_field({"geo": {"lat": -33.86, "lon": 151.2, "source": "exif"}})
        assert got["geo"]["accuracy"] is None
        assert got["geo"]["source"] == "exif"

    @pytest.mark.parametrize(
        "geo",
        [
            "25,121",
            [25, 121],
            {"lat": 91, "lon": 121, "source": "gps"},
            {"lat": 25, "lon": -181, "source": "gps"},
            {"lat": "25", "lon": 121, "source": "gps"},
            {"lat": True, "lon": 121, "source": "gps"},
            {"lat": float("nan"), "lon": 121, "source": "gps"},
            {"lat": 25, "lon": 121, "source": "manual"},
            {"lat": 25, "lon": 121},
        ],
    )
    def test_invalid_is_ignored(self, geo):
        assert _geo_field({"geo": geo}) == {}

    @pytest.mark.parametrize("accuracy", [-1, 200_000, "10", float("inf"), False])
    def test_bad_accuracy_becomes_none(self, accuracy):
        got = _geo_field({"geo": {**TAIPEI, "accuracy": accuracy}})
        assert got["geo"]["accuracy"] is None


class TestGeoApi:
    def test_post_stores_geo_and_keeps_location(self, client, auth_headers):
        r = client.post(URL, json=_payload(geo=TAIPEI), headers=auth_headers)
        assert r.status_code == 201, r.get_json()
        doc = _stored(r.get_json()["id"])
        assert doc["geo"]["lat"] == 25.033964
        assert doc["geo"]["source"] == "gps"
        assert doc["location"] == "bank"

    def test_post_without_geo_has_no_field(self, client, auth_headers):
        r = client.post(URL, json=_payload(), headers=auth_headers)
        assert r.status_code == 201
        assert "geo" not in _stored(r.get_json()["id"])

    def test_post_with_bad_geo_still_saves(self, client, auth_headers):
        r = client.post(
            URL, json=_payload(geo={"lat": 999, "lon": 0}), headers=auth_headers
        )
        assert r.status_code == 201
        assert "geo" not in _stored(r.get_json()["id"])

    def test_split_income_puts_geo_on_both_records(self, client, auth_headers):
        r = client.post(
            URL,
            json=_payload(
                geo=TAIPEI, restricted_amount=30, restricted_description="代收"
            ),
            headers=auth_headers,
        )
        assert r.status_code == 201, r.get_json()
        body = r.get_json()
        assert _stored(body["id"])["geo"]["source"] == "gps"
        assert _stored(body["restricted_id"])["geo"]["source"] == "gps"

    def test_put_geo_only_patches_and_null_clears(self, client, auth_headers):
        r = client.post(URL, json=_payload(), headers=auth_headers)
        rid = r.get_json()["id"]
        before = _stored(rid)

        r = client.put(f"{URL}/{rid}", json={"geo": TAIPEI}, headers=auth_headers)
        assert r.status_code == 200, r.get_json()
        after = _stored(rid)
        assert after["geo"]["lon"] == 121.564472
        for key in ("amount", "category", "date", "location", "description"):
            assert after[key] == before[key]

        r = client.put(f"{URL}/{rid}", json={"geo": None}, headers=auth_headers)
        assert r.status_code == 200
        assert _stored(rid)["geo"] is None

    def test_put_without_geo_keeps_it(self, client, auth_headers):
        r = client.post(URL, json=_payload(geo=TAIPEI), headers=auth_headers)
        rid = r.get_json()["id"]
        r = client.put(f"{URL}/{rid}", json={"amount": 99}, headers=auth_headers)
        assert r.status_code == 200
        assert _stored(rid)["geo"]["lat"] == 25.033964
