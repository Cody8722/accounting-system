"""
餘額不變量測試（docs/ROADMAP_v2.md 的 2g）。

同一帳號下，三個端點算出來的錢必須一致：
- 位置餘額 GET /admin/api/wallets/location-summary（銀行＋現金）
- 錢包餘額 GET /admin/api/wallets/balances
- 概覽     GET /admin/api/stats/overview 的 cash_balance

這裡只涵蓋「記錄都帶位置」的操作路徑。
"""

from datetime import datetime

import pytest

ACCOUNTING = "/admin/api/accounting"


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _get(client, headers, url):
    res = client.get(url, headers=headers)
    assert res.status_code == 200, (url, res.get_json())
    return res.get_json()


def assert_balances_consistent(client, headers, expected_total):
    """三個端點彼此一致，且等於手算的預期值（避免三邊一起是 0 也算過）。"""
    overview = _get(client, headers, "/admin/api/stats/overview")
    wallets = _get(client, headers, "/admin/api/wallets/balances")
    summary = _get(client, headers, "/admin/api/wallets/location-summary")

    assert overview["cash_balance"] == pytest.approx(expected_total)
    assert sum(w["balance"] for w in wallets) == pytest.approx(expected_total)

    by_wallet = {w["wallet_id"]: w["balance"] for w in wallets}
    by_location = {w["wallet_id"]: w["total_balance"] for w in summary["wallets"]}
    assert by_location == pytest.approx(by_wallet)

    totals = summary["location_totals"]
    assert totals["bank"] + totals["cash"] == pytest.approx(expected_total)


def _post(client, headers, url, body, expected=201):
    res = client.post(url, json=body, headers=headers)
    assert res.status_code == expected, (url, body, res.get_json())
    return res.get_json()


def _wallet(client, headers, name):
    return _post(client, headers, "/admin/api/wallets", {"name": name})["id"]


def _income(client, headers, amount, location, wallet_id=None, **extra):
    body = {
        "type": "income",
        "amount": amount,
        "category": "薪水",
        "date": _today(),
        "location": location,
        **extra,
    }
    if wallet_id:
        body["wallet_id"] = wallet_id
    return _post(client, headers, f"{ACCOUNTING}/records", body)


def _expense(client, headers, amount, wallet_id=None, **extra):
    body = {
        "type": "expense",
        "amount": amount,
        "category": "飲食",
        "date": _today(),
        **extra,
    }
    if wallet_id:
        body["wallet_id"] = wallet_id
    return _post(client, headers, f"{ACCOUNTING}/records", body)


