package io.github.cody8722.accounting;

import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/**
 * App 內的本機代理：決定連記帳伺服器時走「家裡區網」還是「一般網路（Tailscale）」。
 *
 * 網址不變、TLS 仍是 WebView 和伺服器端到端，這裡只轉送加密後的位元組，所以登入狀態、離線資料、
 * Service Worker 都不受影響。只服務設定的那一個 host:port，其他目的地一律拒絕。
 *
 * 走家裡之前會先用 TLS 憑證確認對方真的是我們的伺服器：在別人家的 Wi-Fi 遇到同一個內網 IP 時，
 * 憑證對不上就改走一般網路。不依賴 Android 類別，可以在一般 JVM 上測試。
 */
final class HomeProxy implements Closeable {

    /** 建立 TCP 連線；測試時可替換 */
    interface Dialer {
        Socket dial(String address, int port, int timeoutMs) throws IOException;
    }

    /** 確認某個位址是不是我們的伺服器；測試時可替換 */
    interface Verifier {
        boolean isOurServer(String address);
    }

    static final String ROUTE_NONE = "none";
    static final String ROUTE_HOME = "home";
    static final String ROUTE_REMOTE = "remote";

    private static final int HOME_TIMEOUT_MS = 800;
    private static final int HANDSHAKE_TIMEOUT_MS = 1500;
    private static final int REMOTE_TIMEOUT_MS = 10_000;
    private static final int REQUEST_TIMEOUT_MS = 10_000;
    private static final int MAX_REQUEST_BYTES = 8192;
    // 家裡連不到時，這段時間內不重試，免得在外面每條連線都多等一次
    private static final long RETRY_HOME_MS = 60_000;
    // 兩條路都不通時很快就再試（例如剛回到家、Wi-Fi 還在連）
    private static final long RETRY_ALL_FAILED_MS = 3_000;

    private static final Pattern IPV4 = Pattern.compile("(\\d{1,3})\\.(\\d{1,3})\\.(\\d{1,3})\\.(\\d{1,3})");

    private final String host;
    private final int port;
    private final Dialer dialer;
    private final Verifier verifier;
    private final ExecutorService workers = Executors.newCachedThreadPool((task) -> {
        Thread thread = new Thread(task, "home-proxy");
        thread.setDaemon(true);
        return thread;
    });
    private final Set<Socket> sockets = ConcurrentHashMap.newKeySet();
    private final Object verdictLock = new Object();
    private final Object probeLock = new Object();

    private ServerSocket server;
    private volatile String homeAddress;
    private volatile String route = ROUTE_NONE;

    // 以下由 verdictLock 保護。generation：網路或設定換過就加一，讓進行中的舊檢查結果作廢
    private int generation;
    private Boolean homeOk;
    private long homeBadUntil;

    HomeProxy(String host, int port) {
        this(host, port, HomeProxy::dialTcp, (address) -> tlsMatches(address, host, port));
    }

    HomeProxy(String host, int port, Dialer dialer, Verifier verifier) {
        this.host = host;
        this.port = port;
        this.dialer = dialer;
        this.verifier = verifier;
    }

    /** 開始聽 127.0.0.1 的隨機埠，回傳埠號 */
    synchronized int start() throws IOException {
        if (server != null) return server.getLocalPort();
        ServerSocket listening = new ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"));
        server = listening;
        workers.execute(() -> acceptLoop(listening));
        return listening.getLocalPort();
    }

    /** 設定家裡位址；null 代表不用家裡直連。呼叫端要先用 isPrivateIpv4 檢查 */
    void setHomeAddress(String address) {
        homeAddress = address;
        networkChanged();
    }

    /** 網路換了（切 Wi-Fi、開關 VPN）：舊連線走的路可能已經不通，全部關掉重新判斷 */
    void networkChanged() {
        synchronized (verdictLock) {
            generation++;
            homeOk = null;
        }
        route = ROUTE_NONE;
        for (Socket socket : sockets) closeQuietly(socket);
    }

    /** 最近一次連線走的路 */
    String route() {
        return route;
    }

    /** 立刻檢查家裡位址通不通（會連網，不可在主執行緒呼叫） */
    boolean checkHome() {
        String address = homeAddress;
        if (address == null) return false;
        synchronized (verdictLock) {
            homeOk = null;
        }
        return homeUsable(address);
    }

    @Override
    public synchronized void close() throws IOException {
        if (server != null) server.close();
        for (Socket socket : sockets) closeQuietly(socket);
        workers.shutdownNow();
    }

    /** 只接受私有網段的 IPv4：避免打錯字連到外面的主機 */
    static boolean isPrivateIpv4(String text) {
        if (text == null) return false;
        Matcher m = IPV4.matcher(text);
        if (!m.matches()) return false;
        int[] part = new int[4];
        for (int i = 0; i < 4; i++) {
            part[i] = Integer.parseInt(m.group(i + 1));
            if (part[i] > 255) return false;
        }
        return part[0] == 10 || (part[0] == 172 && part[1] >= 16 && part[1] <= 31) || (part[0] == 192 && part[1] == 168);
    }

    private void acceptLoop(ServerSocket listening) {
        while (!listening.isClosed()) {
            try {
                Socket client = listening.accept();
                workers.execute(() -> serve(client));
            } catch (IOException ignored) {
                // close() 會讓 accept 丟例外，由迴圈條件結束；其他例外繼續接下一條
            }
        }
    }

