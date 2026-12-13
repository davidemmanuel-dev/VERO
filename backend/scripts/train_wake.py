"""Train the "Hey Vero" wake word model that ships with Vero (vero/assets/hey_vero.onnx).

Everything is synthetic, so no recordings of anyone are needed:

  1. generate  speech clips from Piper's multi-speaker LibriTTS-R voice (piper-sample-
               generator v2.0.0, MIT; the voice is trained on LibriTTS-R, CC BY 4.0):
               "hey vero" said ~900 ways, and ordinary or nearly-the-same phrases.
  2. features  each clip, mixed with noise, room echo and level changes, goes through the
               same two feature models and the same streaming steps as the browser
               (frontend/public/wake/, frontend/lib/wake.ts), so training sees exactly
               what the detector sees.
  3. train     a small network on the last 16 embeddings (openWakeWord's shape), exported
               to ONNX: input x [1, 16, 96], output y [1, 1].
  4. evaluate  on speakers never used in training: how often it wakes on "hey vero", and
               how often per hour it wakes on anything else.

Needs: torch, torchaudio, onnx, onnxruntime, numpy<2, scipy, piper-phonemize==1.1.0,
webrtcvad, and a clone of https://github.com/rhasspy/piper-sample-generator at v2.0.0 with
its en_US-libritts_r-medium.pt in models/. Run each step; see --help.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
WAKE = ROOT / "frontend" / "public" / "wake"
RATE = 16_000
CHUNK, CONTEXT = 1280, 480  # 80 ms steps, as in lib/wake.ts
MEL_WINDOW, MEL_BINS, FEATURES, EMB = 76, 32, 16, 96

POSITIVE = ["hey vero", "hey vero", "hey vero", "hey vearo", "hey veh-ro", "hay vero",
            "hey, vero", "hey vero!", "hey vero?", "hey verro"]  # fmt: skip
NEAR = ["hey there", "hey hero", "hey vera", "hey bureau", "hey zero", "hey siri", "hey google",
        "hey you", "very good", "verify that", "a hero", "the euro", "hey, very nice",
        "hey what's up", "heavy rain", "hey mirror", "hey veronica's here", "hey there, ro",
        "they were", "hey bro", "hey yo", "okay vera", "every row", "hey neighbor",
        "say hello", "hey vegas", "hey velo", "hey video", "hey ferro", "hey verse",
        "hey, Vincent", "hey baby", "hey everyone", "Vera wang", "hey burrow", "rodeo"]  # fmt: skip


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        assert w.getframerate() == RATE and w.getsampwidth() == 2
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)


# -- 1. generate ------------------------------------------------------------------------------
def generate(a: argparse.Namespace) -> None:
    import torch
    import torchaudio

    sys.path.insert(0, str(Path(a.psg).resolve()))
    import generate_samples as g  # piper-sample-generator

    rng = random.Random(a.seed)  # noqa: S311 (training data, not security)
    torch.manual_seed(a.seed)
    lo, hi = map(int, a.speakers.split("-"))
    texts = [t.strip() for t in Path(a.texts).read_text().splitlines() if t.strip()]
    model_path = Path(a.psg) / "models" / "en_US-libritts_r-medium.pt"
    model = torch.load(model_path, weights_only=False)
    model.eval()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    config = json.loads(Path(f"{model_path}.json").read_text())
    voice = config["espeak"]["voice"]
    resample = torchaudio.transforms.Resample(22050, RATE)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    done = len(list(out.glob("*.wav")))
    torch.set_num_threads(a.threads)
    while done < a.n:
        b = min(a.batch, a.n - done)
        s1 = torch.LongTensor([rng.randint(lo, hi) for _ in range(b)])
        s2 = torch.LongTensor([rng.randint(lo, hi) for _ in range(b)])
        phonemes = [g.get_phonemes(voice, config, rng.choice(texts), False) for _ in range(b)]
        longest = max(map(len, phonemes))
        phonemes = [p + [1] * (longest - len(p)) for p in phonemes]
        with torch.no_grad():
            audio = g.generate_audio(model, s1, s2, phonemes, rng.uniform(0.2, 0.8),
                                     rng.choice([0.5, 0.667, 0.8]), rng.choice([0.6, 0.8, 1.0]),
                                     rng.uniform(0.8, 1.35), None)  # fmt: skip
        for x in g.audio_float_to_int16(resample(audio.cpu()).numpy()):
            data = np.asarray(g.remove_silence(x.flatten()), dtype=np.int16)
            with wave.open(str(out / f"{a.seed}_{done:06d}.wav"), "wb") as w:
                w.setframerate(RATE)
                w.setsampwidth(2)
                w.setnchannels(1)
                w.writeframes(data.tobytes())
            done += 1
        print(f"\r{done}/{a.n}", end="", flush=True)
    print()


# -- 2. features ------------------------------------------------------------------------------
class Pipeline:
    """lib/wake.ts WakePipeline, step for step (mel of the last chunk + context, x/10+2,
    a 76-frame window into the embedding model every 80 ms)."""

    def __init__(self) -> None:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        self.mel = ort.InferenceSession(str(WAKE / "melspectrogram.onnx"), opts)
        self.emb = ort.InferenceSession(str(WAKE / "embedding_model.onnx"), opts)

    def embeddings(self, audio: np.ndarray) -> np.ndarray:
        """int16-scale samples -> one 96-value embedding per 80 ms chunk."""
        raw = np.zeros(0, dtype=np.float32)
        mel = np.ones((MEL_WINDOW, MEL_BINS), dtype=np.float32)
        out = []
        for i in range(0, len(audio) - CHUNK + 1, CHUNK):
            raw = np.concatenate([raw, audio[i : i + CHUNK]])[-(CHUNK + CONTEXT) :]
            spec = self.mel.run(None, {"input": raw[None, :].astype(np.float32)})[0]
            mel = np.concatenate([mel, spec.reshape(-1, MEL_BINS) / 10 + 2])[-MEL_WINDOW:]
            e = self.emb.run(None, {"input_1": mel[None, :, :, None]})[0]
            out.append(e.reshape(EMB))
        return np.array(out, dtype=np.float32)


def _noise(rng: np.random.Generator, n: int) -> np.ndarray:
    kind = rng.integers(0, 4)
    white = rng.standard_normal(n).astype(np.float32)
    if kind == 0:
        x = white
    elif kind == 1:  # pink-ish
        x = np.cumsum(white) * 0.02
        x -= np.convolve(x, np.ones(400) / 400, mode="same")
    elif kind == 2:  # hum and tones, like music or a fridge
        t = np.arange(n) / RATE
        x = sum(np.sin(2 * np.pi * f * t + rng.uniform(0, 6)) for f in rng.uniform(50, 2000, 4))
        x = x * (0.6 + 0.4 * np.sin(2 * np.pi * rng.uniform(0.5, 4) * t))
    else:
        x = np.zeros(n, dtype=np.float32)  # a quiet room
    x = x.astype(np.float32)
    return x / (np.abs(x).max() + 1e-6)


def _augment(rng: np.random.Generator, x: np.ndarray, rirs: list[np.ndarray],
             babble: list[np.ndarray] | None = None) -> np.ndarray:  # fmt: skip
    from scipy.signal import fftconvolve, lfilter

    if rirs and rng.random() < 0.5:
        r = rirs[rng.integers(len(rirs))]
        y = fftconvolve(x, r)[: len(x)]
        x = y * (np.abs(x).max() / (np.abs(y).max() + 1e-6))
    if rng.random() < 0.5:  # a cheap microphone: tilt the tone
        a = rng.uniform(-0.9, 0.9)
        x = lfilter([1, a], [1], x).astype(np.float32)
    level = 10 ** rng.uniform(-1.3, 0) * 20000  # very quiet to loud
    x = x / (np.abs(x).max() + 1e-6) * level
    noise = _noise(rng, len(x))
    if babble and rng.random() < 0.3:
        b = babble[rng.integers(len(babble))]
        noise = np.resize(b, len(x)) / (np.abs(b).max() + 1e-6)
    snr = rng.uniform(5, 30)
    x = x + noise * level / (10 ** (snr / 20))
    return np.clip(x, -32768, 32767).astype(np.float32)


def features(a: argparse.Namespace) -> None:
    rng = np.random.default_rng(a.seed)
    p = Pipeline()
    rirs = [read_wav(f) for f in sorted(Path(a.rirs).glob("*.wav"))] if a.rirs else []
    rirs = [r / (np.abs(r).max() + 1e-6) for r in rirs]
    neg_files = sorted(Path(a.negative).glob("*.wav"))
    babble = [read_wav(f) for f in neg_files[:200]]
    xs, ys = [], []
    for f in sorted(Path(a.positive).glob("*.wav"))[: a.max]:
        word = read_wav(f)
        for _ in range(a.repeats):
            lead = int(rng.uniform(1.2, 1.8) * RATE)
            tail = int(rng.uniform(0.25, 0.5) * RATE)
            clip = np.concatenate([np.zeros(lead), word, np.zeros(tail)]).astype(np.float32)
            emb = p.embeddings(_augment(rng, clip, rirs, babble))
            end = (lead + len(word)) / CHUNK  # chunk index where the word ends
            start = lead / CHUNK
            for k in range(FEATURES, len(emb) + 1):
                t = k  # the window ends after chunk k
                if end <= t <= end + 3:
                    xs.append(emb[k - FEATURES : k])
                    ys.append(1)
                elif t <= start + 0.45 * (end - start) and rng.random() < 0.3:
                    xs.append(emb[k - FEATURES : k])  # only "hey" so far: not yet
                    ys.append(0)
        print(f"\rpositives {len(xs)}", end="", flush=True)
    print()
    for f in neg_files[: a.max_neg]:
        clip = np.concatenate([np.zeros(int(1.2 * RATE)), read_wav(f), np.zeros(RATE // 4)])
        emb = p.embeddings(_augment(rng, clip.astype(np.float32), rirs, babble))
        for k in range(FEATURES, len(emb) + 1, 2):
            xs.append(emb[k - FEATURES : k])
            ys.append(0)
    for _ in range(a.noise_minutes * 60 // 10):  # ten seconds of noise alone at a time
        emb = p.embeddings(_augment(rng, _noise(rng, 10 * RATE) * 0.01, rirs, babble))
        for k in range(FEATURES, len(emb) + 1, 4):
            xs.append(emb[k - FEATURES : k])
            ys.append(0)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(a.out, x=np.array(xs, np.float32), y=np.array(ys, np.float32))
    print(f"{a.out}: {int(sum(ys))} positive, {len(ys) - int(sum(ys))} negative windows")


# -- 3. train ---------------------------------------------------------------------------------
def train(a: argparse.Namespace) -> None:
    import torch
    from torch import nn

    torch.manual_seed(a.seed)
    data = [np.load(f) for f in a.data]
    x = torch.tensor(np.concatenate([d["x"] for d in data]))
    y = torch.tensor(np.concatenate([d["y"] for d in data]))
    model = nn.Sequential(
        nn.Flatten(), nn.Dropout(a.dropout / 2), nn.Linear(FEATURES * EMB, 128), nn.LayerNorm(128),
        nn.ReLU(), nn.Dropout(a.dropout), nn.Linear(128, 128), nn.LayerNorm(128), nn.ReLU(),
        nn.Dropout(a.dropout), nn.Linear(128, 1), nn.Sigmoid(),
    )  # fmt: skip
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=a.weight_decay)
    pos = int(y.sum())
    print(f"{pos} positive, {len(y) - pos} negative windows")
    # Missing a wake costs a repeat; waking for nothing is worse: negatives weigh more.
    w_neg = a.neg_weight * pos / max(1, len(y) - pos)
    steps = a.epochs * (len(y) // a.batch_size)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 2e-3, total_steps=steps)
    # Hard negatives: after half the epochs, negatives the model still scores high weigh
    # more (re-checked each epoch), so near-misses like "hey hero" are pushed down.
    hard = torch.ones(len(y))
    model.train()
    for epoch in range(a.epochs):
        if a.mine and epoch >= a.epochs // 2:
            model.eval()
            with torch.no_grad():
                chunks = [model(x[i : i + 8192]).squeeze(1) for i in range(0, len(y), 8192)]
                p_all = torch.cat(chunks)
            model.train()
            hard = torch.where((y == 0) & (p_all > 0.05), a.mine, 1.0)
            print(f"  {int((hard > 1).sum())} hard negatives")
        perm = torch.randperm(len(y))
        total = 0.0
        for i in range(0, len(y) - a.batch_size + 1, a.batch_size):
            idx = perm[i : i + a.batch_size]
            p = model(x[idx]).squeeze(1)
            t = y[idx]
            loss = nn.functional.binary_cross_entropy(p, t, reduction="none")
            loss = (loss * torch.where(t > 0, 1.0, w_neg) * hard[idx]).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            total += float(loss)
        print(f"epoch {epoch + 1}/{a.epochs} loss {total / max(1, len(y) // a.batch_size):.4f}")
    model.eval()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(model, torch.zeros(1, FEATURES, EMB), a.out, input_names=["x"],
                      output_names=["y"], opset_version=13, dynamo=False)  # fmt: skip
    import onnx

    m = onnx.load(a.out)
    m.ir_version = 8  # what onnxruntime-web 1.x reads
    onnx.save(m, a.out)
    print(f"wrote {a.out} ({Path(a.out).stat().st_size} bytes)")


def calibrate(a: argparse.Namespace) -> None:
    """Move the model's operating point to the browser's fixed 0.5: a score of a.threshold
    becomes 0.5 (sigmoid(z) -> sigmoid(z - logit(t))), so the app needs no per-model
    setting and a model you train yourself still means what openWakeWord's do."""
    import onnx
    from onnx import helper, numpy_helper

    m = onnx.load(a.model)
    g = m.graph
    sig = [n for n in g.node if n.op_type == "Sigmoid" and n.output[0] == g.output[0].name]
    if len(sig) != 1:
        raise SystemExit("expected the model to end in one Sigmoid")
    shift = float(np.log(a.threshold / (1 - a.threshold)))
    g.initializer.append(numpy_helper.from_array(np.array(shift, np.float32), "wake_shift"))
    g.node.insert(
        list(g.node).index(sig[0]),
        helper.make_node("Sub", [sig[0].input[0], "wake_shift"], ["wake_shifted"]),
    )
    sig[0].input[0] = "wake_shifted"
    onnx.checker.check_model(m)
    onnx.save(m, a.out)
    print(f"wrote {a.out}: a raw score of {a.threshold} is now 0.5")


