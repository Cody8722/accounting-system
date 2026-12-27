"""Android 殼的權限宣告檢查。

「記帳時記錄位置」在網頁端用 navigator.geolocation，瀏覽器裡不需要額外設定；
但在 APK 裡，manifest 沒宣告定位權限時 Android 會直接拒絕、連詢問視窗都不跳，
手機設定裡也沒有地方可以打開。E2E 在瀏覽器跑，抓不到，所以在這裡擋。
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "mobile" / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
_NAME = "{http://schemas.android.com/apk/res/android}name"


@pytest.mark.parametrize(
    "permission",
    [
        "INTERNET",
        "ACCESS_NETWORK_STATE",
        # Capacitor 收到網頁的定位要求時，會同時要這兩個；使用者可只給大概位置
        "ACCESS_COARSE_LOCATION",
        "ACCESS_FINE_LOCATION",
    ],
)
def test_manifest_declares_permission(permission):
    root = ET.parse(MANIFEST).getroot()
    declared = {node.get(_NAME) for node in root.iter("uses-permission")}
    assert f"android.permission.{permission}" in declared
