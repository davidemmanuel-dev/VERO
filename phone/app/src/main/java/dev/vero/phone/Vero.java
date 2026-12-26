package dev.vero.phone;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.HashSet;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The two calls to the person's own Vero: pair, and send messages. Nothing comes back but settings. */
final class Vero {
    private static final int BATCH = 50;
    private static final int MAX_REPLY = 64 * 1024;
    private static final Object SENDING = new Object();

    static final class Refused extends IOException {
        final int status;

        Refused(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    private Vero() {}

    static JSONObject pair(String address, String code, String name) throws IOException, JSONException {
        return post(address + "/api/phone/pair", null, new JSONObject().put("code", code).put("name", name));
    }

    /** Sends what is waiting (or just says hello). False: try again later. */
    static boolean flush(Store store) {
        synchronized (SENDING) {
            String token = store.token();
            if (token == null) return true;
            try {
                while (true) {
                    JSONArray waiting = store.waiting();
                    JSONArray batch = new JSONArray();
                    Set<String> keys = new HashSet<>();
                    for (int i = 0; i < Math.min(BATCH, waiting.length()); i++) {
                        JSONObject m = waiting.getJSONObject(i);
                        keys.add(m.getString("key"));
                        batch.put(
                                new JSONObject()
                                        .put("key", m.getString("key"))
                                        .put("app", m.getString("app"))
                                        .put("sender", m.getString("sender"))
                                        // Previews may have been switched off since.
                                        .put("text", store.previews() ? m.optString("text") : "")
                                        .put("at", Instant.ofEpochMilli(m.getLong("ms")).toString()));
                    }
                    JSONObject r =
                            post(store.address() + "/api/phone/messages", token, new JSONObject().put("messages", batch));
                    if (!token.equals(store.token())) return true; // disconnected meanwhile
                    store.reached(r.optBoolean("previews", false));
                    store.sent(keys);
                    if (waiting.length() <= BATCH) return true;
                }
            } catch (Refused e) {
                if (e.status == 401) {
                    store.unpair("removed");
                    return true;
                }
                store.failed("HTTP " + e.status);
                return false;
            } catch (IOException | JSONException e) {
                store.failed(e.getClass().getSimpleName());
                return false;
            }
        }
    }

    private static JSONObject post(String url, String token, JSONObject body) throws IOException, JSONException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setRequestMethod("POST");
            c.setInstanceFollowRedirects(false); // the key goes to this address only
            c.setConnectTimeout(15_000);
            c.setReadTimeout(20_000);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            if (token != null) c.setRequestProperty("Authorization", "Bearer " + token);
            try (OutputStream o = c.getOutputStream()) {
                o.write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            int status = c.getResponseCode();
            InputStream in = status < 400 ? c.getInputStream() : c.getErrorStream();
            String reply = in == null ? "" : read(in);
            if (status != 200) {
                if (status == 422) throw new Refused(status, "Check the code and the name.");
                String detail = "";
                try {
                    detail = new JSONObject(reply).optString("detail", "");
                } catch (JSONException e) {
                    // Not from Vero (a proxy's page): the status says enough.
                }
                throw new Refused(status, detail.isEmpty() ? "HTTP " + status : detail);
            }
            return new JSONObject(reply);
        } finally {
            c.disconnect();
        }
    }

    private static String read(InputStream in) throws IOException {
        try (InputStream i = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] b = new byte[4096];
            int n;
            while ((n = i.read(b)) > 0) {
                out.write(b, 0, n);
                if (out.size() > MAX_REPLY) throw new IOException("The answer is too long");
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }
}
