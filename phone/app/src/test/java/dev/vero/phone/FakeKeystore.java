package dev.vero.phone;

import java.io.InputStream;
import java.io.OutputStream;
import java.security.Key;
import java.security.KeyStoreSpi;
import java.security.Provider;
import java.security.SecureRandom;
import java.security.Security;
import java.security.cert.Certificate;
import java.security.spec.AlgorithmParameterSpec;
import java.util.Collections;
import java.util.Date;
import java.util.Enumeration;
import javax.crypto.KeyGeneratorSpi;
import javax.crypto.SecretKey;
import javax.crypto.spec.SecretKeySpec;

/** Stands in for the phone's hardware keystore, which the test runner doesn't have. */
final class FakeKeystore extends Provider {
    private static SecretKey key;

    private FakeKeystore() {
        super("AndroidKeyStore", 1.0, "tests");
        put("KeyStore.AndroidKeyStore", Keys.class.getName());
        put("KeyGenerator.AES", Generator.class.getName());
    }

    static void install() {
        key = null;
        if (Security.getProvider("AndroidKeyStore") == null) Security.addProvider(new FakeKeystore());
    }

    public static final class Generator extends KeyGeneratorSpi {
        @Override protected void engineInit(SecureRandom r) {}
        @Override protected void engineInit(AlgorithmParameterSpec s, SecureRandom r) {}
        @Override protected void engineInit(int size, SecureRandom r) {}

        @Override
        protected SecretKey engineGenerateKey() {
            byte[] b = new byte[32];
            new SecureRandom().nextBytes(b);
            key = new SecretKeySpec(b, "AES");
            return key;
        }
    }

    public static final class Keys extends KeyStoreSpi {
        @Override public Key engineGetKey(String a, char[] p) { return key; }
        @Override public Certificate[] engineGetCertificateChain(String a) { return null; }
        @Override public Certificate engineGetCertificate(String a) { return null; }
        @Override public Date engineGetCreationDate(String a) { return null; }
        @Override public void engineSetKeyEntry(String a, Key k, char[] p, Certificate[] c) {}
        @Override public void engineSetKeyEntry(String a, byte[] k, Certificate[] c) {}
        @Override public void engineSetCertificateEntry(String a, Certificate c) {}
        @Override public void engineDeleteEntry(String a) {}
        @Override public Enumeration<String> engineAliases() { return Collections.emptyEnumeration(); }
        @Override public boolean engineContainsAlias(String a) { return key != null; }
        @Override public int engineSize() { return key == null ? 0 : 1; }
        @Override public boolean engineIsKeyEntry(String a) { return true; }
        @Override public boolean engineIsCertificateEntry(String a) { return false; }
        @Override public String engineGetCertificateAlias(Certificate c) { return null; }
        @Override public void engineStore(OutputStream o, char[] p) {}
        @Override public void engineLoad(InputStream i, char[] p) {}
    }
}
