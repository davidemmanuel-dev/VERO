"use client";

import { useEffect, useRef } from "react";

/**
 * Shared behaviour for Vero's dialogs (panels opened from the sidebar, Settings, Share...):
 * - Escape closes the dialog, even when focus is still on the button that opened it.
 *   Only the top-most dialog closes, and a handler that already used the key
 *   (preventDefault, as the shortcut recorder does) wins.
 * - Focus moves into the dialog when it opens, so keyboard and screen reader users land
 *   in it, and goes back to where it was when it closes.
 *
 * Put the returned ref on the element with role="dialog", and mark it aria-modal="true".
 */
export function useDialog<T extends HTMLElement = HTMLDivElement>(onClose: () => void) {
  const ref = useRef<T>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    const el = ref.current;
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (el && !el.contains(document.activeElement)) {
      const first = el.querySelector<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      first?.focus({ preventScroll: true });
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || !el) return;
      const open = document.querySelectorAll('[role="dialog"][aria-modal="true"]');
      if (open[open.length - 1] !== el) return;
      e.preventDefault();
      close.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (before && before.isConnected) before.focus({ preventScroll: true });
    };
  }, []);

  return ref;
}
