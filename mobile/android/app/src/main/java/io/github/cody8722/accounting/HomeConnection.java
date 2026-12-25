package io.github.cody8722.accounting;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import androidx.webkit.ProxyConfig;
import androidx.webkit.ProxyController;
import androidx.webkit.WebViewFeature;
import com.getcapacitor.CapConfig;
import com.getcapacitor.Logger;
import java.io.IOException;

/**
 * 「在家直連」：把 WebView 連記帳伺服器的流量交給 HomeProxy 選路。
 * 位址只存在這支手機的 SharedPreferences；沒設定時完全不啟用，連線方式和以前一樣。
 *
 * WebView 的代理設定是整個程序共用的，所以這裡也是單例。除了 checkHome，其餘方法在主執行緒呼叫。
 */
final class HomeConnection {

    private static final String PREFS = "home_connection";
    private static final String KEY_ADDRESS = "address";
    private static final int HTTPS_PORT = 443;

    private static HomeConnection instance;

    private final SharedPreferences prefs;
    private final String host;
    private final HomeProxy proxy;

    private HomeConnection(Context context) {
        prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String url = CapConfig.loadDefault(context).getServerUrl();
        host = url == null ? null : Uri.parse(url).getHost();
        proxy = host == null ? null : new HomeProxy(host, HTTPS_PORT);
    }

    /** 要在載入網頁之前呼叫，第一個請求才會走對路 */
    static synchronized HomeConnection get(Context context) {
        if (instance == null) {
            instance = new HomeConnection(context.getApplicationContext());
            String saved = instance.address();
            if (!saved.isEmpty() && instance.isSupported()) {
                try {
                    instance.enable(saved, () -> {});
                } catch (IOException e) {
                    Logger.error("在家直連啟動失敗，改用一般連線", e);
                }
            }
        }
        return instance;
    }

    /** 手機的 WebView 夠不夠新（需要「只讓指定網域走代理」的功能） */
    boolean isSupported() {
        return (
            proxy != null &&
            WebViewFeature.isFeatureSupported(WebViewFeature.PROXY_OVERRIDE) &&
            WebViewFeature.isFeatureSupported(WebViewFeature.PROXY_OVERRIDE_REVERSE_BYPASS)
        );
    }

    String address() {
        return prefs.getString(KEY_ADDRESS, "");
    }

    String route() {
        return proxy == null ? HomeProxy.ROUTE_NONE : proxy.route();
    }

    /** 儲存並啟用；onApplied 在 WebView 換好代理後執行 */
    void save(String address, Runnable onApplied) throws IOException {
        enable(address, onApplied);
        prefs.edit().putString(KEY_ADDRESS, address).apply();
    }

    /** 關閉並清掉位址，回到一般連線 */
    void clear(Runnable onApplied) {
        prefs.edit().remove(KEY_ADDRESS).apply();
        ProxyController.getInstance().clearProxyOverride(Runnable::run, () -> {
            proxy.setHomeAddress(null);
            onApplied.run();
        });
    }

    void networkChanged() {
        if (proxy != null) proxy.networkChanged();
    }

    /** 會連網，不可在主執行緒呼叫 */
    boolean checkHome() {
        return proxy.checkHome();
    }

    private void enable(String address, Runnable onApplied) throws IOException {
        int port = proxy.start();
        proxy.setHomeAddress(address);
        ProxyConfig config = new ProxyConfig.Builder()
            .addProxyRule("http://127.0.0.1:" + port)
            .addBypassRule(host)
            .setReverseBypassEnabled(true) // 反過來：只有 host 走代理，其他（例如字型）照舊
            .build();
        ProxyController.getInstance().setProxyOverride(config, Runnable::run, onApplied);
    }
}
