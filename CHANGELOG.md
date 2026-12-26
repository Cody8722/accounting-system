# Changelog

本專案遵循[語義化版本](https://semver.org/lang/zh-TW/)規範。

## [Unreleased]

---

## [1.10.1] - 2026-12-26

### 🐛 Fixed

- **在明細改「借出／借入」的金額，欠款金額會一起改**：以前只改到記帳記錄，欠款停在原金額，淨資產從此偏掉，還清也補不回來。結清狀態會跟著重算，手動標記結清的不動（#125）

### 🔄 Changed

- 在明細改「借出／借入」的金額時，以下兩種情況以前會成功，現在會被擋下並說明原因：改得比已還（已收）的少；多人分帳的欠款（無法判斷差額算給誰）。備註等其他欄位照常可改（#125）

### 部署

- **後端要重建**。前端程式和 1.10.0 相同（1.32.0），`nginx.conf` 和 NAS 外層 proxy 都沒有改，不需要搬資料。
- 還沒部署 1.10.0 的話，前端和後端一起更新即可，1.10.0 的部署說明仍適用。
- App 殼沒有改，已經裝 1.10.0 的不急著更新。
- 之前已經對不上的欠款不會自動修正：更新後到明細把那筆「借出／借入」改成正確金額。金額本來就對的，先改成別的數字存一次，再改回來。

---

## [1.10.0] - 2026-12-25

### ✨ Added

- **App 在家直連**：在 Android App 的「我的 → 在家直連」填一次伺服器在家裡的 IP，在家就能直接走區網，不用開 Tailscale；出門自動改走 Tailscale。連不上時的錯誤頁也能填。網址不變，登入狀態和離線資料都沿用；走區網前會先驗證伺服器憑證，在別人家遇到同一個內網 IP 不會連錯。IP 只存在手機上，沒填就不啟用。只有 App 有這個功能，瀏覽器不變（#123，前端 1.32.0）
- Android APK 可以手動建「預覽版」：載入正式站，但裝成「記帳（測試）」，不影響正式版 App（#123）

### 部署

- **前端要更新**：從 1.31.0 升到 1.32.0，使用者會看到「已更新」提示。後端、`nginx.conf` 和 NAS 外層 proxy 都沒有改。
- **App 要更新**：這次殼有改，要安裝這個 Release 附的 APK（Obtainium 會通知）。請直接更新，不要解除安裝，否則登入狀態和還沒同步的離線記帳會消失。
- 前端部署和 App 更新都完成後，「我的」才會出現「在家直連」。
- 建議在路由器把伺服器設成固定 IP；IP 變了要到 App 改。伺服器的 443 埠要在區網連得到。
- 不需要搬資料。

---

## [1.9.0] - 2026-12-22

### ✨ Added

- **遷移代碼**：刪除帳號時，登入畫面會給一組只能用一次的代碼；在另一個帳號的「我的 → 帳戶管理 → 用遷移代碼搬入資料」輸入，就能把舊帳號的記錄、錢包、預算、定期、欠款和照片合併進來。代碼弄丟時，可以用舊帳號的 Email＋密碼重新產生，舊代碼立刻失效。搬過之後，原主人在保留期內仍可還原舊帳號。資料庫只存代碼的雜湊。新端點 `POST /api/auth/migration-code`、`POST /api/user/migrate-in`；`POST /api/user/delete-account` 的回應多了 `migration_code`（#121，前端 1.31.0）
- **匯出可以自訂起訖日期**：CSV、Excel、備份、備份＋照片都適用。只匯出某段日期的備份，會連帶放進配對到範圍外的另一半記錄，以及完整的錢包、欠款、定期、預算、分類設定；這種部分備份只能用「合併」匯入，不能整批還原（#120，前端 1.30.0）
- **統計頁新增「銀行／現金」卡**：顯示目前銀行和現金各有多少、各錢包明細，以及本月收支各從哪裡進出；手機版鎖定模式只算鎖定的錢包。`GET /admin/api/accounting/stats` 的回應多了 `location_stats`（#119，前端 1.29.0）
- 轉帳、解鎖端點支援選填的 `client_id`，重送時不會重複建立（#115）

### 🔄 Changed

- **⚠️ Breaking Change（API）**：以下請求以前會成功，現在會被拒絕
  - 直接刪除「現金不足，自動提領」的轉帳：回 400，請改刪那筆支出，提領會一起刪除（#115）
  - 還款超過剩餘金額：回 400，並提示最多可還（收）多少（#112）
  - 有受限資金、解鎖配對，或由欠款產生的記錄：不能再改類型，回 400（#116、#117）
  - 編輯支出後現金不夠：和新增時一樣回 409，確認提領後才會儲存（#116，前端 1.28.0）
  - 錢包同名（忽略大小寫和頭尾空白，含已封存）：回 409；每個帳號最多 50 個錢包，超過回 400。原本就同名的舊錢包不受影響（#114）
- **編輯記錄會連動配對的記錄**：支出改小或改成收入時，自動提領跟著縮小或刪除；解鎖後的收入和解鎖支出，金額、錢包會同步，日期各自獨立（#116）
- **還款記錄會連動欠款**：在明細刪除還款記錄時，欠款的已付金額會退回，必要時變回未結清；改金額、日期也會同步到欠款（#117）
- 金額一律四捨五入到分；不到 0.005 的金額視為無效（#113）

### 🐛 Fixed

- **明細當月超過 200 筆時，後面的記錄不顯示、合計少算**：現在會自動抓完整個月；同一天的記錄翻頁時也不會重複或漏掉（#118，前端 1.28.1）
- **同時送出兩筆還款會少算一筆**：改成原子累加（#112）
- 編輯欠款成員後，已付總額和結清狀態沒有重算（#112）
- 離線重送需要提領的支出時，可能留下多餘的提領（#115、#116）

### 部署

- **後端要重建並重啟**。這一版沒有新增套件，也沒有新的環境變數。
- **前端要更新**：從 1.27.1 升到 1.31.0，使用者會看到「已更新」提示。`nginx.conf` 和 NAS 外層 proxy 這一版都不用改。
- **Android App**：殼沒有改，網頁部署後 App 就會是新版；發布這個 Release 時，CI 一樣會附上正式版 APK。
- 不需要搬資料。正式環境目前如果還是 v1.4.0，要連同 v1.5.0 到 v1.8.0 的內容一起部署，v1.8.0 的 nginx 和外層 proxy 改動也要做。

---

## [1.8.0] - 2026-12-16

### ✨ Added

- **Android App**：新增 `mobile/`（Capacitor 9 的殼專案），App 會直接載入 NAS 上的網頁，網頁更新部署後就生效，不用換 APK。發布 GitHub Release 時，CI 會自動建出簽章過的正式版 APK 並附在 Release 上，可以用 Obtainium 追蹤更新；平常建的測試版放在 Actions 的 artifact，會另外裝成「記帳（測試）」，可以和正式版同時存在。在 App 裡匯出報表時，改用手機的分享選單儲存。說明文件：`docs/ANDROID_APK.md`（#108，前端 1.27.0）
- **備份可以連照片一起**：「匯出報表」多了「備份＋照片」選項，會下載 .zip；「匯入備份」可以直接還原 .zip，結果摘要會列出照片還原了幾張、缺了幾張。只有匯入 zip 這條路放寬到 512MB，其他 API 維持 16MB（#106，前端 1.26.0）

### 🔄 Changed

- **安全性加強**：前端 CSP 的 `script-src` 拿掉 `'unsafe-inline'`，頁面不再允許行內程式碼；原本的行內 script 搬到 `js/head.js`（#107，前端 1.26.1）
- 後端最低需求改為 Flask 3.1（#106）

### 🐛 Fixed

- **有網路但連不到伺服器時（例如 Tailscale 沒開），記一筆會直接失敗**：現在會改存成待同步，並且在回到 App 時、以及有待同步項目時每 30 秒自動補送。萬一請求其實已經送到伺服器，補送時會依 `client_id` 去重，不會多一筆。App 裡也能正確判斷是否離線（#109，前端 1.27.1）
- 測試：移除在 mongomock 上偶爾失敗的並發解鎖測試，改由真 MongoDB 的測試涵蓋；程式本身沒有問題（#110）

### 部署

- **後端要重建**：新增 zip 備份功能，且要求 Flask 3.1。
- **前端容器要重建**：`nginx.conf` 有改（CSP；`/admin/api/` 上傳上限 512m、讀寫逾時 300 秒）。前端從 1.25.0 升到 1.27.1，使用者會看到「已更新」提示。
- **NAS 最外層的 proxy 要改**：比照 `nginx-https.conf`，`/admin/api/accounting/import` 放寬到 512m、關閉 request buffering、逾時 300 秒，其他路徑維持 16m。測試站的 `acct-test-proxy` 已經這樣改好了。
- **Android App**：發布這個 Release 時，CI 會自動建正式版 APK 附上去。正式站部署到這一版之後，App 的匯出分享才會生效。
- 不需要搬資料。正式環境目前如果還是 v1.4.0，要連同 v1.5.0 到 v1.7.0 的內容一起部署。

---

## [1.7.0] - 2026-12-13

### ✨ Added

- **欠款畫面**：「我的 → 欠款」可記「我欠別人／別人欠我」，含多人分帳、還款／收款、結清、刪除。新增時可勾「同時記一筆」，借出、借入會記到指定的錢包和銀行／現金；還款可選錢包、銀行／現金、分類，從現金付但現金不夠時會被擋下並說明原因。手機帳本餘額條多一格「可用」（錢包總額扣掉待還），「待還／待收」可點進欠款畫面。後端欠款建立、還款 API 新增選填欄位（`record_flow`、`wallet_id`、`location`、`category`），舊的呼叫方式不受影響（#101，前端 1.23.0）
- **記帳存完整時間與時區**：新記錄多存 `occurred_at`（UTC）和 `tz_offset_min`，`date` 照舊。時間格式不對或不合理時，改用伺服器時間，記帳不會失敗。舊記錄不搬遷（#99，前端 1.22.3）
- **記帳時記錄位置**：「我的」新增開關，預設關閉；打開後儲存時順便抓座標，存在 `records.geo`（`location` 仍是銀行／現金）。只存座標，不轉地名；抓座標不會讓儲存變慢（#102）
- **照片 EXIF**：上傳前先讀出拍攝時間、相機，跟照片一起存；照片有座標時，改用照片上的座標。照片是之前某天拍的，記帳日期會自動改成拍攝日並跳提示。不用新套件，EXIF 讀不到也照常上傳（#102，前端 1.24.0）
- **完整備份與還原（格式 2.0）**：JSON 匯出改為完整備份，含記錄、錢包、欠款、定期、預算、自訂分類，以及時間、座標、EXIF 等新欄位。匯入可選「合併」（重複的跳過）或「整批還原」（先刪除目前資料再匯入，送出前會再確認一次）。整份檔案先驗證，有錯就不動任何資料；記錄之間、記錄和錢包／欠款的關聯會跟著新 ID 一起改寫（#104）
- **「我的 → 匯入備份」畫面**：選檔、選模式，完成後分別列出各類資料新增、重複、無效幾筆（#105，前端 1.25.0）

### 🔄 Changed

- **記一筆隱藏「掃描電子發票」入口**：電腦版的記一筆從兩欄改成單欄；發票相關程式保留，之後要恢復只需打開一個開關（#100，前端 1.22.4）
- `data-version` 的版本簽章納入欠款資料：升級後所有使用者的簽章會變一次，前端會重新抓一次資料（#101）
- `GET /export?format=json` 的格式從 1.0 改為 2.0；匯入仍接受 1.0 舊檔（只能合併），回應多了 `mode`、`details` 欄位，原有欄位不變（#104）

### 🐛 Fixed

- **借出再收回後淨值少一筆本金**：借出和收回都會記成帳本記錄（#101）
- `debts.js` 補進離線預先快取清單（#102）

### 部署

- 後端要重新建置並重啟（新的時間、`geo`、EXIF 欄位、欠款 API，以及備份 2.0）；前端從 1.22.2 升到 1.25.0，使用者會看到「已更新」提示。不需要搬資料，舊記錄沒有新欄位也能照常使用。
- 「記錄位置」要在 HTTPS 下才能用（Tailscale 網域本來就是 HTTPS）。
- 備份還不含照片檔：整批還原到同一個帳號時，伺服器上還在的照片會保留；還原到別的帳號時照片不帶過去。照片打包會在之後的版本處理。

---

## [1.6.0] - 2026-12-06

### ✨ Added

- **封存帳戶的記錄標示「已封存」**：明細列表每筆封存帳戶的記錄都有「已封存」標記；點開編輯時，視窗最上方先顯示紅色橫幅說明原因與解法，並鎖住欄位、儲存與刪除，不用等按下去才被拒絕（#97，前端 1.22.2）

### 🐛 Fixed

- **註冊時密碼強度檢查在正式環境被擋**：`/api/auth/validate-password` 沒放進 CSRF 公開名單，比照登入／註冊放行；新增 `TESTING=false` 的回歸測試（#96）
- 對封存帳戶的記錄做新增、修改、刪除時，錯誤訊息改為說明「記錄唯讀、請先取消封存」（#96）
- 「我的」選單的定期項目筆數，新增或刪除後會即時更新（#96）
- 測試：離線登出的 E2E 改為等 Service Worker 接管後再斷網，避免高負載時偶發失敗（#96）

### 部署

- 後端需重新建置並重啟（CSRF 公開名單、錯誤訊息）；前端 1.22.0 → 1.22.2，使用者會看到「已更新」提示。無資料搬遷。
- 正式環境目前若仍是 v1.4.0，需連同 v1.5.0、v1.5.1 的內容一起部署。

---

## [1.5.1] - 2026-12-06

### 🐛 Fixed

- **自助刪除的帳號無法還原**：在登入畫面選「還原」會顯示「無效請求」。`/api/auth/restore-account` 沒放進 CSRF 檢查的公開名單，前端又沒帶授權標頭，所以正式環境（非 `TESTING`）一律回 403；v1.4.0 起就有。現比照登入放行（同為 Email＋密碼驗證，已有限速與登入失敗鎖定）。新增在 `TESTING=false` 下驗證的測試，避免同類問題再被測試環境略過（#93）
- 測試：E2E 的 App 路徑改讀 `APP_PATH`，不再寫死 `/v2/`，可對 App 部署在根路徑的測試站跑完整測試（#94）

### 部署

- 後端需重新建置並重啟；前端沒有變更（仍是 1.22.0），不會跳「已更新」提示。無資料搬遷。

---

## [1.5.0] - 2026-12-04

### ✨ Added

- **定期項目可指定錢包與位置**：新增表單可選扣款（或入帳）的錢包與銀行／現金，清單顯示目標；記一筆勾「定期」時帶上錢包（#87）
- **封存但仍有餘額的錢包會列出**：帳本餘額摘要標示「（已封存）」，錢包管理面板顯示餘額並註明總計包含它；`/wallets/balances`、`/wallets/location-summary` 每個項目新增 `archived` 欄位（#86）
- **測試把關**：三種餘額（銀行＋現金、錢包、概覽）一致的不變量測試、真 MongoDB 並發測試、`routes/` 覆蓋率門檻；移除所有因取不到 token 而默默跳過的測試與允許 500 的斷言（#82、#85）

### 🐛 Fixed

- **受限資金解鎖連點或並發會重複解鎖**：改為原子操作；刪除已解鎖的收入時一併刪除解鎖產生的支出（#82）
- **套用定期項目後銀行／現金沒有扣款**：套用產生的記錄原本沒有錢包與位置（#87）
- **封存有餘額的錢包後三種餘額對不上**（#86）
- **現金剛好夠付卻要求提領**：浮點誤差使 100.1＋200.2 付 300.3 被判定不足；內部轉移同樣問題（#89）
- 還款寫入記帳、套用定期項目後，統計頁仍顯示舊數字（#82）
- 刪除記錄被後端拒絕時只顯示「刪除失敗」，改為顯示原因（#84）
- 每月 29 日起必定失敗的測試（#85）、永遠成立的斷言（#89）
- **測試環境**：測試版前端的代理原本指向正式版後端（#90）；測試版後端停用寄信（#91）

### 🔄 Changed

- **行為變更（Breaking Change，API）**：
  - 封存的錢包是唯讀的：其記錄不可新增、編輯、刪除、轉移、拆分、解鎖，也不可移入（回 400）；錢包本身的名稱、圖示、顏色、預設值不可修改。需要先取消封存（#82、#89）
  - 定期項目同一個月只能套用一次，第二次回 409（#82）
  - 記錄列表與匯出的日期、類型篩選無效，或還款日期無效時回 400（原本靜默忽略或接受）（#82）
- **定期項目套用的扣款位置**：未指定位置的項目（含所有舊項目）扣銀行、錢包為未分類。選「現金」時直接扣款，不會像手動支出一樣提示提領，現金可能變負數；已套用過的舊記錄不回填。前端沒有編輯定期項目的畫面，舊項目要改扣款目標需刪除後重建（#87）
- **部署**：後端需重新建置並重啟、前端需更新（版本 1.22.0）；`recurring` 新增的 `wallet_id`、`location`、`last_applied_month` 皆為可選，不需要資料搬遷
- 路線圖更新 2a、2g 完成狀態與已知的借出／借入淨值偏差（#88）

---

## [1.4.0] - 2026-11-22

### ✨ Added

- **分類可自訂**：「我的 → 分類設定」可新增、改名、刪除細項，並自選顏色與圖示；改名或刪除（可指定轉移到哪個分類）會連同記錄、定期項目與預算一起更新。設定存在使用者帳號（`users.category_config`），本機快取讓啟動時不閃回預設值（#76）
- **自助刪除帳號**：「我的 → 帳戶管理」最下方的紅色按鈕，需輸入密碼確認。帳號先進垃圾桶，保留期可選立即永久刪除／7／30／90 天（預設 30）；保留期內用原密碼登入會詢問是否還原；垃圾桶中的帳號所有登入憑證立即失效。同一個 Email 在保留期內被重新註冊時，會接手該 Email，舊帳號資料與保留期不受影響（#77）
- **垃圾桶到期自動清除**：後端啟動時開一條背景執行緒（啟動後 1 分鐘、之後每 6 小時），不需要外部排程；`ACCOUNT_TRASH_PURGE_INTERVAL_HOURS` 可調整間隔、設 0 停用。手動管理用 `backend/manage_trash.py list|purge-expired [--yes]`（#77）
- **新 App 圖示**（記帳本＋硬幣＋筆）：補上網頁圖示與 iOS 主畫面圖示宣告，網址列、分頁與加到主畫面都會顯示（#78）
- **啟動畫面**：開啟 App 時顯示 2 秒圖示動畫（筆寫出三行、硬幣落下），播完後淡出進入 App；系統開啟「減少動態效果」時改顯示靜態圖示（#79）
- **測試帳號用完即銷毀**：`backend/manage_test_accounts.py`（`list`／`purge`，只動 `@example.com` 的測試帳號且資料庫名稱必須含 `test`）與 `scripts/e2e-remote.sh`，對遠端測試環境跑 E2E 後自動清掉本次建立的帳號；E2E 可用 `E2E_APP_PATH` 指定 App 路徑

### 🐛 Fixed

- **月度趨勢取到最舊的月份**：歷史超過 N 個月時，趨勢圖會停在舊資料、近期顯示 0；改為固定回以本月結尾的最近 N 個月，沒資料的月份補 0（#80）
- **環比的「本期」不含今天**：今天記的帳不算進本週／本月／本季／今年；已修正（#80）
- **HTTP 錯誤碼被吞成 500**：壞 JSON、請求過大、被限速等錯誤原本一律回 500，現在保留 400／413／429 等原本的狀態碼；匯入備份檔遇到壞 JSON 回 400（#80）
- **欠款、預算、定期收支接受 NaN、無限大**：一筆 NaN 的還款會讓所有統計變成 NaN；現在這些欄位與記帳端點用同一套金額驗證，無效時回 400（#80）
- 分類設定重新整理後被洗回預設（讀到資料版本閘門的舊快取）；分類編輯器開啟前先取後端最新設定，避免儲存時蓋掉自訂分類（#76）
- 登入後太快切頁，慢載入的畫面會把現在的畫面蓋回去（#76）

### 🔄 Changed

- **行為變更（API）**：金額欄位傳 `true`（布林）原本被當成 `1.0` 接受，現在回 400；欠款、預算、定期收支收到 NaN／無限大／布林，原本回 200／201 或 500，現在回 400。前端一律送數字，正常使用不受影響（#80）
- **已加到主畫面的舊圖示不會自動更新**，需要刪除後重新加入（#78）
- **部署**：後端需重新建置並重啟；新增的 `users` 欄位（`category_config`、`deleted_at`、`purge_at`、`original_email`）皆為可選，不需要資料搬遷
- 路線圖補上階段 2 審計結果（2a 到 2h）、階段 2.5 帳號垃圾桶與遷移代碼設計

---

## [1.3.0] - 2026-11-14

### ✨ Added

- **記一筆可直接拍照**：照片區拆成「拍照」（手機直接開後置鏡頭）與「選照片」（可複選）兩個入口，明細頁編輯記錄同步（#73）
- **記一筆預選上次的分類與錢包**：存檔成功後記住（收入、支出各記一個分類；錢包共用一個，含「未分類」），下次開啟預選；已不存在的分類或錢包自動退回未選。桌面版開啟即聚焦金額欄（#73）
- **Docker 一行架設**：`docker-compose.yml` 改為通用版——內建 MongoDB（`COMPOSE_PROFILES=local-db`）、named volume、前端 8080／後端 5001 對外、後端等 MongoDB 再啟動、前後端 healthcheck。`cp backend/.env.example backend/.env && cp .env.example .env && docker compose up -d --build` 即可（#74）

### 🐛 Fixed

- 記一筆時遇到新版本不再強制重整頁面（原本會清掉已拍的照片與填到一半的內容），改為關閉記一筆後才換新版（#73）
- 更新後畫面新舊版混在一起（例如記一筆是舊版、明細是新版）：Service Worker 預先快取改為繞過瀏覽器 HTTP 快取（#73）
- 記一筆的照片區在開啟當下被判定離線時，按鈕會一直停用；改為網路狀態改變時重繪（#73）
- `dashboard.js` 殘留寫死的色碼改用 `--cat-other`（#73）

### 🔄 Changed

- **主機專屬的 compose 設定改放本機覆蓋檔** `docker-compose.override.yml`（外部網路、照片目錄、映像釘版本等）：該檔已加入 `.gitignore`，不進版控，Compose 自動合併，啟動指令不變。**已用外部網路、不對外開埠的環境（如 NAS）升級前，必須先在該主機建好此檔再 `git pull`**，否則通用版主檔會少接外部網路、連不到既有 MongoDB（#74）
- `docker-compose.test.yml` 補上等 MongoDB 與 healthcheck（#74）
- 移除所有 Zeabur 相關設定與描述：後端 `FRONTEND_URLS` 預設值與 CSP 不再含 `*.zeabur.app`，前端 `resolveBackendUrl()` 不再對應 Zeabur 網域（#72）
- `backend/photo_storage/` 加入 `.gitignore`；路線圖補上 APK 套殼階段（載入遠端網頁、不經 Play 自行更新）

---

## [1.2.0] - 2026-11-11

### ✨ Added

- **註冊可改為邀請制或關閉**：新增 `REGISTRATION_MODE`（`open` 預設／`invite`／`closed`，無法辨識的值視為 `closed`）。邀請制使用一次性邀請碼，資料庫只存 SHA-256 雜湊並以原子操作消耗，用 `backend/manage_invites.py create|list|revoke` 管理；新增 `GET /api/auth/registration-config` 讓前端決定是否顯示邀請碼欄位（#65）
- 新增 `TRUSTED_PROXY_COUNT`（預設 1），限速取客戶端 IP 時信任幾層反向代理（#64）

### 🔒 Security

- escapeHtml 補上屬性注入防護（跳脫 `"`、`'`）（#64）
- 限速不再能靠偽造 `X-Forwarded-For` 繞過：由右往左取第 N 筆，而非信任最左邊（#64）
- 匯入匯出強化：匯入後清統計快取；CSV 以 `= + - @ \t \r` 開頭的字串加單引號前綴、Excel 的 `=` 開頭字串標成文字，防公式注入；分類只收字串並存去頭尾空白後的值；單次匯入上限 20,000 筆；非物件項目算「無效」而非整批 500（#67）
- 修改密碼或重設密碼後，舊 token 立即失效（記錄 `password_changed_at`，簽發時間早於它的 token 回 401）；從未改過密碼的帳號不受影響，不會強制全員重新登入（#68）
- 登入失敗鎖定改以「來源 IP + Email」為鍵，別人無法再把本人鎖在外面；鎖定表上限 10,000 筆且查詢不再為任意 Email 建立記錄；`validate-password`、`password-config` 補上每分鐘 60 次限速（#69）
- 前端頁面（`nginx.conf`）加上 CSP、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`；`script-src`／`style-src` 仍保留 `'unsafe-inline'`（頁面有大量 `onclick=` 與行內樣式）（#70）

### 🐛 Fixed

- 明細頁編輯記錄時，錢包清單快取可能尚未載入（#63）

### 🔄 Changed

- CI runner 由 `ubuntu-latest` 固定為 `ubuntu-24.04`（Playwright 不支援 26.04）（#66）
- README 精簡為亮點／安裝／注意事項，詳細內容搬到 `docs/SETUP.md`、`docs/FEATURES.md`、`docs/DATABASE.md`、`docs/API_ENDPOINTS.md`；`docs/ROADMAP_v2.md` 補上開發順序；修正文件中寫錯的內容（改密碼路徑、登入限速、前端啟動指令等）

---

## [1.1.0] - 2026-09-07

### ✨ Added

- **字型系統三軌**：新增 `--font-heading` token（Noto Serif TC），實測後套用範圍縮小到只留側欄品牌名稱；`--mono` 改指向 Source Serif 4，金額/統計數字全面套用 `tabular-nums` 確保直式對齊
- **照片點擊放大檢視**：記一筆待上傳照片、明細編輯記錄、照片瀏覽網格三處縮圖新增點擊放大功能，取代過去縮圖無法放大、只能跳轉編輯視窗的行為

### 🐛 Fixed

- 修改密碼時舊密碼打錯，原本被誤判成「登入已過期」並強制登出，現在正確顯示「舊密碼錯誤」
- 內部轉移原本無餘額檢查、可無限制轉成負數，補上跟支出 `cash_insufficient` 同一套的確認機制；順手修正金額欄位輸入負數的錯誤訊息
- `dashboard.js` 電腦版概覽「分類佔比」卡片引用未定義的 CSS 變數，一直吃 fallback 字面值

### 🔄 Changed

- 清掉 `.app-toast` 死代碼、900px 響應式斷點統一到 `config.js` 單一來源（`DESKTOP_BREAKPOINT`），不再各處各自寫死

---

## [1.0.1] - 2026-08-24

### 🔄 Changed

- 帳本結餘卡背景改用專屬 `--balance-bg` token（新藍底），取代語意不一致的 `--ink`，並重新核算文字色 WCAG 對比
- 10 個分類代表色從純 JS 常數升級為 `tokens.css` 的 `--cat-*` CSS 變數（`config.js` 保留具名常數並以註解交叉標註）
- 新增圓角／字級／間距 scale token 定義，並將程式碼中「完全命中」新 scale 的既有字面值改用 `var(--token)`（Phase 1+2，純內部重構，無視覺變化）
- 全面更新說明文件，反映 v2 前端與資金錢包/照片/流向樹等現況

### 🐛 Fixed

- `requires_password_change` 旗標未真正串接進執行路徑，修改密碼強制流程可被繞過

---

## [1.0.0] - 2026-08-22

> ⚠️ **版號規則變更**：`[1.7.1]` 以前的版號對應的是舊版前端（`frontend/js-refactored/`）自己的 `CACHE_NAME`/`APP_VERSION`，每次前端改動就升版一次。舊版前端已在這之後整個換成 `frontend/v2/`，前端版號另外走 `frontend/v2/js/version.js` 的 `APP_VERSION`（目前 1.13.0+，只給使用者看「已更新」提示，不對應這份 CHANGELOG）。**從這個版本開始，這份 CHANGELOG 改為記錄專案整體的 `release` 分支發版**，版號對應 Git tag（`v1.0.0` 起），只在 `develop → release` 合併時才會新增一筆——這是版號「跳號」（1.7.1 之後直接是 1.0.0）的原因，不是打錯。

前端從 `js-refactored/` 整個重構為 `frontend/v2/`（單頁殼層 + ES Modules，手機/電腦響應式），並在其上新增以下主要功能，一路累積到這次正式發版：

### ✨ Added

- **電腦版儀表板**：概覽釘選式互動、預算桌面版雙欄
- **資金錢包分離**：帳目與錢包餘額脫鉤，新增 `wallets` 集合；擴充帳戶×位置（銀行/現金）雙維度、流動性（受限資金）維度、內部轉移、資金流向樹視覺化
- **PWA 離線功能**：離線登入與瀏覽（Phase 1）、離線寫入佇列與回連自動同步（Phase 2，含 `client_id` 冪等去重）
- **輕量更新檢查**：`GET /admin/api/accounting/data-version` 資料版本簽章端點 + 前端閘門，避免多裝置間顯示過期資料
- **記帳照片**：拍照/選圖上傳（前端壓縮）、記一筆附加、明細事後補充與刪除、離線相片佇列同步、跨記錄照片瀏覽介面
- **新版本提示**：Service Worker 更新後跳出「已更新」說明 Toast

### 🔄 Changed

- 前端整體架構由 `frontend/js-refactored/`（多模組、`<script>` 標籤序列載入）改為 `frontend/v2/`（ES Modules，`import` 為主，無 build step）
- E2E 測試套件同步改版：`frontend/tests/e2e/` 下新增 `v2/` 子目錄，舊版 `records.spec.js`/`budget-stats.spec.js`/`settings.spec.js` 由 `auth.spec.js`/`core.spec.js`/`dataVersion.spec.js`/`offline.spec.js` 取代
- 前端單元測試改用 Node 內建 `node --test`（非 Jest）

### 🐛 Fixed

- `/health` 端點豁免全域限速，避免監控輪詢被誤判
- 錢包餘額端點對舊資料的 `KeyError` 500 錯誤
- CORS 未帶 Origin 時不再 fallback 到清單內任一網址
- 登出未清除離線佇列/快取，避免同裝置換帳號時資料互相污染；匯出端點 CORS 政策統一
- 刪除記帳記錄時，附加照片檔案未從磁碟一併清除，留下孤兒檔案

---

## [1.7.1] - 2026-03-15

### ✨ Added
- 分析頁新增「本週」期間比較（`week` period）
- 記錄搜尋支援關鍵字搜尋（`search` 參數，比對 `description` 欄位）
- 記錄搜尋支援自訂排序（`sort_by` / `sort_order` 參數）
- 記錄列表顯示總筆數（分頁回應新增 `total`、`total_pages` 欄位）

### 🔄 Changed
- 記錄篩選 UI 重構為主列 + 進階搜尋折疊面板
- 類型篩選改為多選 checkbox（收入/支出），改動立即觸發查詢
- 分類篩選 Modal 加入大分類 Tab 層級切換（類似記帳新增表單）
- 排序合併為單一下拉選單（日期↓/↑、金額↓/↑），切換立即重排
- service-worker 版本升至 v1.7.1

### 🧪 Tests
- 新增 TestRecordsSearch（7）、TestPeriodComparisonWeek（5）、TestStatsCacheInvalidation（3）等測試套件
- 新增 TestChangePassword（6）、TestForgotResetPasswordFlow（6）認證測試
- 測試覆蓋率從 80.33% 提升至 85.03%（共 290 個測試）

---

## [1.6.4] - 2026-03-15

### Security
- 修復 `categories.js` XSS 漏洞：分類主標籤（`renderCategoryModal`）的 `${mainCat}` 和細項的 `${item}` 改用 `escapeHtml()` 轉義；同時以事件委派（`data-cat` / `data-item` attribute + click delegation）取代 inline `onclick`，消除 attribute injection 攻擊面
- 新增 CSRF 防護：後端 `before_request` hook 對所有非公開的 POST/PUT/DELETE/PATCH 端點驗證 `Authorization` 或 `X-Requested-With` header 存在，利用 JWT Bearer token 架構本身抵禦跨站請求偽造
- 新增登入失敗鎖定：同一 Email 在 15 分鐘內失敗 5 次即暫時鎖定（HTTP 429），防止暴力破解；鎖定期間過後自動解除，登入成功後立即清除計數

### Changed
- E2E 測試重構：採 `beforeAll` per-spec-file 策略，每個 spec file 只 register 一次（省去重複 register），搭配 4 workers 並行執行 spec files，整體執行時間從 3-4 分鐘縮至約 50-60 秒；移除 `waitForLoadState('networkidle')` 改等特定 DOM 元素，避免 Service Worker 背景 fetch 導致的掛等；本地預設只跑 Chromium（`BROWSERS=all` 可啟用全瀏覽器）

---

## [1.6.3] - 2026-03-14

### Fixed
- 修復進入網站後所有頁面顯示「載入中...」、需手動點按鈕才刷新的問題：
  - `main.js` 登入驗證成功後補呼叫 `setAuthenticationStatus(true)`，同步 `components.js` 的認證標誌，使 Router 的 `onPageLoad` 能正常觸發 `PAGE_LOAD` 事件
  - 補發初始頁面的 `PAGE_LOAD` 事件（Router 初始化時因認證尚未完成而跳過）
  - `analytics.js`、`recurring.js`、`theme.js` 的 `PAGE_LOAD` 監聽器從 `(pageName)` 改為正確的 `({ page })` 解構，修復頁面名稱比對永不成立的 bug

---

## [1.6.2] - 2026-03-14

### Fixed
- 修復記帳記錄無法顯示（`❌ records.map is not a function`）：`records.js` 加入 `Array.isArray()` 防禦性檢查，同時相容舊格式（flat array）和新分頁格式（`{records: [...], ...}`），消除瀏覽器 HTTP cache 版本不符導致的 TypeError
- Service Worker：認證端點 GET 加 `.catch(() => Response.error())`，消除離線時 `Uncaught TypeError: Failed to fetch`
- Service Worker：`CACHE_NAME` 更新至 `v1.6.2`，確保部署後用戶端舊快取被自動清除
- 修復 5 個密碼輸入欄位未包含在 `<form>` 內的警告（重設密碼 modal 與設定頁修改密碼區塊）

### Changed
- CI lint：固定 `black>=26.0.0,<27.0.0`（對齊 CI 裝到的 26.3.1），防止本地與 CI black 版本不同導致 lint 失敗

---

## [1.6.1] - 2026-03-13

### Security
- 修復 3 處 XSS 漏洞：`showToast`、`showConfirm` 的 message 參數及 `budget.js` 分類名稱，改用 `escapeHtml()` 跳脫後再插入 innerHTML

### Changed
- 重構 `backend/main.py`：提取 `_validate_recurring_data()` 函數，消除 `create_recurring` 與 `update_recurring` 的重複驗證邏輯（~47 行）

### Added
- 新增測試（`test_api.py`）：登出端點、過期/竄改 token 拒絕、跨用戶操作授權（定期收支 delete/update/apply）、預算邊界條件（負數、非法分類、非數字）

---

## [1.6.0（歷史編號）] - 2026-03-13

> 此為早期編號，未打 tag、未建立 GitHub Release。正式的 v1.6.0 是上方 2026-12-06 那版。

### Added
- 定期收支功能（後端 + 前端完整實作）
  - 後端 CRUD API：`GET/POST /admin/api/recurring`、`PUT/DELETE /admin/api/recurring/<id>`
  - 一鍵套用 API：`POST /admin/api/recurring/<id>/apply`（套用為實際記帳記錄）
  - 前端 `js-refactored/recurring.js` 模組
- 環比分析 API：`GET /admin/api/accounting/comparison`（本期 vs 上期，支援 month/quarter/year）
- 主題切換功能：深色 / 白天 / 跟隨系統（`js-refactored/theme.js`）

### Changed
- `index-refactored.html` 正式合併為 `index.html`，舊版移除，完成模組化重構
- 預算管理整合至定期收支頁面，界面更為集中
- 後端測試覆蓋率提升至 75%+（新增環比、定期收支驗證、整合鏈測試）

### Fixed
- E2E 測試修復：
  - `registerUser` 等待登入 modal 顯示，而非不可見的錯誤元素
  - 未登入保護頁跳轉：改用 `localStorage` 清除 + 完整頁面重載（解決 hash navigation 不觸發 `verifyToken` 問題）
  - 預算測試：導航至正確頁面（add 而非 settings）
  - 密碼變更：`settings.js` 改用正確端點 `POST /api/user/change-password`
- `Content-Disposition` RFC 5987 URL 編碼測試（加 `unquote` 解碼後再 assert）
- black 格式問題（`Strict-Transport-Security` 賦值、f-string 拆行、inline JSON dict 展開）

---

## [1.5.1] - 2026-03-08

### Added
- 前端模組化重構（`frontend/js-refactored/`）：13 個 ES6 模組，含 EventBus 事件總線
- PWA 網路狀態監聽：online/offline 事件、浮動通知、MessageChannel 離線同步
- PWA EventBus 整合：NETWORK_ONLINE / NETWORK_OFFLINE / NETWORK_SYNC_COMPLETE / NETWORK_SYNC_FAILED 事件
- 忘記密碼 / 重設密碼 API（後端 + 前端）
- CSV 匯出後端 API（`/admin/api/accounting/export`）
- 月度趨勢 API（`/admin/api/accounting/trends`）
- 篩選分類 UI 模組（`categories.js`）
- 模糊測試（`tests/test_fuzzing.py`）
- 輸入驗證邊界測試（`tests/test_validation_errors.py`）

### Changed
- EventBus debug 模式改為環境感知（僅 localhost/127.0.0.1 啟用）
- CI 測試覆蓋率門檻：main.py ≥ 75%、auth.py ≥ 80%
- 刪除冗餘文件：TEST_REPORT.md、PASSWORD_RESET_FIX.md、TEST_STRATEGY.md、重複 E2E 文件

### Fixed
- syncOfflineQueue 錯誤使用 RECORDS_LOADED 事件，改為直接呼叫 `window.loadAccountingRecords()`
- Black 格式化問題（test_validation_errors.py）

---

## [1.3.6] - 2026-03-08

### Added
- 安全加固：密碼雜湊驗證、Token 刷新機制
- 詳細文件：PASSWORD_POLICY.md、E2E_TESTING_GUIDE.md、TESTING_BEST_PRACTICES.md

### Fixed
- 多項前端 Bug 修復與 RWD 排版問題

---

## [1.0.0] - 2026-02-16

### Added
- 採用語義化版本控制（Semantic Versioning）
- 改進 Service Worker 自動更新機制（CACHE_NAME 版本號觸發）
- PWA 安裝提示（Android `beforeinstallprompt` + iOS 手動指引）

---

## [0.10.0] - 2024-02-24

### Added
- 🎯 **預算警告提醒功能**
  - 紅/黃/綠三級警告系統（超過 100%/80%/正常）
  - 顯示預算使用百分比、已用金額、剩餘額度
  - 整合至分析頁面統計區塊
- 📊 **資料匯出功能**
  - 後端 API 端點 `/admin/api/accounting/export`
  - 支援 CSV 格式匯出
  - 支援日期範圍和記錄類型篩選
  - UTF-8 BOM 支援 Excel 正確顯示中文
  - 自動生成檔名包含日期範圍
- 📈 **月度趨勢圖表**
  - 後端 API 端點 `/admin/api/accounting/trends`
  - 顯示最近 6 個月收入/支出折線圖
  - 使用 Chart.js 雙線圖呈現
  - 支援自訂月份數量（最多 24 個月）
- 📱 **iOS 雙擊放大修復**
  - viewport meta 標籤防縮放設定
  - CSS touch-action 多層防護
  - 自定義鍵盤區域優化
  - 移除 iOS 點擊高亮效果

### Changed
- 用詞規範化：將所有「姓名」改為「使用者名稱」

### Fixed
- 修正支出分類頁面同時顯示圓餅圖和「暫無支出數據」的 bug
- 修正修改密碼 API 欄位名稱不一致（current_password → old_password）

---

## [0.9.0] - 2024-02-23

### Added
- ✨ **密碼強度即時驗證**
  - 修改密碼區塊新增 13 項即時檢查
  - 密碼進度條與強度評級（弱/中/強/極強）
  - 與註冊頁面一致的使用者體驗
- 🎨 **深色模式完整支援**
  - 修改姓名和修改密碼區塊深色模式
  - 統一所有 modal 和 dialog 配色方案
  - 移除硬編碼的 text-black 類別
  - 動態偵測深淺色模式 (prefers-color-scheme)
- 📦 **個人資料編輯功能**
  - 修改使用者名稱
  - 修改密碼（含舊密碼驗證）
  - 整合至設定頁面

### Fixed
- 修正 Android 安裝提示位置和樣式
  - 從底部提示改為置中 modal
  - 深色模式文字可見性問題
- 修正忘記密碼與重設密碼 modal 未置中
- 將 `manage_password_rules.py` 加入 Docker 生產映像檔

---

## [0.8.0] - 2024-02-20

### Added
- 🔐 **忘記密碼功能**
  - Email 重設密碼流程
  - 重設連結有效期限 1 小時
  - 安全的 token 驗證機制
- 📱 **Android PWA 安裝提示**
  - 自動偵測 Android 瀏覽器
  - 引導使用者安裝 PWA
- 📊 **支出分類圓餅圖**
  - 視覺化分類支出比例
  - 使用 Chart.js 繪製

### Changed
- 公開 `/status` 端點（無需認證）
- 優化測試覆蓋率至 81%+

### Fixed
- 修正 manifest.json icon 格式錯誤
- 修正 Black 格式檢查的長行問題

---

## [0.7.0] - 2024-02-18

### Added
- 🔒 **密碼政策強化**
  - 13 項密碼強度檢查（長度、複雜度、模式、熵值）
  - 即時密碼強度驗證 API
  - 禁止常見密碼、鍵盤模式、個人資訊
  - 支援數學模式檢測（費氏、平方數）
  - 中文拼音模式檢測
- 📱 **iOS Safari 優化**
  - 修正視窗高度問題（使用 100dvh）
  - 修正底部導航被遮蓋
  - 修正 iOS 返回時頁面空白（BFCache）
- 📄 **文件完善**
  - API 文件（docs/API.md）
  - 密碼政策文件（PASSWORD_POLICY.md）
  - 部署指南（DEPLOYMENT.md）

### Changed
- 測試覆蓋率從 65% 提升至 81%
- 強化密碼驗證錯誤訊息

### Fixed
- 修正離線記錄同步問題
- 修正深色模式按鈕文字顏色

---

## [0.6.0] - 2024-02-15

### Added
- 💰 **預算管理功能**
  - 每月各分類預算設定
  - 預算追蹤與統計
- 📱 **PWA 離線支援**
  - Service Worker 快取策略
  - 離線記帳功能
  - 自動同步機制
- 🎨 **完整深色模式**
  - 自動偵測系統深淺色模式
  - 動態切換主題
  - 所有元件支援深色模式

### Changed
- 優化記帳記錄 UI
- 改善手機版觸控體驗

---

## [0.5.0] - 2024-02-10

### Added
- 📊 **統計分析功能**
  - 本月收入/支出/結餘
  - 分類統計
  - 支出分類圓餅圖
- 🔐 **JWT 認證機制**
  - 安全的 token 認證
  - 用戶數據隔離
  - 登入狀態持久化

### Changed
- 優化資料庫查詢效能
- 改善錯誤處理機制

---

## [0.4.0] - 2024-02-05

### Added
- 📝 **記帳記錄 CRUD 功能**
  - 新增記帳記錄
  - 查詢記帳記錄（支援篩選）
  - 修改記帳記錄
  - 刪除記帳記錄
- 🏷️ **支出類型分類**
  - 固定支出
  - 變動支出
  - 一次性支出

---

## [0.3.0] - 2024-02-01

### Added
- 👤 **用戶註冊與登入**
  - Email 註冊
  - 密碼加密（bcrypt）
  - 基本表單驗證
- 🎨 **基本 UI 介面**
  - 登入/註冊頁面
  - 記帳頁面
  - 記錄查詢頁面
  - 分析頁面

---

## [0.2.0] - 2024-01-25

### Added
- 🗄️ **MongoDB 資料庫整合**
  - 用戶集合
  - 記帳記錄集合
  - 預算集合
- 🔧 **環境變數配置**
  - .env 檔案支援
  - 敏感資訊保護

---

## [0.1.0] - 2024-01-20

### Added
- 🚀 **專案初始化**
  - Flask 後端框架
  - 基本專案結構
  - Docker 部署設定
  - GitHub Actions CI/CD

---

## 版本命名規範

- **Major (x.0.0)**: 重大架構變更或破壞性更新
- **Minor (0.x.0)**: 新功能增加
- **Patch (0.0.x)**: Bug 修復和小改進

## 標籤說明

- 🚀 **Added**: 新功能
- ✨ **Changed**: 功能變更或改進
- 🐛 **Fixed**: Bug 修復
- 🗑️ **Deprecated**: 即將移除的功能
- ❌ **Removed**: 已移除的功能
- 🔒 **Security**: 安全性修復
