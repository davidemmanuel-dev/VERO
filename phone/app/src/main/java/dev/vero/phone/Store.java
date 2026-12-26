package dev.vero.phone;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.SecureRandom;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Settings and messages waiting to be sent, in the app's private storage (never backed up).
 * Vero's key and the waiting messages are encrypted with a key held by the Android Keystore,
 * which can't be copied off the phone.
 */
final class Store {
    private static final String ALIAS = "vero";
    private static final int MAX_WAITING = 200;
    private static final long KEEP_MS = 2L * 24 * 60 * 60 * 1000;
    private static final Object LOCK = new Object();

    private final SharedPreferences p;

    Store(Context c) {
        p = c.getApplicationContext().getSharedPreferences("vero", Context.MODE_PRIVATE);
    }

    String address() {
        return p.getString("address", "");
    }

    String token() {
        return open(p.getString("token", null));
    }

    boolean isPaired() {
        return p.contains("token");
    }

    void pair(String address, String token, boolean previews) throws GeneralSecurityException {
        synchronized (LOCK) {
            byte[] salt = new byte[16];
            new SecureRandom().nextBytes(salt);
            p.edit()
                    .putString("address", address)
                    .putString("token", seal(token))
                    .putString("salt", Base64.encodeToString(salt, Base64.NO_WRAP))
                    .putBoolean("previews", previews)
                    .remove("waiting")
                    .remove("error")
                    .remove("last")
                    .apply();
        }
    }

    /** Forgets the key and anything waiting; keeps the address and the ticked apps. */
    void unpair(String why) {
        synchronized (LOCK) {
            p.edit().remove("token").remove("waiting").remove("salt").remove("last").putString("error", why).apply();
        }
    }

    String salt() {
        return p.getString("salt", "");
    }

    Set<String> apps() {
        Set<String> chosen = new HashSet<>(p.getStringSet("apps", Collections.emptySet()));
        chosen.retainAll(Rules.APPS.keySet());
        return chosen;
    }

    void setApp(String pkg, boolean on) {
        Set<String> a = apps();
        if (on) a.add(pkg);
        else a.remove(pkg);
        p.edit().putStringSet("apps", a).apply();
    }

    boolean paused() {
        return p.getBoolean("paused", false);
    }

    void setPaused(boolean v) {
        p.edit().putBoolean("paused", v).apply();
        if (v) synchronized (LOCK) {
            p.edit().remove("waiting").apply();
        }
    }

    boolean previews() {
        return p.getBoolean("previews", false);
    }

    long last() {
        return p.getLong("last", 0);
    }

    String error() {
        return p.getString("error", null);
    }

    void reached(boolean previews) {
        p.edit().putBoolean("previews", previews).putLong("last", System.currentTimeMillis()).remove("error").apply();
    }

    void failed(String why) {
        p.edit().putString("error", why).apply();
    }

    // -- messages waiting to be sent --
    void add(JSONObject message) {
        synchronized (LOCK) {
            JSONArray all = waiting();
            String key = message.optString("key");
            for (int i = 0; i < all.length(); i++) {
                if (key.equals(all.optJSONObject(i).optString("key"))) return;
            }
            all.put(message);
            save(all, Math.max(0, all.length() - MAX_WAITING));
        }
    }

    JSONArray waiting() {
        synchronized (LOCK) {
            String s = open(p.getString("waiting", null));
            JSONArray out = new JSONArray();
            if (s == null) return out;
            try {
                JSONArray all = new JSONArray(s);
                long oldest = System.currentTimeMillis() - KEEP_MS;
                for (int i = 0; i < all.length(); i++) {
                    if (all.getJSONObject(i).optLong("ms") >= oldest) out.put(all.getJSONObject(i));
                }
            } catch (JSONException e) {
                return new JSONArray();
            }
            return out;
        }
    }

    /** Removes the ones that were sent; any added meanwhile stay. */
    void sent(Set<String> keys) {
        synchronized (LOCK) {
            JSONArray all = waiting();
            JSONArray left = new JSONArray();
            for (int i = 0; i < all.length(); i++) {
                if (!keys.contains(all.optJSONObject(i).optString("key"))) left.put(all.optJSONObject(i));
            }
            save(left, 0);
        }
    }

    private void save(JSONArray all, int skip) {
        JSONArray keep = new JSONArray();
        for (int i = skip; i < all.length(); i++) keep.put(all.optJSONObject(i));
        try {
            p.edit().putString("waiting", seal(keep.toString())).apply();
        } catch (GeneralSecurityException e) {
            p.edit().remove("waiting").apply(); // never in the clear
        }
    }

    // -- encryption --
    private static SecretKey key() throws GeneralSecurityException {
        try {
            KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
            ks.load(null);
            SecretKey k = (SecretKey) ks.getKey(ALIAS, null);
            if (k != null) return k;
        } catch (java.io.IOException e) {
            throw new GeneralSecurityException(e);
        }
        KeyGenerator g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        g.init(
                new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                        .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                        .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                        .build());
        return g.generateKey();
    }

    private static String seal(String plain) throws GeneralSecurityException {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.ENCRYPT_MODE, key());
        byte[] body = c.doFinal(plain.getBytes(StandardCharsets.UTF_8));
        return Base64.encodeToString(c.getIV(), Base64.NO_WRAP) + "." + Base64.encodeToString(body, Base64.NO_WRAP);
    }

    private static String open(String sealed) {
        if (sealed == null) return null;
        try {
            String[] parts = sealed.split("\\.", 2);
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)));
            return new String(c.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), StandardCharsets.UTF_8);
        } catch (GeneralSecurityException | RuntimeException e) {
            return null;
        }
    }
}
