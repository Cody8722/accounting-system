"""
test_occurred_at.py — 記帳時間戳 `occurred_at`＋`tz_offset_min`（路線圖 2f，時間部分）。

重點：合理的時間戳原樣存下；不合理（格式錯、偏移越界、未來、與 date 對不上）退回
伺服器時間；沒帶的舊式請求不產生新欄位（向下兼容）；改日期會移除已不符的時間戳。
"""

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db as db_module
from routes.records import DEFAULT_TZ_OFFSET_MIN, _time_fields

URL = "/admin/api/accounting/records"


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _payload(date, **over):
    data = {
        "type": "income",
        "amount": 50,
        "category": "薪水",
        "date": date,
        "description": "時間戳測試",
        "location": "bank",
    }
    data.update(over)
    return data


def _stored(record_id):
    return db_module.accounting_records_collection.find_one(
        {"_id": ObjectId(record_id)}
    )


class TestTimeFieldsUnit:
    NOW = datetime(2026, 12, 6, 10, 0, 0)

    def test_valid_is_kept_as_is(self):
        at = datetime(2026, 12, 6, 4, 30)  # UTC；+480 → 本地 12:30 同日
        got = _time_fields(
            {"occurred_at": _iso(at), "tz_offset_min": 480}, "2026-12-06", self.NOW
        )
        assert got == {"occurred_at": at, "tz_offset_min": 480}

    def test_absent_returns_empty(self):
        assert _time_fields({}, "2026-12-06", self.NOW) == {}

    def test_crossing_midnight_uses_local_date(self):
        # UTC 12-05 20:00 在 +480 是 12-06 04:00 → date 必須是 12-06
        at = datetime(2026, 12, 5, 20, 0)
        ok = _time_fields(
            {"occurred_at": _iso(at), "tz_offset_min": 480}, "2026-12-06", self.NOW
        )
        assert ok["occurred_at"] == at
        bad = _time_fields(
            {"occurred_at": _iso(at), "tz_offset_min": 480}, "2026-12-05", self.NOW
        )
        assert bad == {"occurred_at": self.NOW, "tz_offset_min": DEFAULT_TZ_OFFSET_MIN}

    @pytest.mark.parametrize(
        "payload",
        [
            {"occurred_at": "不是時間", "tz_offset_min": 480},
            {"occurred_at": "2026-12-06T04:30:00", "tz_offset_min": 480},  # 沒時區
            {"occurred_at": "2026-12-06T04:30:00.000Z", "tz_offset_min": 9999},
            {"occurred_at": "2026-12-06T04:30:00.000Z", "tz_offset_min": True},
            {"occurred_at": "2026-12-06T04:30:00.000Z", "tz_offset_min": "480"},
            {"occurred_at": "2026-12-06T04:30:00.000Z"},  # 缺偏移
            {"occurred_at": 1765000000000, "tz_offset_min": 480},  # 非字串
            {"occurred_at": "2030-12-06T04:30:00.000Z", "tz_offset_min": 480},  # 未來
        ],
    )
    def test_invalid_falls_back_to_server_time(self, payload):
        got = _time_fields(payload, "2026-12-06", self.NOW)
        assert got == {"occurred_at": self.NOW, "tz_offset_min": DEFAULT_TZ_OFFSET_MIN}

    def test_negative_and_non_whole_hour_offsets(self):
        at = datetime(2026, 12, 6, 2, 0)  # 紐約 -300 → 12-05 21:00
        got = _time_fields(
            {"occurred_at": _iso(at), "tz_offset_min": -300}, "2026-12-05", self.NOW
        )
        assert got["tz_offset_min"] == -300
        at2 = datetime(2026, 12, 6, 0, 0)  # 加德滿都 +345 → 05:45 同日
        got2 = _time_fields(
            {"occurred_at": _iso(at2), "tz_offset_min": 345}, "2026-12-06", self.NOW
        )
        assert got2["tz_offset_min"] == 345


