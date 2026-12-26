package dev.vero.phone;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertNull;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.Person;
import android.app.RemoteInput;
import android.content.Context;
import android.content.Intent;
import android.os.Process;
import android.service.notification.StatusBarNotification;
import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {28, 34})
public class ListenerTest {
    private Context context;
    private Store store;

    @Before
    public void setUp() {
        context = RuntimeEnvironment.getApplication();
        store = new Store(context);
        previews(true);
    }

    private void previews(boolean on) {
        context.getSharedPreferences("vero", Context.MODE_PRIVATE)
                .edit()
                .putString("salt", "s")
                .putBoolean("previews", on)
                .commit();
    }

    private Notification.Builder plain(String title, String text) {
        return new Notification.Builder(context, "c")
                .setSmallIcon(android.R.drawable.ic_dialog_email)
                .setContentTitle(title)
                .setContentText(text)
                .setWhen(1000);
    }

    private JSONObject read(Notification n) throws Exception {
        return Listener.read(
                new StatusBarNotification(
                        "com.whatsapp", "com.whatsapp", 1, "2348031234567@s.whatsapp.net", 1, 1, 0, n,
                        Process.myUserHandle(), 2000L),
                store);
    }

    private static Notification.MessagingStyle chat() {
        return new Notification.MessagingStyle(new Person.Builder().setName("You").build());
    }

    private static Person ada() {
        return new Person.Builder().setName("Ada").build();
    }

    @Test
    public void theNewestLineOfAChat() throws Exception {
        JSONObject m =
                read(
                        plain("x", "y")
                                .setStyle(chat().addMessage("first", 10, ada()).addMessage("second", 20, ada()))
                                .build());
        assertEquals("com.whatsapp", m.getString("app"));
        assertEquals("Ada", m.getString("sender"));
        assertEquals("second", m.getString("text"));
        assertEquals(20, m.getLong("ms"));
        assertEquals(-1, m.toString().indexOf("2348031234567"));
    }

    @Test
    public void groupsAreNamed() throws Exception {
        Notification.MessagingStyle s =
                chat().setConversationTitle("Study group").setGroupConversation(true).addMessage("hi", 10, ada());
        assertEquals("Ada in Study group", read(plain("x", "y").setStyle(s).build()).getString("sender"));
    }

    @Test
    public void yourOwnReplyIsNotAMessage() throws Exception {
        Notification.MessagingStyle s = chat().addMessage("hi", 10, ada()).addMessage("hello", 20, (Person) null);
        assertNull(read(plain("x", "y").setStyle(s).build()));
    }

    @Test
    public void summariesCallsAndLikesAreNotMessages() throws Exception {
        assertNull(
                read(
                        plain("WhatsApp", "5 messages from 2 chats")
                                .setCategory(Notification.CATEGORY_MESSAGE)
                                .setGroup("g")
                                .setGroupSummary(true)
                                .build()));
        assertNull(read(plain("Ada", "Ongoing call").setOngoing(true).build()));
        assertNull(read(plain("Instagram", "Ada liked your photo").build()));
    }

    @Test
    public void simpleMessagesByCategoryOrReplyButton() throws Exception {
        assertEquals(
                "Ada", read(plain("Ada", "hi").setCategory(Notification.CATEGORY_MESSAGE).build()).getString("sender"));
        PendingIntent p = PendingIntent.getActivity(context, 0, new Intent(), PendingIntent.FLAG_IMMUTABLE);
        Notification.Action reply =
                new Notification.Action.Builder(null, "Reply", p)
                        .addRemoteInput(new RemoteInput.Builder("r").build())
                        .build();
        assertEquals("hi", read(plain("Ada", "hi").addAction(reply).build()).getString("text"));
    }

    @Test
    public void noTextWithPreviewsOff() throws Exception {
        previews(false);
        Notification.MessagingStyle s = chat().addMessage("private", 10, ada());
        assertEquals("", read(plain("x", "y").setStyle(s).build()).getString("text"));
    }

    @Test
    public void twoMessagesHaveTwoKeys() throws Exception {
        Notification a = plain("x", "y").setStyle(chat().addMessage("hi", 10, ada())).build();
        Notification b = plain("x", "y").setStyle(chat().addMessage("hi", 20, ada())).build();
        assertEquals(read(a).getString("key"), read(a).getString("key"));
        assertNotEquals(read(a).getString("key"), read(b).getString("key"));
    }
}
