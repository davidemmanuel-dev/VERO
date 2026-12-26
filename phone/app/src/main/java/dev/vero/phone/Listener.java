package dev.vero.phone;

import android.app.Notification;
import android.app.Person;
import android.os.Bundle;
import android.os.Parcelable;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Android hands every notification to this service; it looks at the package name first and
 * drops everything that isn't a message in an app the person ticked. It never dismisses,
 * answers or opens a notification.
 */
public class Listener extends NotificationListenerService {
    private ExecutorService sender;

    @Override
    public void onCreate() {
        super.onCreate();
        sender = Executors.newSingleThreadExecutor();
    }

    @Override
    public void onDestroy() {
        sender.shutdown();
        super.onDestroy();
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        Store store = new Store(this);
        if (!store.isPaired() || store.paused() || !store.apps().contains(sbn.getPackageName())) return;
        JSONObject m;
        try {
            m = read(sbn, store);
        } catch (JSONException e) {
            return;
        }
        if (m == null) return;
        store.add(m);
        sender.execute(
                () -> {
                    if (!Vero.flush(store)) SendJob.retrySoon(this);
                });
    }

    /** What to send for a notification, or null if it isn't a message to the person. */
    static JSONObject read(StatusBarNotification sbn, Store store) throws JSONException {
        Notification n = sbn.getNotification();
        // The "5 messages from 2 chats" line above the real ones; calls, uploads, music.
        if ((n.flags & Notification.FLAG_GROUP_SUMMARY) != 0 || sbn.isOngoing()) return null;
        Bundle x = n.extras;
        String person = str(x.getCharSequence(Notification.EXTRA_TITLE));
        String text = str(x.getCharSequence(Notification.EXTRA_TEXT));
        String group = "";
        long when = n.when > 0 ? n.when : sbn.getPostTime();

        Parcelable[] list = x.getParcelableArray(Notification.EXTRA_MESSAGES);
        if (list != null && list.length > 0) { // chat apps: the newest line of the conversation
            Bundle last = (Bundle) list[list.length - 1];
            Person p = last.getParcelable("sender_person");
            CharSequence name = p != null ? p.getName() : last.getCharSequence("sender");
            if (name == null) return null; // the person's own reply
            person = name.toString();
            text = str(last.getCharSequence("text"));
            when = last.getLong("time", when);
            group = str(x.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE));
        } else if (!Notification.CATEGORY_MESSAGE.equals(n.category) && !canReply(n)) {
            return null; // likes, follows, "suggested for you"
        }
        return new JSONObject()
                .put("key", Rules.key(store.salt(), sbn.getKey(), when))
                .put("app", sbn.getPackageName())
                .put("sender", Rules.sender(person, group))
                .put("text", Rules.text(text, store.previews()))
                .put("ms", when);
    }

    private static boolean canReply(Notification n) {
        if (n.actions == null) return false;
        for (Notification.Action a : n.actions) {
            if (a.getRemoteInputs() != null && a.getRemoteInputs().length > 0) return true;
        }
        return false;
    }

    private static String str(CharSequence s) {
        return s == null ? "" : s.toString();
    }
}
