# Vero favicon kit

Ready-made icon (no AI generation needed): `favicon.svg` plus all PNG sizes, `favicon.ico` and `site.webmanifest`.
Preview: `preview.png`. Prompts for AI generators: `FAVICON_PROMPT.md`.

## Next.js (App Router)
1. Delete the old Node.js `app/favicon.ico` (and any `public/favicon.ico`).
2. Copy these files into `app/`, renaming as shown:
   - `favicon.ico` → `app/favicon.ico`
   - `favicon.svg` → `app/icon.svg`
   - `apple-touch-icon.png` → `app/apple-icon.png`
3. Copy `icon-192.png`, `icon-512.png`, `icon-maskable-512.png` and `site.webmanifest` into `public/`.
4. In `app/layout.tsx` add: `export const metadata = { manifest: "/site.webmanifest" }`
5. Hard refresh (Ctrl+Shift+R). Browsers cache favicons heavily.

## Plain HTML / any other framework
Put all files in your public/static root, then add to `<head>`:
```html
<link rel="icon" href="/favicon.ico" sizes="48x48">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="manifest" href="/site.webmanifest">
<meta name="theme-color" content="#4F46E5">
```