# -- 4. evaluate ------------------------------------------------------------------------------
def evaluate(a: argparse.Namespace) -> None:
    import onnxruntime as ort

    rng = np.random.default_rng(a.seed + 1)
    p = Pipeline()
    wake = ort.InferenceSession(a.model)
    rirs = [read_wav(f) for f in sorted(Path(a.rirs).glob("*.wav"))] if a.rirs else []

    def scores(audio: np.ndarray) -> np.ndarray:
        emb = p.embeddings(audio)
        out = [float(wake.run(None, {"x": emb[k - FEATURES : k][None]})[0].ravel()[0])
               for k in range(FEATURES, len(emb) + 1)]  # fmt: skip
        return np.array(out[5:])  # the browser ignores its first five predictions

    pos = sorted(Path(a.positive).glob("*.wav"))[: a.max]
    hits = 0
    for f in pos:
        clip = np.concatenate([np.zeros(int(1.5 * RATE)), read_wav(f), np.zeros(RATE // 2)])
        hits += bool((scores(_augment(rng, clip.astype(np.float32), rirs)) > a.threshold).any())
    # Negatives as one long stream, with a 2 s pause after each wake (as the app does).
    stream = [np.zeros(RATE)]
    for f in sorted(Path(a.negative).glob("*.wav"))[: a.max_neg]:
        stream += [_augment(rng, read_wav(f), rirs), np.zeros(int(rng.uniform(0.1, 0.6) * RATE))]
    audio = np.concatenate(stream).astype(np.float32)
    s = scores(audio)
    wakes, last = 0, -999
    for i, v in enumerate(s):
        if v > a.threshold and i - last > 25:
            wakes, last = wakes + 1, i
    hours = len(audio) / RATE / 3600
    result = {
        "threshold": a.threshold,
        "wake_rate": round(hits / max(1, len(pos)), 3),
        "positives": len(pos),
        "false_wakes": wakes,
        "negative_hours": round(hours, 2),
        "false_wakes_per_hour": round(wakes / max(hours, 1e-9), 2),
    }
    print(json.dumps(result))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="step", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--psg", required=True, help="piper-sample-generator clone")
    g.add_argument("--texts", required=True, help="one phrase per line")
    g.add_argument("--out", required=True)
    g.add_argument("--n", type=int, required=True)
    g.add_argument("--speakers", default="0-819", help="training speakers; 820-903 held out")
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--batch", type=int, default=8)
    g.add_argument("--threads", type=int, default=4)
    f = sub.add_parser("features")
    f.add_argument("--positive", required=True)
    f.add_argument("--negative", required=True)
    f.add_argument("--rirs", help="room impulse responses (WAV, 16 kHz)")
    f.add_argument("--out", required=True)
    f.add_argument("--repeats", type=int, default=2)
    f.add_argument("--max", type=int, default=100_000)
    f.add_argument("--max-neg", type=int, default=100_000)
    f.add_argument("--noise-minutes", type=int, default=20)
    f.add_argument("--seed", type=int, default=0)
    t = sub.add_parser("train")
    t.add_argument("data", nargs="+")
    t.add_argument("--out", required=True)
    t.add_argument("--epochs", type=int, default=30)
    t.add_argument("--batch-size", type=int, default=512)
    t.add_argument("--neg-weight", type=float, default=4.0)
    t.add_argument("--dropout", type=float, default=0.3)
    t.add_argument("--weight-decay", type=float, default=1e-2)
    t.add_argument("--mine", type=float, default=10.0, help="weight of hard negatives; 0: off")
    t.add_argument("--seed", type=int, default=0)
    c = sub.add_parser("calibrate")
    c.add_argument("--model", required=True)
    c.add_argument("--threshold", type=float, required=True)
    c.add_argument("--out", required=True)
    e = sub.add_parser("evaluate")
    e.add_argument("--model", required=True)
    e.add_argument("--positive", required=True)
    e.add_argument("--negative", required=True)
    e.add_argument("--rirs")
    e.add_argument("--threshold", type=float, default=0.5)
    e.add_argument("--max", type=int, default=100_000)
    e.add_argument("--max-neg", type=int, default=100_000)
    e.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    steps = {"generate": generate, "features": features, "train": train}
    steps |= {"calibrate": calibrate, "evaluate": evaluate}
    steps[a.step](a)


if __name__ == "__main__":
    main()