@pytest.mark.integration
class TestOccurredAtApi:
    def _now_parts(self):
        now = datetime.now(timezone.utc)
        local = now + timedelta(minutes=480)
        return now, local.strftime("%Y-%m-%d")

    def test_post_stores_time_fields(self, client, auth_headers):
        now, date = self._now_parts()
        r = client.post(
            URL,
            json=_payload(date, occurred_at=_iso(now), tz_offset_min=480),
            headers=auth_headers,
        )
        assert r.status_code == 201
        doc = _stored(r.get_json()["id"])
        assert doc["tz_offset_min"] == 480
        assert abs(doc["occurred_at"] - now.replace(tzinfo=None)) < timedelta(seconds=1)

    def test_post_without_time_fields_is_unchanged(self, client, auth_headers):
        _, date = self._now_parts()
        r = client.post(URL, json=_payload(date), headers=auth_headers)
        assert r.status_code == 201
        doc = _stored(r.get_json()["id"])
        assert "occurred_at" not in doc and "tz_offset_min" not in doc

    def test_post_mismatched_date_falls_back_not_rejected(self, client, auth_headers):
        now, _ = self._now_parts()
        r = client.post(
            URL,
            json=_payload("2020-01-01", occurred_at=_iso(now), tz_offset_min=480),
            headers=auth_headers,
        )
        assert r.status_code == 201
        doc = _stored(r.get_json()["id"])
        assert doc["tz_offset_min"] == DEFAULT_TZ_OFFSET_MIN
        assert abs(doc["occurred_at"] - now.replace(tzinfo=None)) < timedelta(seconds=5)

    def test_transfer_stores_time_fields(self, client, auth_headers):
        now, date = self._now_parts()
        wallet_id = client.post(
            "/admin/api/wallets", json={"name": "時間戳測試帳戶"}, headers=auth_headers
        ).get_json()["id"]
        # 需要銀行餘額才能轉出：先記一筆銀行收入
        client.post(
            URL,
            json={
                "type": "income",
                "amount": 1000,
                "category": "薪水",
                "date": date,
                "location": "bank",
                "wallet_id": wallet_id,
            },
            headers=auth_headers,
        )
        r = client.post(
            URL + "/transfer",
            json={
                "wallet_id": wallet_id,
                "from_location": "bank",
                "to_location": "cash",
                "amount": 100,
                "date": date,
                "occurred_at": _iso(now),
                "tz_offset_min": 480,
            },
            headers=auth_headers,
        )
        assert r.status_code == 201, r.get_json()
        assert _stored(r.get_json()["id"])["tz_offset_min"] == 480

    def test_put_same_date_keeps_time_fields(self, client, auth_headers):
        now, date = self._now_parts()
        rid = client.post(
            URL,
            json=_payload(date, occurred_at=_iso(now), tz_offset_min=480),
            headers=auth_headers,
        ).get_json()["id"]
        r = client.put(
            f"{URL}/{rid}",
            json={"date": date, "description": "改備註"},
            headers=auth_headers,
        )
        assert r.status_code == 200
        assert _stored(rid)["tz_offset_min"] == 480

    def test_put_date_change_without_time_removes_stale_fields(
        self, client, auth_headers
    ):
        now, date = self._now_parts()
        rid = client.post(
            URL,
            json=_payload(date, occurred_at=_iso(now), tz_offset_min=480),
            headers=auth_headers,
        ).get_json()["id"]
        r = client.put(
            f"{URL}/{rid}", json={"date": "2020-01-01"}, headers=auth_headers
        )
        assert r.status_code == 200
        doc = _stored(rid)
        assert doc["date"] == "2020-01-01"
        assert "occurred_at" not in doc and "tz_offset_min" not in doc

    def test_put_date_change_with_new_time_replaces(self, client, auth_headers):
        now, date = self._now_parts()
        rid = client.post(
            URL,
            json=_payload(date, occurred_at=_iso(now), tz_offset_min=480),
            headers=auth_headers,
        ).get_json()["id"]
        old = datetime(2020, 1, 1, 4, 0)
        r = client.put(
            f"{URL}/{rid}",
            json={"date": "2020-01-01", "occurred_at": _iso(old), "tz_offset_min": 480},
            headers=auth_headers,
        )
        assert r.status_code == 200
        assert _stored(rid)["occurred_at"] == old

    def test_old_record_without_fields_still_listed(self, client, auth_headers):
        _, date = self._now_parts()
        client.post(URL, json=_payload(date, description="舊式"), headers=auth_headers)
        r = client.get(URL + "?limit=50", headers=auth_headers)
        assert r.status_code == 200
        assert any(x["description"] == "舊式" for x in r.get_json()["records"])
