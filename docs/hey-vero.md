# "Hey Vero": train and install your wake word

"Hey Vero" mode listens for the wake word **on your device**: in the browser tab, with three
small models running in WebAssembly. Nothing is sent anywhere until it hears the wake word.
Then only the last two seconds go to your own speech service, to double-check that "Vero"
was said. After that, the Call screen opens already listening.

All three models ship with Vero. Two are openWakeWord's feature models
(`frontend/public/wake/`). The third one, the model for "Hey Vero" itself, was trained for
Vero (`backend/src/vero/assets/hey_vero.onnx`, see its `NOTICE.txt`). So **Hey Vero works out
of the box**: the button shows up next to the message box whenever speech to text is set up
(`VERO_VOICE_STT`). To hide it, set `VERO_VOICE_WAKE=false`.

## 1. Retrain it, only if it misses you

The shipped model learned from 820 synthetic voices, and was tested on 84 others it never
heard. It woke on 92.5% of their "hey vero"s, and for 8 of 2,936 ordinary sentences (each of
those sends two seconds to your speech service, which finds no "Vero"; no call opens). Real
voices differ. If it rarely wakes for you, or wakes too often, train your own. Either way is
free:

- **Google Colab** (about an hour, no setup). Use openWakeWord's simple notebook, linked from
  the "Training New Models" section of the
  [openWakeWord README](https://github.com/dscripka/openWakeWord#training-new-models). Set the
  target phrase to `hey vero`, or a spelling that sounds more like you (`hey vearo`,
  `hey veh-ro`). Run all cells and download the **`.onnx`** file. The notebook only ever
  sees the phrase.
- **Vero's own script**, which made the shipped model: `backend/scripts/train_wake.py`. Its
  `--help` lists the steps (generate, features, train, calibrate, evaluate). It also prints
  how often the model wakes and how often it wakes for nothing. `calibrate` moves the score
  you choose to the app's fixed 0.5.

## 2. Install your own model

Copy it into Vero's data directory as `hey_vero.onnx`, next to `vero.db`. With Docker:

```bash
docker compose cp hey_vero.onnx api:/data/hey_vero.onnx
```

Your file is used instead of the shipped one. To keep it somewhere else, set
`VERO_VOICE_WAKE_MODEL=/path/to/model.onnx`. Vero reads the file fresh each time, so just
reload the app.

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

- **It doesn't wake.** First check the basics: the **Listening for "Hey Vero"** pill is
  showing, the Vero tab is the one on screen (a hidden or minimised tab stops listening), and
  the browser may use the microphone. Then set **Settings → Voice → Hey Vero sensitivity** to
  **High**: it wakes more easily, and every wake is still checked for "Vero" by your speech
  service, so a false wake never opens a call. If it still misses you, retrain with a
  spelling closer to how you say it. If it wakes but nothing happens, your speech service is hearing "Vero" as something else: add that word
  under **Settings → Voice → Words Vero mishears** (for example `bureau` → `Vero`), and
  check **Settings → Voice → Language you speak** (a speech service left to guess the
  language of a two-second clip often guesses wrong).
- **It wakes by itself (TV, other people).** Nothing happens without you: a false wake only
  opens a call, and approvals are never given by voice. If it keeps happening, retrain with
  more negative data (see the detailed notebook in the openWakeWord repo).
