"""Android 殼的權限宣告檢查。

「記帳時記錄位置」在網頁端用 navigator.geolocation，瀏覽器裡不需要額外設定；
但在 APK 裡，manifest 沒宣告定位權限時 Android 會直接拒絕、連詢問視窗都不跳，
手機設定裡也沒有地方可以打開。E2E 在瀏覽器跑，抓不到，所以在這裡擋。
"""

import re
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


def test_target_sdk_37_requires_local_network_permission():
    """目標 37 以上的 App 在 Android 17 連區網要有 ACCESS_LOCAL_NETWORK，否則「在家直連」連不到。"""
    android = ROOT / "mobile" / "android"
    app_gradle = (android / "app" / "build.gradle").read_text("utf-8")
    # app 沒引用這個變數的話，實際的 targetSdk 會跟著 compileSdk 走，下面檢查的數字就不算數
    assert re.search(
        r"^\s*targetSdkVersion\s+rootProject\.ext\.targetSdkVersion",
        app_gradle,
        re.M,
    )
    gradle = (android / "variables.gradle").read_text("utf-8")
    target = int(re.search(r"^\s*targetSdkVersion\s*=\s*(\d+)", gradle, re.M).group(1))
    declared = "android.permission.ACCESS_LOCAL_NETWORK" in MANIFEST.read_text("utf-8")
    assert target <= 36 or declared
