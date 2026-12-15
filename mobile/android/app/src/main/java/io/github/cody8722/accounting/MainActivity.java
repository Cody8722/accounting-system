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

    // Android WebView 不會自己追蹤網路狀態：沒呼叫 setNetworkAvailable 時 navigator.onLine 永遠是 true、
    // 也不會發 online／offline 事件，網頁的離線記帳、離線標示、回連自動同步都靠它們。
    // 這裡把系統的預設網路狀態轉告 WebView。
    private final ConnectivityManager.NetworkCallback networkCallback = new ConnectivityManager.NetworkCallback() {
        @Override
        public void onAvailable(Network network) {
            setWebViewOnline(true);
        }

        @Override
        public void onLost(Network network) {
            setWebViewOnline(connectivity.getActiveNetwork() != null);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        connectivity = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        setWebViewOnline(connectivity.getActiveNetwork() != null);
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
