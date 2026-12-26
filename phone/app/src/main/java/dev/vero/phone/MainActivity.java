package dev.vero.phone;

import android.app.Activity;
import android.app.NotificationManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.text.format.DateUtils;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import java.io.IOException;
import java.security.GeneralSecurityException;
import java.util.Map;
import org.json.JSONException;
import org.json.JSONObject;

/** The one screen: pair, allow access, pick apps, pause, disconnect. */
public class MainActivity extends Activity {
    private Store store;
    private LinearLayout page;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        store = new Store(this);
        ScrollView scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        page.setPadding(pad, pad, pad, pad);
        scroll.addView(page);
        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        draw();
    }

    private void draw() {
        page.removeAllViews();
        text(getString(R.string.app_name), 26, R.color.text);
        text(getString(R.string.intro), 15, R.color.muted);
        if (store.isPaired()) drawPaired();
        else drawPairing();
    }

    private void drawPairing() {
        heading(R.string.step_pair);
        text(getString(R.string.pair_help), 15, R.color.muted);
        TextView problem = text("removed".equals(store.error()) ? getString(R.string.removed) : "", 15, R.color.accent);
        problem.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        EditText address = field(R.string.address, InputType.TYPE_TEXT_VARIATION_URI);
        address.setText(store.address());
        EditText code = field(R.string.code, InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        EditText name = field(R.string.phone_name, InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        name.setText(Build.MODEL.replaceAll("[^\\w .'()-]", " "));
        Button pair = button(R.string.pair);
        pair.setOnClickListener(
                v -> {
                    String url = Rules.address(address.getText().toString());
                    if (url == null) {
                        problem.setText(R.string.bad_address);
                        return;
                    }
                    pair.setEnabled(false);
                    problem.setText(R.string.pairing);
                    String c = code.getText().toString().trim();
                    String n = name.getText().toString().trim();
                    new Thread(() -> pair(url, c, n, pair, problem)).start();
                });
    }

    private void pair(String url, String code, String name, Button button, TextView problem) {
        String error;
        try {
            JSONObject r = Vero.pair(url, code, name);
            store.pair(url, r.getString("token"), r.optBoolean("previews", false));
            SendJob.everyHour(this);
            runOnUiThread(this::draw);
            return;
        } catch (Vero.Refused e) {
            error = e.getMessage();
        } catch (IOException | JSONException | GeneralSecurityException e) {
            error = getString(R.string.last_error, e.getClass().getSimpleName());
        }
        String shown = error;
        runOnUiThread(
                () -> {
                    button.setEnabled(true);
                    problem.setText(shown);
                });
    }

    private void drawPaired() {
        text(getString(R.string.paired, store.address()), 15, R.color.text);
        String status;
        if (store.error() != null) status = getString(R.string.last_error, store.error());
        else if (store.last() == 0) status = getString(R.string.last_never);
        else status = getString(R.string.last_ok, DateUtils.getRelativeTimeSpanString(store.last()));
        text(status, 14, R.color.muted);
        text(getString(store.previews() ? R.string.previews_on : R.string.previews_off), 14, R.color.muted);

        Switch pause = new Switch(this);
        pause.setText(R.string.pause);
        pause.setTextColor(getColor(R.color.text));
        pause.setMinHeight(dp(48));
        pause.setChecked(store.paused());
        pause.setOnCheckedChangeListener((v, on) -> store.setPaused(on));
        page.addView(pause);

        heading(R.string.step_access);
        text(getString(hasAccess() ? R.string.access_on : R.string.access_off), 15, R.color.muted);
        button(R.string.open_access)
                .setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)));

        heading(R.string.step_apps);
        boolean any = false;
        for (Map.Entry<String, String> app : Rules.APPS.entrySet()) {
            if (!installed(app.getKey())) continue;
            any = true;
            CheckBox box = new CheckBox(this);
            box.setText(app.getValue());
            box.setTextColor(getColor(R.color.text));
            box.setTextSize(17);
            box.setMinHeight(dp(48));
            box.setChecked(store.apps().contains(app.getKey()));
            box.setOnCheckedChangeListener((v, on) -> store.setApp(app.getKey(), on));
            page.addView(box);
        }
        if (!any) text(getString(R.string.no_apps), 15, R.color.muted);

        button(R.string.unpair)
                .setOnClickListener(
                        v -> {
                            SendJob.stop(this);
                            store.unpair(null);
                            draw();
                        });
    }

    private boolean hasAccess() {
        ComponentName me = new ComponentName(this, Listener.class);
        return getSystemService(NotificationManager.class).isNotificationListenerAccessGranted(me);
    }

    private boolean installed(String pkg) {
        try {
            getPackageManager().getPackageInfo(pkg, 0);
            return true;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }

    // -- small views --
    private TextView text(String s, int size, int color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(size);
        t.setTextColor(getColor(color));
        t.setPadding(0, dp(4), 0, dp(4));
        page.addView(t);
        return t;
    }

    private void heading(int id) {
        TextView t = text(getString(id), 19, R.color.text);
        t.setPadding(0, dp(24), 0, dp(4));
        t.setAccessibilityHeading(true);
    }

    private EditText field(int label, int type) {
        TextView l = text(getString(label), 14, R.color.muted);
        EditText e = new EditText(this);
        e.setId(View.generateViewId());
        l.setLabelFor(e.getId());
        e.setInputType(InputType.TYPE_CLASS_TEXT | type);
        e.setTextColor(getColor(R.color.text));
        e.setMinHeight(dp(48));
        page.addView(e, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return e;
    }

    private Button button(int label) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setMinHeight(dp(48));
        page.addView(b);
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
