package dev.vero.phone;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.TextView;
import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.List;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.GraphicsMode;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34, qualifiers = "w390dp-h844dp-xhdpi")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
public class MainActivityTest {
    private final Context context = RuntimeEnvironment.getApplication();

    private View open(String picture) throws Exception {
        MainActivity a = Robolectric.buildActivity(MainActivity.class).setup().get();
        View v = a.getWindow().getDecorView();
        String dir = System.getenv("VERO_PHONE_SCREENSHOTS"); // to look at them; not needed in CI
        if (dir != null) {
            Bitmap b = Bitmap.createBitmap(v.getWidth(), v.getHeight(), Bitmap.Config.ARGB_8888);
            v.draw(new Canvas(b));
            try (FileOutputStream o = new FileOutputStream(new File(dir, picture + ".png"))) {
                b.compress(Bitmap.CompressFormat.PNG, 100, o);
            }
        }
        return v;
    }

    private static <T extends View> List<T> all(View v, Class<T> type) {
        List<T> out = new ArrayList<>();
        if (type.isInstance(v)) out.add(type.cast(v));
        if (v instanceof ViewGroup) {
            ViewGroup g = (ViewGroup) v;
            for (int i = 0; i < g.getChildCount(); i++) out.addAll(all(g.getChildAt(i), type));
        }
        return out;
    }

    private static boolean shows(View v, String text) {
        for (TextView t : all(v, TextView.class)) if (t.getText().toString().contains(text)) return true;
        return false;
    }

    @Test
    public void aPlainHttpAddressIsRefusedBeforeAnythingIsSent() throws Exception {
        View v = open("pair");
        assertTrue(shows(v, "1. Pair with Vero"));
        assertTrue(all(v, CheckBox.class).isEmpty());
        all(v, android.widget.EditText.class).get(0).setText("http://192.168.1.20:3000");
        for (Button b : all(v, Button.class)) if ("Pair".contentEquals(b.getText())) b.performClick();
        assertTrue(shows(v, "Use Vero's https address"));
    }

    @Test
    public void onlyInstalledAppsAndNoneTickedAtFirst() throws Exception {
        for (String pkg : new String[] {"com.whatsapp", "com.instagram.android", "com.mybank.app"}) {
            PackageInfo p = new PackageInfo();
            p.packageName = pkg;
            Shadows.shadowOf(context.getPackageManager()).installPackage(p);
        }
        context.getSharedPreferences("vero", Context.MODE_PRIVATE)
                .edit()
                .putString("token", "sealed")
                .putString("address", "https://my-pc.tail1234.ts.net")
                .commit();
        View v = open("paired");
        List<CheckBox> boxes = all(v, CheckBox.class);
        assertEquals(2, boxes.size());
        assertEquals("WhatsApp", boxes.get(0).getText().toString());
        assertFalse(boxes.get(0).isChecked() || boxes.get(1).isChecked());
        boxes.get(0).performClick();
        assertEquals(java.util.Collections.singleton("com.whatsapp"), new Store(context).apps());
        new Store(context).setApp("com.mybank.app", true); // even if something asked for it
        assertEquals(1, new Store(context).apps().size());
    }
}
