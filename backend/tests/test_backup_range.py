"""
備份（json／zip）可選日期範圍（2026-12-20 使用者定案）。

- 記錄只取範圍內，加上配對到範圍外的另一半（解鎖、自動提領），關聯不斷
- 錢包、欠款、定期、預算、分類設定照樣整份帶
- 備份標明是部分備份（range）；部分備份不能整批還原，只能合併
- 日期格式錯、起日晚於迄日 → 400
- zip 只帶範圍內（含連帶）記錄的照片
"""

import zipfile
from io import BytesIO

from tests.test_backup import _dump, _import, _load, _new_headers
from tests.test_backup_zip import _upload_photo, photo_root  # noqa: F401
from tests.test_balance_invariants import (
    ACCOUNTING,
    _expense,
    _income,
    _post,
    _wallet,
)

EXPORT = f"{ACCOUNTING}/export"


def _export_range(client, headers, start, end, fmt="json", expected=200):
    res = client.get(
        f"{EXPORT}?format={fmt}&start_date={start}&end_date={end}", headers=headers
    )
    assert res.status_code == expected, res.get_data(as_text=True)[:300]
    return res


def _api_id(value):
    """記錄 API 回的 ID 是 {"$oid": ...}。"""
    return value["$oid"] if isinstance(value, dict) else value


def _records(client, headers):
    res = client.get(f"{ACCOUNTING}/records?limit=500", headers=headers)
    assert res.status_code == 200
    return res.get_json()["records"]


def _account_with_cross_month_unlock(client, headers):
    """一月收入拆出受限資金，二月才解鎖；另有一月、二月各一筆普通記錄。"""
    w = _wallet(client, headers, "主")
    _income(client, headers, 100, "cash", w, date="2026-01-10", description="一月")
    _expense(client, headers, 30, w, date="2026-02-10", description="二月")
    created = _income(
        client, headers, 800, "bank", w, date="2026-01-05", restricted_amount=1000
    )
    _post(
        client,
        headers,
        f"{ACCOUNTING}/records/{created['restricted_id']}/unlock",
        {"date": "2026-02-05"},
    )
    return w, created["restricted_id"]


class TestRangeExport:
    def test_only_range_records_but_everything_else(self, client):
        headers = _new_headers(client)
        w = _wallet(client, headers, "甲")
        _income(client, headers, 100, "cash", w, date="2026-01-10")
        _expense(
            client,
            headers,
            30,
            w,
            date="2026-02-10",
            description="二月",
        )
        _post(
            client,
            headers,
            "/admin/api/recurring",
            {
                "name": "房租",
                "amount": 9000,
                "type": "expense",
                "category": "居住",
                "day_of_month": 5,
                "wallet_id": w,
            },
        )

        data = _load(
            _export_range(client, headers, "2026-02-01", "2026-02-28").get_data(
                as_text=True
            )
        )

        assert [r["date"] for r in data["records"]] == ["2026-02-10"]
        assert data["count"] == 1
        assert data["range"] == {"start_date": "2026-02-01", "end_date": "2026-02-28"}
        assert any(str(x["_id"]) == w for x in data["wallets"])
        assert len(data["recurring"]) == 1

    def test_full_backup_has_no_range(self, client):
        headers = _new_headers(client)
        _income(client, headers, 100, "bank", date="2026-01-10")
        data = _load(
            client.get(f"{EXPORT}?format=json", headers=headers).get_data(as_text=True)
        )
        assert "range" not in data
        assert data["count"] == 1

    def test_later_range_pulls_in_earlier_restricted(self, client):
        """二月的解鎖收入／支出指向一月的受限資金：一月那筆也要帶上。"""
        headers = _new_headers(client)
        _, restricted_id = _account_with_cross_month_unlock(client, headers)

        data = _load(
            _export_range(client, headers, "2026-02-01", "2026-02-28").get_data(
                as_text=True
            )
        )
        ids = {str(r["_id"]) for r in data["records"]}
        assert restricted_id in ids
        unlock = [r for r in data["records"] if r.get("source_restricted_id")]
        assert unlock and all(str(r["source_restricted_id"]) in ids for r in unlock)
        for r in data["records"]:
            if r.get("linked_income_id"):
                assert str(r["linked_income_id"]) in ids
        # 一月的普通收入不在範圍、也沒有關聯，不帶
        assert "一月" not in {r.get("description") for r in data["records"]}

    def test_earlier_range_pulls_in_later_unlock_pair(self, client):
        """一月的受限資金在二月解鎖：解鎖時記在二月的那筆支出也要帶上。

        （解鎖是把受限資金那筆本身改成收入、日期不變，另外新增一筆解鎖日的支出。）"""
        headers = _new_headers(client)
        _, restricted_id = _account_with_cross_month_unlock(client, headers)

        data = _load(
            _export_range(client, headers, "2026-01-01", "2026-01-31").get_data(
                as_text=True
            )
        )
        feb = [r for r in data["records"] if r["date"].startswith("2026-02")]
        # 只有解鎖支出；二月的普通支出不帶
        assert [r["type"] for r in feb] == ["expense"]
        assert str(feb[0]["source_restricted_id"]) == restricted_id
        assert all(r.get("description") != "二月" for r in data["records"]), data[
            "records"
        ]

    def test_auto_withdrawal_pair_included(self, client):
        headers = _new_headers(client)
        w = _wallet(client, headers, "甲")
        _income(client, headers, 1000, "bank", w, date="2026-02-01")
        _expense(client, headers, 320, w, date="2026-02-10", confirm_withdrawal=True)

        data = _load(
            _export_range(client, headers, "2026-02-10", "2026-02-10").get_data(
                as_text=True
            )
        )
        ids = {str(r["_id"]) for r in data["records"]}
        expense = next(r for r in data["records"] if r["type"] == "expense")
        assert str(expense["source_transfer_id"]) in ids

    def test_bad_range_rejected(self, client):
        headers = _new_headers(client)
        for fmt in ("json", "zip"):
            _export_range(client, headers, "2026-03-01", "2026-02-01", fmt, 400)
            _export_range(client, headers, "2026-13-01", "2026-12-31", fmt, 400)


