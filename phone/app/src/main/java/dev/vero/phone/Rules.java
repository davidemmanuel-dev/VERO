package dev.vero.phone;

import java.net.URI;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Pattern;

/** What may leave the phone. Plain Java, so the tests run without a phone. */
final class Rules {
    private Rules() {}

    /** The only apps ever read. The server has the same list and refuses any other. */
    static final Map<String, String> APPS;

    static {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("com.whatsapp", "WhatsApp");
        m.put("com.whatsapp.w4b", "WhatsApp Business");
        m.put("org.telegram.messenger", "Telegram");
        m.put("com.instagram.android", "Instagram");
        m.put("com.facebook.orca", "Messenger");
        m.put("com.facebook.katana", "Facebook");
        m.put("com.twitter.android", "X");
        m.put("com.snapchat.android", "Snapchat");
        m.put("com.zhiliaoapp.musically", "TikTok");
        m.put("com.linkedin.android", "LinkedIn");
        m.put("com.discord", "Discord");
        m.put("com.Slack", "Slack");
        m.put("org.thoughtcrime.securesms", "Signal");
        m.put("com.microsoft.teams", "Teams");
        APPS = Collections.unmodifiableMap(m);
    }

    static final int MAX_SENDER = 120;
    static final int MAX_TEXT = 300;

    private static final Pattern CODE_WORD =
            Pattern.compile(
                    "\\b(code|otp|pin|passcode|password|passwd|verification|verify|2fa|token|cvv|log\\s?-?in)\\b",
                    Pattern.CASE_INSENSITIVE);
    private static final Pattern CODE = Pattern.compile("\\d[\\d\\s-]{2,}\\d");

    /** The text to send: nothing with previews off, or when it may hold a one-time code. */
    static String text(String raw, boolean previews) {
        if (!previews || raw == null) return "";
        if (CODE_WORD.matcher(raw).find() && CODE.matcher(raw).find()) return "";
        return cut(raw, MAX_TEXT);
    }

    static String sender(String person, String group) {
        String p = person == null ? "" : person.trim();
        String g = group == null ? "" : group.trim();
        if (p.isEmpty()) return cut(g, MAX_SENDER);
        return cut(g.isEmpty() || g.equals(p) ? p : p + " in " + g, MAX_SENDER);
    }

    private static String cut(String s, int max) {
        if (s.length() <= max) return s;
        // Not in the middle of an emoji.
        int end = Character.isHighSurrogate(s.charAt(max - 1)) ? max - 1 : max;
        return s.substring(0, end);
    }

    /** "https://host[:port]", or null. Never http: the key would travel in the clear. */
    static String address(String raw) {
        String s = raw == null ? "" : raw.trim();
        if (!s.contains("://")) s = "https://" + s;
        try {
            URI u = new URI(s);
            String host = u.getHost();
            if (!"https".equalsIgnoreCase(u.getScheme()) || host == null || !host.contains(".")) return null;
            if (u.getUserInfo() != null) return null;
            return "https://" + host.toLowerCase(java.util.Locale.ROOT) + (u.getPort() > 0 ? ":" + u.getPort() : "");
        } catch (URISyntaxException e) {
            return null;
        }
    }

    /** One message's id. Salted: a notification's own key can hold a phone number. */
    static String key(String salt, String notificationKey, long when) {
        try {
            byte[] d =
                    MessageDigest.getInstance("SHA-256")
                            .digest((salt + "|" + notificationKey + "|" + when).getBytes(StandardCharsets.UTF_8));
            StringBuilder b = new StringBuilder();
            for (byte x : d) b.append(String.format("%02x", x));
            return b.toString();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