def test_income_in_several_wallets_and_locations(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    b = _wallet(client, auth_headers, "乙")
    _income(client, auth_headers, 1000.5, "bank", a)
    _income(client, auth_headers, 200, "cash", b)
    _income(client, auth_headers, 30.25, "cash")  # 未分類錢包

    assert_balances_consistent(client, auth_headers, 1230.75)


def test_expense_with_enough_cash(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    _income(client, auth_headers, 500, "cash", a)
    _expense(client, auth_headers, 120.4, a)

    assert_balances_consistent(client, auth_headers, 379.6)


def test_expense_with_automatic_withdrawal(client, auth_headers):
    """自動提領會多寫一筆轉帳，轉帳不能改變總額。"""
    a = _wallet(client, auth_headers, "甲")
    _income(client, auth_headers, 5000, "bank", a)
    _expense(client, auth_headers, 320, a, confirm_withdrawal=True)

    assert_balances_consistent(client, auth_headers, 4680)


def test_manual_transfer_does_not_change_total(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    _income(client, auth_headers, 3000, "bank", a)
    _post(
        client,
        auth_headers,
        f"{ACCOUNTING}/records/transfer",
        {
            "wallet_id": a,
            "from_location": "bank",
            "to_location": "cash",
            "amount": 1200,
            "date": _today(),
        },
    )

    assert_balances_consistent(client, auth_headers, 3000)


def test_restricted_funds_excluded_until_unlocked(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    created = _income(client, auth_headers, 800, "bank", a, restricted_amount=3000)
    assert_balances_consistent(client, auth_headers, 800)

    _post(
        client,
        auth_headers,
        f"{ACCOUNTING}/records/{created['restricted_id']}/unlock",
        {"date": _today()},
    )
    # 解鎖：受限款轉為收入，同時產生同額支出，可用餘額不變
    assert_balances_consistent(client, auth_headers, 800)

    # 刪掉解鎖出來的收入，連帶的支出要一起消失
    res = client.delete(
        f"{ACCOUNTING}/records/{created['restricted_id']}", headers=auth_headers
    )
    assert res.status_code == 200, res.get_json()
    assert_balances_consistent(client, auth_headers, 800)


def test_edit_amount_location_and_wallet(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    b = _wallet(client, auth_headers, "乙")
    rid = _income(client, auth_headers, 1000, "bank", a)["id"]

    for change in ({"amount": 1500}, {"location": "cash"}, {"wallet_id": b}):
        res = client.put(
            f"{ACCOUNTING}/records/{rid}", json=change, headers=auth_headers
        )
        assert res.status_code == 200, (change, res.get_json())
        assert_balances_consistent(client, auth_headers, 1500)


def _archive(client, headers, wallet_id):
    res = client.delete(f"/admin/api/wallets/{wallet_id}", headers=headers)
    assert res.status_code == 200, res.get_json()


def _entries(client, headers, wallet_id):
    """回傳兩個錢包端點裡屬於這個錢包的項目（不在清單中則為 None）。"""
    balances = _get(client, headers, "/admin/api/wallets/balances")
    summary = _get(client, headers, "/admin/api/wallets/location-summary")
    return (
        next((w for w in balances if w["wallet_id"] == wallet_id), None),
        next((w for w in summary["wallets"] if w["wallet_id"] == wallet_id), None),
    )


def test_archived_wallet_with_money_still_counts(client, auth_headers):
    """封存不會讓錢消失：概覽有算，兩個錢包端點也要列出來。"""
    a = _wallet(client, auth_headers, "甲")
    _income(client, auth_headers, 1000, "bank", a)
    _archive(client, auth_headers, a)

    assert_balances_consistent(client, auth_headers, 1000)
    balance, location = _entries(client, auth_headers, a)
    assert balance["archived"] is True
    assert location["archived"] is True


def test_archived_empty_wallet_is_hidden(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    _income(client, auth_headers, 0.1, "cash", a)
    _income(client, auth_headers, 0.2, "cash", a)
    _expense(client, auth_headers, 0.3, a)  # 餘額殘留 5.6e-17，空錢包不能因此冒出來
    _archive(client, auth_headers, a)

    assert_balances_consistent(client, auth_headers, 0)
    assert _entries(client, auth_headers, a) == (None, None)


def test_archived_wallet_zero_total_but_locations_not_zero(client, auth_headers):
    """總額為零但銀行 −、現金 +：位置總計要靠它才正確，位置端點必須列出。"""
    a = _wallet(client, auth_headers, "甲")
    _post(
        client,
        auth_headers,
        f"{ACCOUNTING}/records/transfer",
        {
            "wallet_id": a,
            "from_location": "bank",
            "to_location": "cash",
            "amount": 500,
            "date": _today(),
            "confirm_negative": True,
        },
    )
    _archive(client, auth_headers, a)

    summary = _get(client, auth_headers, "/admin/api/wallets/location-summary")
    assert summary["location_totals"] == {"bank": -500, "cash": 500}
    _, location = _entries(client, auth_headers, a)
    assert location["archived"] is True


def test_active_wallets_are_marked_not_archived(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    balance, location = _entries(client, auth_headers, a)

    assert balance["archived"] is False
    assert location["archived"] is False


def test_delete_records(client, auth_headers):
    a = _wallet(client, auth_headers, "甲")
    income_id = _income(client, auth_headers, 5000, "bank", a)["id"]
    expense_id = _expense(client, auth_headers, 700, a, confirm_withdrawal=True)["id"]
    assert_balances_consistent(client, auth_headers, 4300)

    res = client.delete(f"{ACCOUNTING}/records/{expense_id}", headers=auth_headers)
    assert res.status_code == 200, res.get_json()
    assert_balances_consistent(client, auth_headers, 5000)

    res = client.delete(f"{ACCOUNTING}/records/{income_id}", headers=auth_headers)
    assert res.status_code == 200, res.get_json()
    assert_balances_consistent(client, auth_headers, 0)
