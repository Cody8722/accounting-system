package io.github.cody8722.accounting;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.Bundle;
import android.webkit.WebView;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    private ConnectivityManager connectivity;
    private HomeConnection home;
    // 用來分辨「真的換了網路」和註冊時的第一次通知
    private volatile Network currentNetwork;

    // Android WebView 不會自己追蹤網路狀態：沒呼叫 setNetworkAvailable 時 navigator.onLine 永遠是 true、
    // 也不會發 online／offline 事件，網頁的離線記帳、離線標示、回連自動同步都靠它們。
    // 這裡把系統的預設網路狀態轉告 WebView。
    private final ConnectivityManager.NetworkCallback networkCallback = new ConnectivityManager.NetworkCallback() {
        @Override
        public void onAvailable(Network network) {
            // 註冊當下會先通知一次目前的網路，那次不算切換
            if (!network.equals(currentNetwork)) {
                currentNetwork = network;
                home.networkChanged();
            }
            setWebViewOnline(true);
        }

        @Override
        public void onLost(Network network) {
            currentNetwork = null;
            home.networkChanged();
            setWebViewOnline(connectivity.getActiveNetwork() != null);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        // 這兩行要在 super.onCreate（會載入網頁）之前
        registerPlugin(HomeNetworkPlugin.class);
        home = HomeConnection.get(this);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        connectivity = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        currentNetwork = connectivity.getActiveNetwork();
        setWebViewOnline(currentNetwork != null);
        connectivity.registerDefaultNetworkCallback(networkCallback);
    }

    @Override
    public void onDestroy() {
        try {
            connectivity.unregisterNetworkCallback(networkCallback);
        } catch (IllegalArgumentException ignored) {
            // 沒註冊成功過就不用取消
        }
        super.onDestroy();
    }

    private void setWebViewOnline(boolean online) {
        runOnUiThread(() -> {
            if (getBridge() == null) return;
            WebView webView = getBridge().getWebView();
            if (webView != null) webView.setNetworkAvailable(online);
        });
    }
}
