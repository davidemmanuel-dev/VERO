# "Hey Vero": train and install your wake word

"Hey Vero" mode listens for the wake word **on your device**: in the browser tab, with three
small models running in WebAssembly. Nothing is sent anywhere until it hears the wake word.
Then only the last two seconds go to your own speech service, to double-check that "Vero"
was said. After that, the Call screen opens already listening.

Two of the models ship with Vero (`frontend/public/wake/`, from openWakeWord). The third one
is the model for **your** wake word. You train it once and put it on your server. Until it's
there, the **Hey Vero** button doesn't appear.

## 1. Train the model (about an hour, free)

Use openWakeWord's simple Google Colab notebook. It's linked from the "Training New Models"
section of the [openWakeWord README](https://github.com/dscripka/openWakeWord#training-new-models).

1. Open the notebook and sign in with a Google account.
2. Set the target phrase to `hey vero`. Listen to the sample it generates. If it doesn't
   sound like how you say it, try another spelling, such as `hey vearo` or `hey veh-ro`.
   The spelling only shapes the synthetic voices; what matters is how it sounds.
3. Run all cells. Training makes thousands of synthetic voices saying the phrase, plus
   negative examples, so you don't need to record anything.
4. Download the **`.onnx`** file it produces.

The notebook runs on Google's computers and only ever sees the phrase "hey vero". None of
your data goes there.

## 2. Install it on your server

Copy the file into Vero's data directory as `hey_vero.onnx`, for example
`data/hey_vero.onnx` next to `vero.db`. To keep it somewhere else, set
`VERO_VOICE_WAKE_MODEL=/path/to/model.onnx`.

Vero reads the file fresh each time, so no restart is needed. Reload the app, and the
**Hey Vero** button shows up next to the message box. It's only offered when speech-to-text
is configured (`VERO_VOICE_STT`).

## 3. Use it

- Tap **Hey Vero** once on each device you want listening. A **Listening for "Hey Vero"** pill
  shows while it's on; tap **Stop** to turn it off. The setting lasts for that browser tab
  (reloads included), not forever.
- Say "Hey Vero…" and then talk. You'll hear a short chime, and the call screen opens.
- To hang up, say "bye Vero" or "that's all", or stay quiet for 20 seconds. It then goes back
  to listening for the wake word.

**Where it works:** a laptop or desktop with Vero open, or a phone or tablet on a charger with
Vero on screen. A phone that is locked, in your pocket, or running another app can't hear
it, because browsers stop the microphone for background web apps.

## If it misfires

- **It doesn't wake.** Retrain with a spelling closer to how you say it. If it wakes but
  nothing happens, your speech service is hearing "Vero" as something else: add that word
  under **Settings → Voice → Words Vero mishears** (for example `bureau` → `Vero`).
- **It wakes by itself (TV, other people).** Nothing happens without you: a false wake only
  opens a call, and approvals are never given by voice. If it keeps happening, retrain with
  more negative data (see the detailed notebook in the openWakeWord repo).
