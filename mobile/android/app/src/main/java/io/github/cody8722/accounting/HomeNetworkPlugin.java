package io.github.cody8722.accounting;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.IOException;

/** 網頁（「我的 → 在家直連」與連不上時的錯誤頁）用來讀寫家裡位址的介面。 */
@CapacitorPlugin(name = "HomeNetwork")
public class HomeNetworkPlugin extends Plugin {

    /** 回傳 {supported, address, route}；route 是最近一次走的路：home／remote／none */
    @PluginMethod
    public void status(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            HomeConnection home = HomeConnection.get(getContext());
            JSObject result = new JSObject();
            result.put("supported", home.isSupported());
            result.put("address", home.address());
            result.put("route", home.route());
            call.resolve(result);
        });
    }

    /** 存 {address}（空字串＝關閉），並馬上測試；回傳 {address, reachable} */
    @PluginMethod
    public void save(PluginCall call) {
        String address = call.getString("address", "").trim();
        if (!address.isEmpty() && !HomeProxy.isPrivateIpv4(address)) {
            call.reject("請填家裡區網的 IP，例如 192.168.1.10");
            return;
        }
        getActivity().runOnUiThread(() -> {
            HomeConnection home = HomeConnection.get(getContext());
            if (!home.isSupported()) {
                call.reject("這支手機的 Android System WebView 太舊，請先到 Play 商店更新");
                return;
            }
            if (address.isEmpty()) {
                home.clear(() -> finish(call, "", false));
                return;
            }
            try {
                home.save(address, () -> new Thread(() -> finish(call, address, home.checkHome())).start());
            } catch (IOException e) {
                call.reject("無法啟用在家直連，請重新開啟 App 再試", e);
            }
        });
    }

    private static void finish(PluginCall call, String address, boolean reachable) {
        JSObject result = new JSObject();
        result.put("address", address);
        result.put("reachable", reachable);
        call.resolve(result);
    }
}