class TestRangeRestore:
    def test_partial_backup_cannot_replace(self, client):
        headers = _new_headers(client)
        _account_with_cross_month_unlock(client, headers)
        before = len(_records(client, headers))
        text = _export_range(client, headers, "2026-02-01", "2026-02-28").get_data(
            as_text=True
        )

        res = _import(client, headers, text, mode="replace", expected=400)
        assert "合併" in res["error"]
        assert len(_records(client, headers)) == before

    def test_tampered_range_still_cannot_replace(self, client):
        """range 欄位只要存在且不是 null 就算部分備份。"""
        headers = _new_headers(client)
        _income(client, headers, 100, "bank", date="2026-01-10")
        data = _load(
            client.get(f"{EXPORT}?format=json", headers=headers).get_data(as_text=True)
        )
        data["range"] = {}
        _import(client, headers, _dump(data), mode="replace", expected=400)

    def test_partial_backup_merges_with_links_intact(self, client):
        headers = _new_headers(client)
        _account_with_cross_month_unlock(client, headers)
        text = _export_range(client, headers, "2026-02-01", "2026-02-28").get_data(
            as_text=True
        )

        other = _new_headers(client)
        _import(client, other, text, mode="merge")
        restored = _records(client, other)
        ids = {_api_id(r["_id"]) for r in restored}
        by_unlock = [r for r in restored if r.get("source_restricted_id")]
        by_split = [r for r in restored if r.get("linked_income_id")]
        assert by_unlock and by_split
        assert all(_api_id(r["source_restricted_id"]) in ids for r in by_unlock)
        assert all(_api_id(r["linked_income_id"]) in ids for r in by_split)

    def test_merge_back_into_same_account_is_all_duplicates(self, client):
        headers = _new_headers(client)
        _account_with_cross_month_unlock(client, headers)
        before = len(_records(client, headers))
        text = _export_range(client, headers, "2026-02-01", "2026-02-28").get_data(
            as_text=True
        )
        result = _import(client, headers, text, mode="merge")
        assert result["imported"] == 0
        assert len(_records(client, headers)) == before


class TestRangeZip:
    def test_zip_has_only_range_photos(self, client, photo_root):  # noqa: F811
        headers = _new_headers(client)
        jan = _income(client, headers, 100, "bank", date="2026-01-10")
        feb = _income(client, headers, 200, "bank", date="2026-02-10")
        _upload_photo(client, headers, jan["id"])
        _upload_photo(client, headers, feb["id"])

        blob = _export_range(
            client, headers, "2026-02-01", "2026-02-28", fmt="zip"
        ).get_data()
        with zipfile.ZipFile(BytesIO(blob)) as zf:
            names = zf.namelist()
            data = _load(zf.read("backup.json").decode("utf-8"))
        photo_dirs = {n.split("/")[1] for n in names if n.startswith("photos/")}
        assert photo_dirs == {feb["id"]}
        assert data["range"]["start_date"] == "2026-02-01"

    def test_partial_zip_cannot_replace(self, client, photo_root):  # noqa: F811
        headers = _new_headers(client)
        _income(client, headers, 100, "bank", date="2026-02-10")
        blob = _export_range(
            client, headers, "2026-02-01", "2026-02-28", fmt="zip"
        ).get_data()
        res = client.post(
            f"{ACCOUNTING}/import?mode=replace",
            data={"file": (BytesIO(blob), "backup.zip")},
            headers=headers,
            content_type="multipart/form-data",
        )
        assert res.status_code == 400
        assert "合併" in res.get_json()["error"]
