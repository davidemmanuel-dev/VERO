# Vero Favicon — AI Image Prompts

Tip: a favicon is viewed at 16–32px. Generate at 1024×1024, pick the **simplest** result, then vectorize it (vectorizer.ai) or send it to Claude to redraw as SVG.

## Master prompt (ChatGPT / DALL·E, Ideogram, Leonardo, Midjourney)
```
Minimal app icon and favicon for "Vero", a secure personal AI assistant.
A bold geometric white letter "V" monogram, centered, filling about 70% of
a rounded-square tile (squircle, soft 22% corner radius). Thick uniform
strokes, flat vector style, crisp clean edges. A tiny four-point sparkle
sits inside the notch of the V, suggesting intelligence. Background: smooth
diagonal gradient from deep indigo #4F46E5 to violet #7C3AED. Premium,
modern, trustworthy, like a top-tier tech brand icon. Pure flat design,
no shadows, no 3D, no text other than the V. Must stay readable at 16x16
pixels. Plain white backdrop around the tile, 1:1 square.
```

## Variation A — Security shield
```
Minimal favicon for "Vero" AI: a bold white "V" whose outer shape forms a
subtle shield silhouette, on a rounded-square indigo-to-violet gradient tile
(#4F46E5 to #7C3AED). Flat vector, thick strokes, high contrast, no text,
no shadows, readable at 16px. 1:1.
```

## Variation B — Abstract spark
```
Minimal favicon for "Vero" AI: two thick white strokes meeting at the bottom
to form a "V", with the tip glowing into a small four-point star. Rounded
square tile, deep indigo #4F46E5 to violet #7C3AED gradient. Flat vector
logo mark, geometric, balanced negative space, no text, no shadows. 1:1.
```

## Variation C — Dark premium
```
Minimal favicon for "Vero" AI: bold geometric "V" monogram in a
violet-to-indigo gradient (#7C3AED to #4F46E5) on a near-black rounded-square
tile (#0B0B12). Flat vector, thick strokes, crisp edges, no text, no glow
effects, readable at 16px. 1:1.
```

## Negative prompt (Leonardo / Stable Diffusion / Ideogram)
```
text, words, letters other than V, watermark, signature, photo, realistic,
3D render, bevel, drop shadow, glossy, thin lines, fine detail, clutter,
multiple logos, mockup, hands, people, blurry, noisy, low contrast
```

## Per-tool tips
- **Midjourney:** add `--ar 1:1 --style raw --v 7 --no text,shadow,3d`
- **ChatGPT:** add "Give me a flat vector-style icon, no mockup, just the icon on white."
- **Ideogram:** choose the **Design** style, aspect 1:1, magic prompt OFF.
- **Leonardo:** use a flat/vector or logo preset and paste the negative prompt.

## How to pick the winner
1. Shrink it to 16×16. Can you still see a V? If not, reject it.
2. Is it 2 colours plus white at most? Reject busy ones.
3. Does it look good on both white and dark browser tabs?
4. Vectorize it, then export with the same sizes as in this folder.
