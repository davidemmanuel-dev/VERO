package dev.vero.phone;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Assume;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

/** Sending, against a tiny server that answers every request the same way. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class SendTest {
    private static final String OK = "{\"kept\":1,\"previews\":false}";
    private final List<String> requests = Collections.synchronizedList(new ArrayList<>());
    private ServerSocket server;
    private Store store;
    private volatile String status = "200 OK";
    private volatile String headers = "";

    @Before
    public void setUp() throws Exception {
        FakeKeystore.install();
        store = new Store(RuntimeEnvironment.getApplication());
        server = new ServerSocket(0, 5, InetAddress.getLoopbackAddress());
        Thread t = new Thread(this::serve);
        t.setDaemon(true);
        t.start();
        store.pair("http://127.0.0.1:" + server.getLocalPort(), "vp_key", true);
    }

    @After
    public void tearDown() throws Exception {
        server.close();
    }

    private void serve() {
        while (true) {
            try (Socket s = server.accept()) {
                InputStream in = s.getInputStream();
                ByteArrayOutputStream b = new ByteArrayOutputStream();
                String head = "";
                while (!head.endsWith("\r\n\r\n")) {
                    b.write(in.read());
                    head = b.toString("ISO-8859-1");
                }
                int length = 0;
                for (String line : head.split("\r\n")) {
                    if (line.toLowerCase().startsWith("content-length:")) length = Integer.parseInt(line.substring(15).trim());
                }
                byte[] body = new byte[length];
                for (int at = 0; at < length; ) at += in.read(body, at, length - at);
                requests.add(head + new String(body, StandardCharsets.UTF_8));
                String answer = "HTTP/1.1 " + status + "\r\n" + headers + "Connection: close\r\nContent-Length: " + OK.length() + "\r\n\r\n" + OK;
                s.getOutputStream().write(answer.getBytes(StandardCharsets.UTF_8));
            } catch (Exception e) {
                if (server.isClosed()) return;
            }
        }
    }

    private static JSONObject message(String key) throws Exception {
        return new JSONObject().put("key", key).put("app", "com.whatsapp").put("sender", "Ada").put("text", "hi")
                .put("ms", System.currentTimeMillis());
    }

    @Test
    public void sentOnceThenForgotten() throws Exception {
        store.add(message("a"));
        store.add(message("a"));
        assertTrue(Vero.flush(store));
        assertEquals(0, store.waiting().length());
        assertEquals(1, requests.size());
        assertTrue(requests.get(0).contains("Bearer vp_key"));
        assertFalse(store.previews()); // the server's answer wins
        store.add(message("b"));
        Vero.flush(store);
        assertFalse(requests.get(1).contains("\"hi\"")); // so the next text stays here
    }

    @Test
    public void keptWhenVeroIsDown() throws Exception {
        status = "502 Bad Gateway";
        store.add(message("a"));
        assertFalse(Vero.flush(store));
        assertEquals(1, store.waiting().length());
        assertEquals("HTTP 502", store.error());
    }

    @Test
    public void aRemovedPhoneForgetsEverything() throws Exception {
        status = "401 Unauthorized";
        store.add(message("a"));
        assertTrue(Vero.flush(store));
        assertFalse(store.isPaired());
        assertEquals(0, store.waiting().length());
    }

    @Test
    public void theKeyIsNeverSentOn() throws Exception {
        status = "307 Temporary Redirect";
        headers = "Location: http://127.0.0.1:" + server.getLocalPort() + "/elsewhere\r\n";
        assertFalse(Vero.flush(store));
        assertEquals(1, requests.size());
    }

    @Test
    public void nothingReadableOnTheDisk() throws Exception {
        store.add(message("a"));
        String all =
                RuntimeEnvironment.getApplication().getSharedPreferences("vero", Context.MODE_PRIVATE).getAll().toString();
        assertFalse(all, all.contains("vp_key") || all.contains("Ada"));
    }

    /** Against a real Vero: VERO_PHONE_LIVE="http://127.0.0.1:8000 CODE". Skipped otherwise. */
    @Test
    public void aRealVero() throws Exception {
        String live = System.getenv("VERO_PHONE_LIVE");
        Assume.assumeTrue(live != null);
        String[] at = live.split(" ");
        JSONObject r = Vero.pair(at[0], at[1], "Test phone");
        assertEquals(Rules.APPS.size(), r.getJSONObject("apps").length());
        for (String pkg : Rules.APPS.keySet()) assertEquals(Rules.APPS.get(pkg), r.getJSONObject("apps").getString(pkg));
        store.pair(at[0], r.getString("token"), false);
        store.add(message("a"));
        assertTrue(store.error(), Vero.flush(store));
        assertEquals(0, store.waiting().length());
    }
}
