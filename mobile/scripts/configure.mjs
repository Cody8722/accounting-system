// 依目標環境寫出 capacitor.config.json 與 www/ 的本機頁面，之後再跑 `npx cap sync android`。
//   node scripts/configure.mjs prod   → 正式站（預設；repo 裡提交的就是這份）
//   node scripts/configure.mjs test   → 測試站（CI 建測試版 APK 用，搭配 gradle -PappTarget=test）
// 網址只放主機名稱，不放任何帳號資訊；APK 只是殼，網頁更新部署到 NAS 就生效。
import { writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const TARGETS = {
  prod: { url: 'https://ubuntu-server.tail886591.ts.net/', name: '記帳' },
  test: { url: 'https://test.tail886591.ts.net/', name: '記帳（測試）' },
};

const target = process.argv[2] || 'prod';
const cfg = TARGETS[target];
if (!cfg) {
  console.error(`未知的目標：${target}（可用：${Object.keys(TARGETS).join('、')}）`);
  process.exit(1);
}

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

const capacitorConfig = {
  appId: 'io.github.cody8722.accounting',
  appName: cfg.name,
  webDir: 'www',
  backgroundColor: '#f5f5f7',
  server: {
    url: cfg.url,
    // 載不到網頁（沒連 Tailscale、伺服器關機，且 Service Worker 還沒快取過）時顯示的本機頁面
    errorPath: 'error.html',
  },
  android: {
    // 正式版不開 WebView 遠端除錯
    webContentsDebuggingEnabled: false,
  },
};

const page = (title, body) => `<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>${title}</title>
<style>
  body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         font-family:system-ui,sans-serif; background:#f5f5f7; color:#1d1d1f; text-align:center; padding:24px; box-sizing:border-box; }
  @media (prefers-color-scheme: dark) { body { background:#1c1c1e; color:#f5f5f7; } }
  h1 { font-size:20px; margin:0 0 12px; }
  p { font-size:15px; line-height:1.6; margin:0 0 20px; opacity:.8; }
  a { display:inline-block; padding:12px 28px; border-radius:12px; background:#0a84ff; color:#fff; text-decoration:none; font-size:16px; }
</style>
</head>
<body><div>${body}</div></body>
</html>
`;

writeFileSync(join(root, 'capacitor.config.json'), JSON.stringify(capacitorConfig, null, 2) + '\n');
writeFileSync(join(root, 'www', 'index.html'), page(cfg.name, `<h1>正在開啟${cfg.name}…</h1><p><a href="${cfg.url}">開啟</a></p>`));
writeFileSync(join(root, 'www', 'error.html'), page('無法連線', [
  '<h1>連不到記帳伺服器</h1>',
  '<p>請確認手機已連上 Tailscale，再按重試。<br>連過一次之後，沒網路時也能打開（離線模式）。</p>',
  `<a href="${cfg.url}">重試</a>`,
].join('')));
console.log(`已設定為 ${target}：${cfg.url}`);
