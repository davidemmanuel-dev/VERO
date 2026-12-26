package dev.vero.phone;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

public class RulesTest {
    @Test
    public void textStaysOnThePhoneUnlessPreviewsAreOn() {
        assertEquals("", Rules.text("see you at 5", false));
        assertEquals("see you at 5", Rules.text("see you at 5", true));
        assertEquals("", Rules.text("Your code is 482 910", true));
        assertEquals("", Rules.text("OTP: 9921", true));
        assertEquals("", Rules.text(null, true));
    }

    @Test
    public void longTextIsCutBetweenCharacters() {
        String s = Rules.text("a".repeat(Rules.MAX_TEXT - 1) + "😀", true);
        assertEquals(Rules.MAX_TEXT - 1, s.length());
    }

    @Test
    public void sendersNameTheGroup() {
        assertEquals("Ada", Rules.sender("Ada", null));
        assertEquals("Ada in Study group", Rules.sender("Ada", "Study group"));
        assertEquals("Study group", Rules.sender("", "Study group"));
        assertEquals("Ada", Rules.sender("Ada", "Ada"));
    }

    @Test
    public void onlyHttpsAddresses() {
        assertEquals("https://my-pc.tail1.ts.net", Rules.address(" https://My-PC.tail1.ts.net/settings "));
        assertEquals("https://my-pc.tail1.ts.net", Rules.address("my-pc.tail1.ts.net"));
        assertEquals("https://my-pc.tail1.ts.net:8443", Rules.address("https://my-pc.tail1.ts.net:8443"));
        assertNull(Rules.address("http://my-pc.tail1.ts.net"));
        assertNull(Rules.address("https://user:pass@my-pc.tail1.ts.net"));
        assertNull(Rules.address("https://localhost"));
        assertNull(Rules.address("not an address"));
        assertNull(Rules.address(""));
    }

    @Test
    public void keysDoNotShowWhatTheyCameFrom() {
        String k = Rules.key("salt", "0|com.whatsapp|1|2348031234567@s.whatsapp.net|10", 5);
        assertEquals(64, k.length());
        assertFalse(k.contains("2348031234567"));
        assertNotEquals(k, Rules.key("other", "0|com.whatsapp|1|2348031234567@s.whatsapp.net|10", 5));
    }

    @Test
    public void noSmsBankOrMailApps() {
        for (String pkg : Rules.APPS.keySet()) {
            assertFalse(pkg, pkg.matches(".*(messaging|\\.mms|bank|pay|\\.gm|authenticator).*"));
        }
    }
}
