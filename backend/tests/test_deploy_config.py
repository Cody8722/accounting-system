"""部署設定的檢查：測試版前端的代理只能指向測試版後端。

NAS 上正式版與測試版的前端、後端都接在同一個外部網路 edge，那個網路上叫
`backend` 的是正式版後端。測試版前端如果代理到 `backend`，/admin/api/
的請求(可能帶管理密碼)會送到正式版。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def _directives(name):
    """去掉註解與空行，只留實際生效的設定。"""
    lines = (line.rstrip() for line in _read(name).splitlines())
    return [line for line in lines if line.strip() and not line.strip().startswith("#")]


def _mounted_nginx_conf(compose):
    return re.findall(
        r"^\s*- \./(\S+):/etc/nginx/conf\.d/default\.conf:ro", _read(compose), re.M
    )


def _proxy_targets(name):
    return [
        line.split()[1].rstrip(";")
        for line in _directives(name)
        if line.strip().startswith("proxy_pass ")
    ]


def test_test_frontend_mounts_its_own_nginx_config():
    assert _mounted_nginx_conf("docker-compose.test.yml") == ["nginx.test.conf"]
    assert _mounted_nginx_conf("docker-compose.yml") == ["nginx.conf"]


def test_test_frontend_only_proxies_to_the_test_backend():
    assert _proxy_targets("nginx.test.conf") == ["http://backend-test:8080"]
    assert re.search(r"^  backend-test:$", _read("docker-compose.test.yml"), re.M)


def test_production_proxy_target_is_unchanged():
    assert _proxy_targets("nginx.conf") == ["http://backend:8080"]


def test_two_nginx_configs_differ_only_in_the_proxy_target():
    # 兩份是分開的檔案，改了其中一份的安全標頭或逾時設定，另一份也要跟著改
    expected = [
        line.replace("http://backend:8080", "http://backend-test:8080")
        for line in _directives("nginx.conf")
    ]
    assert _directives("nginx.test.conf") == expected


def test_test_backend_cannot_send_mail():
    # 測試庫會放從正式庫複製來的真實帳號，測試版寄得出信就可能寄給本人。
    # 空的環境變數會蓋過 backend/.env 裡的值(load_dotenv 預設不覆寫已存在的變數)。
    environment = re.findall(
        r"^\s*- (SMTP_USERNAME|SMTP_PASSWORD)=(.*)$",
        _read("docker-compose.test.yml"),
        re.M,
    )
    assert sorted(environment) == [("SMTP_PASSWORD", ""), ("SMTP_USERNAME", "")]


def test_production_compose_does_not_blank_mail_settings():
    assert "SMTP_USERNAME=\n" not in _read("docker-compose.yml").replace("\r\n", "\n")
