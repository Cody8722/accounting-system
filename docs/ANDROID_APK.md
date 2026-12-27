# Android App（套殼 APK）

`mobile/` 是 Capacitor 做的 Android 殼：App 打開後直接載入 NAS 上的網頁（`server.url`），
所以**網頁更新部署到 NAS 就生效，不用換 APK**。只有 `mobile/` 裡的原生部分變動，才需要重新安裝。

| | 正式版 | 測試版 |
|---|---|---|
| 載入 | `https://ubuntu-server.tail886591.ts.net/` | `https://test.tail886591.ts.net/` |
| App 名稱 | 記帳 | 記帳（測試） |
| applicationId | `io.github.cody8722.accounting` | `io.github.cody8722.accounting.test`（可和正式版並存） |
| 誰建 | 發布 GitHub Release 時，CI 建好附在 Release | 推送 develop／release、PR、手動觸發時，CI 建好放在 Actions 的 artifact |

限制：手機要連上 Tailscale，或在家設定好「在家直連」，才能第一次打開；連過之後 Service Worker 有快取，沒網路也能開（離線模式）。

## 網頁在 App 裡的差異

- 匯出報表：WebView 不處理下載，改成存到 App 內，再開手機的分享選單（存到雲端硬碟、傳給 LINE…）。程式在 `frontend/v2/js/native.js`，瀏覽器裡照舊直接下載。
- 記帳時記錄位置：打開開關時，Android 會詢問定位權限。權限要在 `AndroidManifest.xml` 宣告，沒宣告會直接被拒絕、不會詢問。
- 其餘功能與瀏覽器相同。CSP 不影響 Capacitor 注入的原生橋接（用 WebView 的 document-start script，不是行內 `<script>`）。

## 返回鍵

殼（`MainActivity.java`）收到返回鍵時先問網頁（`frontend/v2/js/back.js` 的 `window.__appBack()`）：有視窗就關最上面那個，在其他分頁就回帳本，鎖定模式連按兩次解鎖；都沒有才把 App 退到背景。退到背景不會結束 App，回來還在原畫面。網頁沒有 `__appBack`（舊版前端、錯誤頁）時一律退到背景。

## 在家直連（在家不用開 Tailscale）

在 App 填一次伺服器在家裡的區網 IP，之後自動選路：在家走區網，出門走 Tailscale。
設定位置：「我的 → 在家直連」，或連不上時的錯誤頁。IP 只存在該手機，不進 repo、也不在 APK 裡。

- **前提**：伺服器的 443 埠在區網連得到，而且用的是 `*.ts.net` 的有效憑證（正式站的 `accounting-proxy` 就是）。測試站只在 tailnet 裡，區網連不到，所以測試版 App 只能測設定畫面和走 Tailscale 的情況。
- **IP 要固定**：請在路由器把伺服器設成固定 IP（DHCP 保留）；IP 變了就到 App 改。
- **做法**：`HomeProxy.java` 在 App 內聽 `127.0.0.1`，用 WebView 的 `ProxyController` 只把記帳網域交給它轉送。網址不變、TLS 仍是端到端，所以登入狀態、離線資料、Service Worker 都沿用。走區網前先驗證對方的憑證，在別人家遇到同一個內網 IP 會自動改走 Tailscale。
- 切換 Wi-Fi 或開關 VPN 時會關掉舊連線重新選路。家裡連不到時 60 秒內不重試（換網路會立刻重試）。
- 需要夠新的 Android System WebView（支援 `PROXY_OVERRIDE_REVERSE_BYPASS`）；太舊會提示更新。
- 只有 App 有這個功能，手機瀏覽器仍要開 Tailscale。

## 第一次設定：簽章金鑰（只做一次，要自己保管）

APK 必須用同一把金鑰簽章才能「更新」；**金鑰遺失就只能解除安裝重裝，手機上還沒同步的離線資料會丟失**。金鑰不進 repo，只放 GitHub Secrets，並請另外備份（例如密碼管理器）。

1. 產生金鑰（需要 JDK 的 `keytool`；密碼自己設、不要貼給任何人）：
   ```bash
   keytool -genkeypair -v -keystore accounting-release.keystore -alias accounting \
     -keyalg RSA -keysize 4096 -validity 36500
   ```
2. 轉成 base64（貼到 Secrets 用）：
   - macOS／Linux：`base64 -w0 accounting-release.keystore > keystore.b64`（macOS 用 `base64 -i accounting-release.keystore -o keystore.b64`）
   - Windows PowerShell：`[Convert]::ToBase64String([IO.File]::ReadAllBytes("accounting-release.keystore")) | Set-Content keystore.b64`
3. 到 GitHub repo → Settings → Secrets and variables → Actions → New repository secret，新增四個：
   | 名稱 | 內容 |
   |---|---|
   | `ANDROID_KEYSTORE_BASE64` | `keystore.b64` 的內容 |
   | `ANDROID_KEYSTORE_PASSWORD` | 金鑰庫密碼 |
   | `ANDROID_KEY_ALIAS` | `accounting`（上面 `-alias` 的值） |
   | `ANDROID_KEY_PASSWORD` | 金鑰密碼（沒另外設就和金鑰庫密碼相同） |
4. 刪掉 `keystore.b64`，把 `accounting-release.keystore` 和密碼備份到安全的地方。

沒設 Secrets 時 CI 仍會建 **debug** 版（每次簽章不同，更新前要先解除安裝），不會附到 Release。

## 安裝與更新（Obtainium）

1. 手機安裝 [Obtainium](https://github.com/ImranR98/Obtainium)。
2. 新增 App，來源填 `https://github.com/Cody8722/accounting-system`，它會追蹤 Releases 裡的 `.apk`。
3. 有新 Release 時 Obtainium 會通知；每次安裝仍需手動確認（Android 的規定）。

測試版：到 GitHub → Actions → Android APK → 某次執行 → Artifacts 下載 `apk-test-…`，解壓後安裝。

預覽版：手動觸發 Android APK 時選 `preview`，會載入**正式站**但裝成「記帳（測試）」，不影響正式版 App。用來在發版前測原生功能（例如在家直連）；裡面看到的是正式資料。

## 本機開發（需要 Android Studio）

```bash
npm ci --prefix mobile
node mobile/scripts/configure.mjs test     # 或 prod；會改寫 capacitor.config.json 與 www/
(cd mobile && npx cap sync android)        # Capacitor 9 需要 Node 24 以上
(cd mobile && npx cap open android)        # 用 Android Studio 開啟、接手機執行
```

`capacitor.config.json` 與 `www/` 由 `configure.mjs` 產生，repo 裡提交的是正式版；改了測試版設定記得別提交。
圖示與啟動畫面由 `frontend/v2/icon-512.png` 產生（mipmap／splash PNG）。
