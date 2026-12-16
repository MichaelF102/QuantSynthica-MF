"use client";

import { useLinkStatus } from "next/link";
import { Loader2 } from "lucide-react";

/** Label for a ladder link; shows progress while the page builds the portfolio (the API can take up to a minute to wake). */
export function ProfileLinkLabel() {
  const { pending } = useLinkStatus();
  return pending
    ? <span className="inline-flex items-center gap-1" aria-live="polite"><Loader2 className="h-3 w-3 animate-spin" /> Designing…</span>
    : <>Use this profile</>;
}
