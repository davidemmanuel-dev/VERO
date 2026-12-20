"use client";

import type { ReactNode } from "react";
import { useDialog } from "@/lib/useDialog";

/** The outer layer of a small dialog that has no component of its own: Escape closes it
 * and focus moves into it (see useDialog). */
export default function DialogRoot({
  label,
  onClose,
  className,
  children,
}: {
  label: string;
  onClose: () => void;
  className: string;
  children: ReactNode;
}) {
  const ref = useDialog(onClose);
  return (
    <div ref={ref} className={className} role="dialog" aria-modal="true" aria-label={label}>
      {children}
    </div>
  );
}
