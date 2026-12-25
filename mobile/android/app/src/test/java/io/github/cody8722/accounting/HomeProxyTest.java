package io.github.cody8722.accounting;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.io.IOException;
import java.io.InputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;

/** 用本機的回音伺服器代替 NAS，驗證選路、切換網路與存取限制。 */
public class HomeProxyTest {

    private static final String HOST = "nas.example.ts.net";
    private static final String HOME = "192.168.1.50";

    private final List<String> dialed = new CopyOnWriteArrayList<>();
    private final AtomicInteger checks = new AtomicInteger();
    private volatile boolean homeIsOurs = true;
    private volatile boolean homeDialFails = false;
    private volatile boolean remoteWorks = true;
    private volatile boolean switchNetworkDuringCheck = false;
    private ServerSocket echo;
    private HomeProxy proxy;
    private int port;

    @Before
    public void setUp() throws IOException {
        echo = new ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"));
        Thread thread = new Thread(this::echoLoop);
        thread.setDaemon(true);
        thread.start();
        proxy = new HomeProxy(
            HOST,
            443,
            (address, p, timeout) -> {
                dialed.add(address);
                boolean ok = address.equals(HOME) ? !homeDialFails : remoteWorks;
                if (!ok) throw new IOException("連不到 " + address);
                return new Socket("127.0.0.1", echo.getLocalPort());
            },
            (address) -> {
                if (checks.incrementAndGet() == 1 && switchNetworkDuringCheck) {
                    proxy.networkChanged();
                    return false;
                }
                return homeIsOurs;
            }
        );
        port = proxy.start();
    }

    @After
    public void tearDown() throws IOException {
        proxy.close();
        echo.close();
    }

    private void echoLoop() {
        while (!echo.isClosed()) {
            try {
                Socket s = echo.accept();
                Thread t = new Thread(() -> {
                    try (Socket socket = s) {
                        byte[] buf = new byte[4096];
                        int n;
                        while ((n = socket.getInputStream().read(buf)) >= 0) socket.getOutputStream().write(buf, 0, n);
                    } catch (IOException ignored) {
                        // 測試結束時會被關掉
                    }
                });
                t.setDaemon(true);
                t.start();
            } catch (IOException ignored) {
                return;
            }
        }
    }

    private Socket connect(String target) throws IOException {
        Socket s = new Socket("127.0.0.1", port);
        s.setSoTimeout(5000);
        s.getOutputStream().write(("CONNECT " + target + " HTTP/1.1\r\nHost: " + target + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
        return s;
    }

    private static String readHead(Socket s) throws IOException {
        StringBuilder head = new StringBuilder();
        int b;
        while (!head.toString().endsWith("\r\n\r\n") && (b = s.getInputStream().read()) >= 0) head.append((char) b);
        return head.toString().split("\r\n")[0];
    }

    private String status(String target) throws IOException {
        try (Socket s = connect(target)) {
            return readHead(s);
        }
    }

    @Test
    public void usesHomeWhenServerIsVerified() throws IOException {
        proxy.setHomeAddress(HOME);
        try (Socket s = connect(HOST + ":443")) {
            assertEquals("HTTP/1.1 200 Connection Established", readHead(s));
            s.getOutputStream().write("你好".getBytes(StandardCharsets.UTF_8));
            byte[] got = new byte[6];
            InputStream in = s.getInputStream();
            for (int n = 0; n < got.length; ) n += in.read(got, n, got.length - n);
            assertEquals("你好", new String(got, StandardCharsets.UTF_8));
        }
        assertEquals(List.of(HOME), dialed);
        assertEquals(HomeProxy.ROUTE_HOME, proxy.route());
    }

    @Test
    public void usesRemoteWhenAddressBelongsToAnotherDevice() throws IOException {
        homeIsOurs = false;
        proxy.setHomeAddress(HOME);
        assertTrue(status(HOST + ":443").contains("200"));
        assertEquals(List.of(HOST), dialed);
        assertEquals(HomeProxy.ROUTE_REMOTE, proxy.route());
    }

    @Test
    public void usesRemoteWhenHomeIsNotConfigured() throws IOException {
        assertTrue(status(HOST + ":443").contains("200"));
        assertEquals(List.of(HOST), dialed);
        assertEquals(0, checks.get());
    }

    @Test
    public void fallsBackWhenHomeStopsWorking() throws IOException {
        proxy.setHomeAddress(HOME);
        homeDialFails = true;
        assertTrue(status(HOST + ":443").contains("200"));
        assertEquals(List.of(HOME, HOST), dialed);
    }

    @Test
    public void remembersResultUntilNetworkChanges() throws IOException {
        homeIsOurs = false;
        proxy.setHomeAddress(HOME);
        status(HOST + ":443");
        status(HOST + ":443");
        assertEquals(1, checks.get());

        homeIsOurs = true; // 回到家
        proxy.networkChanged();
        status(HOST + ":443");
        assertEquals(2, checks.get());
        assertEquals(HomeProxy.ROUTE_HOME, proxy.route());
    }

    @Test
    public void checksAgainWhenNetworkChangesDuringCheck() {
        switchNetworkDuringCheck = true;
        proxy.setHomeAddress(HOME);
        assertTrue(proxy.checkHome());
        assertEquals(2, checks.get());
    }

    @Test
    public void networkChangeClosesOpenConnections() throws IOException {
        proxy.setHomeAddress(HOME);
        try (Socket s = connect(HOST + ":443")) {
            readHead(s);
            proxy.networkChanged();
            int end;
            try {
                end = s.getInputStream().read();
            } catch (java.net.SocketTimeoutException e) {
                throw e; // 沒被關掉
            } catch (IOException e) {
                end = -1; // 連線重設也算關掉
            }
            assertEquals(-1, end);
        }
    }

    @Test
    public void reportsFailureWhenNothingWorks() throws IOException {
        homeIsOurs = false;
        remoteWorks = false;
        proxy.setHomeAddress(HOME);
        assertTrue(status(HOST + ":443").contains("502"));
        assertEquals(HomeProxy.ROUTE_NONE, proxy.route());
    }

    @Test
    public void refusesOtherDestinations() throws IOException {
        assertTrue(status("evil.example.com:443").contains("403"));
        assertTrue(status(HOST + ":22").contains("403"));
        assertTrue(dialed.isEmpty());
    }

    @Test
    public void checkHomeAlwaysTestsAgain() {
        assertFalse(proxy.checkHome());
        homeIsOurs = false;
        proxy.setHomeAddress(HOME);
        assertFalse(proxy.checkHome());
        homeIsOurs = true;
        assertTrue(proxy.checkHome());
    }

    @Test
    public void acceptsOnlyPrivateIpv4() {
        for (String ok : new String[] { "192.168.1.50", "10.0.0.2", "172.16.0.1", "172.31.255.254" }) {
            assertTrue(ok, HomeProxy.isPrivateIpv4(ok));
        }
        for (String bad : new String[] { null, "", "8.8.8.8", "172.32.0.1", "127.0.0.1", "192.168.1", "192.168.1.256", "nas.local" }) {
            assertFalse(String.valueOf(bad), HomeProxy.isPrivateIpv4(bad));
        }
    }
}
