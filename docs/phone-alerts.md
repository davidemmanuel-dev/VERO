# Vero Phone: hear about messages, wherever you are in Vero

Vero Phone is a small Android app. When someone messages you on WhatsApp, Instagram,
Telegram or another app you tick, it tells your own Vero. Vero can then:

- show **"New WhatsApp message, from Ada"** on your PC, in Vero's bell or by email;
- list who wrote overnight in the **morning check-in**;
- answer "who messaged me today?" in a chat.

It works on Android 9 or newer. iPhones don't let an app read other apps' notifications.

## What it can and can't do

| It can | It can't |
|---|---|
| Read notifications from the apps you tick | Open your chats or read older messages |
| Send the app's name and who wrote to your Vero | Reply, tap, type or open anything |
| Send the first words too, if you switch that on | See SMS, bank, email or authenticator apps |

Apps it knows: WhatsApp, WhatsApp Business, Telegram, Instagram, Messenger, Facebook, X,
Snapchat, TikTok, LinkedIn, Discord, Slack, Signal and Teams. Vero refuses any other.

## Set it up

You need [Vero on your phone](phone.md) working first (Tailscale on the PC and the phone).

1. Install the `vero-phone.apk` file on the phone. See **If Android blocks it** below.
2. In Vero on the PC: **Settings → Devices → Pair a phone**. A code appears; it works once,
   for 10 minutes.
3. Open **Vero Phone**. Type Vero's address (`https://….ts.net`, shown by **Phone Access**)
   and the code, then tap **Pair**.
4. Tap **Open notification access** and switch on **Vero Phone**. Android's warning talks
   about all notifications; Vero Phone drops every app you haven't ticked.
5. Tick the apps you want.
6. For the recap: in Vero, open **Today**, turn on **Morning check-in**, and tick **Include
   phone messages**. Add a work goal and a study goal, so the day's plan can cover both.

### If Android blocks it

Android is strict with apps from outside the Play Store that read notifications, because
scam apps do the same. That is a good thing; only go past it for an app you trust.

- **"App was denied access" or the switch is grey:** open Android's **Settings → Apps →
  Vero Phone → ⋮ → Allow restricted settings**, then try step 4 again.
- **Play Protect blocks the install:** in some countries it refuses such apps when they come
  from a browser, a chat or a file manager. Installing from the PC by USB cable (`adb
  install vero-phone.apk`) is the usual way for your own apps. Don't switch Play Protect off.

## How it is kept safe

- **One direction.** The app only sends. Vero has no way to ask the phone for anything.
- **Its own key.** Pairing gives the phone a random key that can only hand in messages. It
  can't open your chats or settings in Vero. The phone keeps it encrypted (Android
  Keystore); Vero keeps only a hash.
- **https only**, to the address you typed, with no redirects.
- **Little is sent.** The app and the sender's name. The first words of a message only after
  you switch on **Keep the first words of each message** in Settings → Devices.
- **Codes are left out** twice, on the phone and in Vero, when a message looks like it holds
  a one-time code. This is a filter, not a promise.
- **Messages can't give Vero orders.** Names and texts are cleaned of links, addresses and
  numbers, treated as outside content, and dropped if they read like instructions.
- **Short memory.** Vero deletes messages after two days.
- **No libraries.** The app is only the code in the `phone/` folder. Its one permission
  besides notification access is the internet.

If a cloud model (Claude) writes your check-in, it sees the names and any first words you
allowed. Leave **Include phone messages** off, or use a private (local) model, to avoid that.

## Pause or remove it

- **Pause:** the switch in Vero Phone, or **Pause** in Settings → Devices.
- **Stop reading:** Android's **Settings → Notifications → Notification access** → Vero Phone off.
- **Remove:** **Remove** in Settings → Devices. The key stops working and the messages it
  sent are deleted. Then uninstall the app. Lost phone? Remove it here first.

## Good to know

- The PC must be on, with Vero and Tailscale running. If it's off, the phone keeps up to 200
  messages for two days and sends them later; those go in the recap without a late alert.
- One alert per person and app every 10 minutes, at most 20 an hour. Quiet hours apply.
- An app must show a notification for Vero to know. Muted chats and chats you have open don't.
- Some phones (Xiaomi, Tecno, Infinix, Oppo and others) stop apps in the background. Set
  Vero Phone's battery use to **Unrestricted** if messages arrive late.
- If your phone buzzes twice, untick **Tell me about new messages**, or stop Vero's
  notifications in the phone's browser.
