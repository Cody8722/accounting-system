import logging
import os

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_compress import Compress
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

import db
from extensions import limiter
from routes import register_blueprints

# 載入環境變數
load_dotenv()

# 設定 logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# 設定最大請求大小 (16MB)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

# ==================== gzip 壓縮 ====================
app.config["COMPRESS_MIMETYPES"] = [
    "application/json",
    "text/html",
    "text/css",
    "application/javascript",
]
app.config["COMPRESS_LEVEL"] = 6
app.config["COMPRESS_MIN_SIZE"] = 500
Compress(app)

# CORS 設定
FRONTEND_URLS = os.getenv("FRONTEND_URLS", "http://localhost:8080").split(",")
FRONTEND_URLS = [url.strip() for url in FRONTEND_URLS if url.strip()]
CORS(
    app,
    origins=FRONTEND_URLS,
    supports_credentials=True,
    allow_headers=["Content-Type", "Authorization"],
    methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    # 讓前端 JS 讀得到匯出檔名（routes/io.py 的 CSV/Excel/JSON 匯出用 Content-Disposition
    # 帶檔名）；統一在全域設定，routes/io.py 不再各自手寫 CORS 標頭（那樣繞過了下面
    # always_send=False 的 origin 驗證，等於每個匯出端點各自對任意 Origin 開放）。
    expose_headers=["Content-Disposition"],
    # flask-cors 預設 always_send=True：Origin header 缺席時仍會把 FRONTEND_URLS
    # 全部塞進 Access-Control-Allow-Origin（見 flask_cors/core.py get_cors_origins），
    # 等於把清單裡任一舊網址當成 fallback 送出。關閉後，沒有 Origin 或 Origin
    # 不在清單內時單純不加 CORS 標頭，不再有「意外 fallback 到某個舊網址」的情況。
    always_send=False,
)

# 綁定 limiter 至 app（Application Factory 模式）
limiter.init_app(app)


# 安全 headers
@app.after_request
def add_security_headers(response):
    """添加安全相關的 HTTP headers"""
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Strict-Transport-Security"] = (
        "max-age=31536000; includeSubDomains"
    )
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
        "font-src 'self' https://cdnjs.cloudflare.com https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self' http://localhost:5001;"
    )
    return response


@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "找不到資源"}), 404


@app.errorhandler(405)
def method_not_allowed(e):
    return jsonify({"error": "不允許的請求方法"}), 405


# HTTP 例外（壞 JSON 的 400、413 檔案過大、429 限速…）要保留自己的狀態碼，
# 不能被下面的「未預期錯誤」處理器一律變成 500。
_HTTP_ERROR_MESSAGES = {
    400: "請求格式錯誤",
    413: "上傳內容過大",
    415: "不支援的內容類型",
    429: "請求過於頻繁，請稍後再試",
}


@app.errorhandler(HTTPException)
def handle_http_exception(e):
    code = e.code or 500
    message = _HTTP_ERROR_MESSAGES.get(code, e.name)
    return jsonify({"error": message}), code


@app.errorhandler(Exception)
def handle_unexpected_error(e):
    logger.error(f"未預期錯誤: {type(e).__name__}: {e}")
    return jsonify({"error": "伺服器內部錯誤"}), 500


# ── CSRF 防護 ────────────────────────────────────────────────────────────────
@app.before_request
def check_csrf():
    if os.getenv("TESTING", "false").lower() == "true":
        return
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        public_paths = {
            "/api/auth/login",
            "/api/auth/restore-account",
            "/api/auth/migration-code",
            "/api/auth/validate-password",
            "/api/auth/register",
            "/api/auth/forgot-password",
            "/api/auth/reset-password",
        }
        if request.path in public_paths:
            return
        has_auth = bool(request.headers.get("Authorization"))
        has_xhr = bool(request.headers.get("X-Requested-With"))
        if not has_auth and not has_xhr:
            logger.warning(f"CSRF check failed: {request.method} {request.path}")
            return jsonify({"error": "無效請求"}), 403


# ==================== 健康檢查端點 ====================


@app.route("/", methods=["GET"])
@app.route("/health", methods=["GET"])
@limiter.exempt  # 健康檢查端點豁免全域限速：監控系統（Uptime Kuma）每分鐘輪詢，不應被限速誤判為錯誤
def health_check():
    """輕量級健康檢查端點（無需認證）"""
    return jsonify({"status": "healthy", "service": "accounting-system"}), 200


# MongoDB 初始化（必須在模組載入時執行，讓 mongomock 能攔截 MongoClient）
db.init_db()

# 註冊 Blueprints（limiter.init_app 已完成後才呼叫）
register_blueprints(app)

# 一次性資料遷移
from routes.debts import migrate_group_debts  # noqa: E402

migrate_group_debts()

# 自助刪除帳號後的垃圾桶：保留期滿的帳號由後端背景執行緒定期自動清除（不需外部排程）。
# 測試環境（TESTING=true）不啟動，避免測試中背景執行緒動到資料。
if os.getenv("TESTING", "false").lower() != "true":
    import account_trash  # noqa: E402

    account_trash.start_auto_purge()


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5001))
    debug_mode = os.getenv("DEBUG", "False").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug_mode)
