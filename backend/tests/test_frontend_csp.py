"""前端 CSP 的檢查：script-src 不收 'unsafe-inline'，頁面與程式也不能再出現行內程式碼。

CSP 拿掉 'unsafe-inline' 之後，任何行內 <script> 或 onclick= 這類屬性都會被瀏覽器
擋掉、功能直接壞掉；E2E 用本機靜態伺服器跑、沒有 CSP 標頭，抓不到，所以在這裡擋。
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend" / "v2"

# 行內事件屬性：onclick=、onload=…（字首要是空白或引號，才不會誤抓 data-on-x= 之類）
_INLINE_HANDLER = re.compile(r"""[\s"'<]on[a-z]+\s*=\s*["'{]""", re.I)
_SCRIPT_TAG = re.compile(r"<script\b([^>]*)>", re.I)


def _csp(conf):
    text = (ROOT / conf).read_text(encoding="utf-8")
    match = re.search(r'add_header Content-Security-Policy "([^"]+)"', text)
    assert match, f"{conf} 找不到 CSP"
    return dict(
        (part.split()[0], part.split()[1:])
        for part in (p.strip() for p in match.group(1).split(";"))
        if part
    )


@pytest.mark.parametrize("conf", ["nginx.conf", "nginx.test.conf"])
def test_script_src_has_no_unsafe_inline(conf):
    script_src = _csp(conf)["script-src"]
    assert "'unsafe-inline'" not in script_src
    assert "'unsafe-eval'" not in script_src


def test_index_html_has_no_inline_script():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    tags = _SCRIPT_TAG.findall(html)
    assert tags, "index.html 應該至少載入一個 script"
    for attrs in tags:
        assert "src=" in attrs, f"行內 <script{attrs}> 會被 CSP 擋掉，請搬到檔案"


def _app_sources():
    yield FRONTEND / "index.html"
    yield from sorted((FRONTEND / "js").glob("*.js"))


@pytest.mark.parametrize("path", list(_app_sources()), ids=lambda p: p.name)
def test_no_inline_event_handlers(path):
    text = path.read_text(encoding="utf-8")
    hits = [m.group(0).strip() for m in _INLINE_HANDLER.finditer(text)]
    assert not hits, f"{path.name} 有行內事件屬性 {hits}，請改用 addEventListener"


def test_inline_handler_pattern_catches_real_cases():
    # 確認上面的檢查真的抓得到，不是永遠通過
    assert _INLINE_HANDLER.search('<img src="a" onload="x()">')
    assert _INLINE_HANDLER.search("`<button onclick='go()'>`")
    assert not _INLINE_HANDLER.search("el.addEventListener('click', fn)")
    assert not _INLINE_HANDLER.search("const onclick = 1;")