    private void serve(Socket client) {
        sockets.add(client);
        Socket upstream = null;
        try {
            client.setSoTimeout(REQUEST_TIMEOUT_MS);
            String request = readRequestLine(client.getInputStream());
            OutputStream out = client.getOutputStream();
            if (!isAllowed(request)) {
                reply(out, "403 Forbidden");
                return;
            }
            try {
                upstream = dialUpstream();
            } catch (IOException e) {
                route = ROUTE_NONE;
                reply(out, "502 Bad Gateway");
                return;
            }
            sockets.add(upstream);
            client.setSoTimeout(0);
            client.setTcpNoDelay(true);
            upstream.setTcpNoDelay(true);
            reply(out, "200 Connection Established");
            tunnel(client, upstream);
        } catch (IOException ignored) {
            // 連線中途斷掉：關閉後由 WebView 自己重連
        } finally {
            closeQuietly(client);
            sockets.remove(client);
            if (upstream != null) {
                closeQuietly(upstream);
                sockets.remove(upstream);
            }
        }
    }

    private void tunnel(Socket client, Socket upstream) throws IOException {
        InputStream fromUpstream = upstream.getInputStream();
        OutputStream toClient = client.getOutputStream();
        InputStream fromClient = client.getInputStream();
        OutputStream toUpstream = upstream.getOutputStream();
        workers.execute(() -> {
            try {
                copy(fromClient, toUpstream);
                upstream.shutdownOutput();
            } catch (IOException e) {
                closeQuietly(client);
                closeQuietly(upstream);
            }
        });
        copy(fromUpstream, toClient);
    }

    private Socket dialUpstream() throws IOException {
        String address = homeAddress;
        if (address != null && homeUsable(address)) {
            try {
                Socket socket = dialer.dial(address, port, HOME_TIMEOUT_MS);
                route = ROUTE_HOME;
                return socket;
            } catch (IOException e) {
                markHomeBad(RETRY_HOME_MS);
            }
        }
        try {
            Socket socket = dialer.dial(host, port, REMOTE_TIMEOUT_MS);
            route = ROUTE_REMOTE;
            return socket;
        } catch (IOException e) {
            markHomeBad(RETRY_ALL_FAILED_MS);
            throw e;
        }
    }

    /** 家裡位址現在能不能用；同時多條連線進來時只檢查一次 */
    private boolean homeUsable(String address) {
        synchronized (probeLock) {
            while (true) {
                int startedAt;
                synchronized (verdictLock) {
                    if (homeOk != null && (homeOk || now() < homeBadUntil)) return homeOk;
                    startedAt = generation;
                }
                boolean ok = verifier.isOurServer(address);
                synchronized (verdictLock) {
                    if (startedAt != generation) continue; // 檢查途中網路換了，結果不算數，重查
                    homeOk = ok;
                    homeBadUntil = now() + RETRY_HOME_MS;
                    return ok;
                }
            }
        }
    }

    private void markHomeBad(long retryAfterMs) {
        synchronized (verdictLock) {
            homeOk = false;
            homeBadUntil = now() + retryAfterMs;
        }
    }

    private boolean isAllowed(String requestLine) {
        return requestLine.startsWith("CONNECT " + host + ":" + port + " ");
    }

    private static long now() {
        return System.nanoTime() / 1_000_000;
    }

    /** 讀完整個請求標頭，回傳第一行 */
    private static String readRequestLine(InputStream in) throws IOException {
        StringBuilder text = new StringBuilder();
        while (text.length() < MAX_REQUEST_BYTES) {
            int b = in.read();
            if (b < 0) throw new IOException("請求不完整");
            text.append((char) b);
            if (b == '\n' && text.toString().endsWith("\r\n\r\n")) return text.substring(0, text.indexOf("\r\n"));
        }
        throw new IOException("請求標頭太長");
    }

    private static void reply(OutputStream out, String status) throws IOException {
        out.write(("HTTP/1.1 " + status + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
    }

    private static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buffer = new byte[16 * 1024];
        int n;
        while ((n = in.read(buffer)) >= 0) {
            out.write(buffer, 0, n);
            out.flush();
        }
    }

    private static Socket dialTcp(String address, int port, int timeoutMs) throws IOException {
        IOException last = null;
        for (InetAddress ip : InetAddress.getAllByName(address)) {
            Socket socket = new Socket();
            try {
                socket.connect(new InetSocketAddress(ip, port), timeoutMs);
                return socket;
            } catch (IOException e) {
                closeQuietly(socket);
                last = e;
            }
        }
        throw last != null ? last : new IOException("找不到位址");
    }

    /** 對 address 做 TLS 握手，憑證有效且網域是 host 才算數 */
    private static boolean tlsMatches(String address, String host, int port) {
        try (Socket raw = dialTcp(address, port, HOME_TIMEOUT_MS)) {
            raw.setSoTimeout(HANDSHAKE_TIMEOUT_MS);
            SSLSocketFactory factory = (SSLSocketFactory) SSLSocketFactory.getDefault();
            try (SSLSocket tls = (SSLSocket) factory.createSocket(raw, host, port, true)) {
                SSLParameters params = tls.getSSLParameters();
                params.setEndpointIdentificationAlgorithm("HTTPS");
                tls.setSSLParameters(params);
                tls.startHandshake();
                return true;
            }
        } catch (IOException e) {
            return false;
        }
    }

    private static void closeQuietly(Socket socket) {
        try {
            socket.close();
        } catch (IOException ignored) {
            // 關不掉也沒有別的事可做
        }
    }
}
