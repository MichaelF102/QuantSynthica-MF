"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { ClipboardList, Loader2, Sparkles } from "lucide-react";
import { Panel, btnPrimary, inputCls } from "@/components/ui/ui";
import type { DesignerOptions } from "@/lib/api";
import { cn } from "@/lib/utils";

/** The questions, the selection rule and an optional amount. Scoring happens on the server; this only builds the page URL. */
export function RiskQuestionnaire({ options, initial }: {
  options: DesignerOptions;
  initial: { answers: (number | null)[]; rule: string; amount: string };
}) {
  const router = useRouter();
  // The page re-renders on the server, which calls the API; a sleeping API can take up to a minute, so show that work is under way.
  const [pending, startTransition] = useTransition();
  const [answers, setAnswers] = useState<(number | null)[]>(options.questions.map((_, i) => initial.answers[i] ?? null));
  const [rule, setRule] = useState(options.rules.some((r) => r.key === initial.rule) ? initial.rule : options.rules[0].key);
  const [amount, setAmount] = useState(initial.amount);
  const done = answers.filter((a) => a !== null).length;
  const amountOk = amount.trim() === "" || (Number(amount) > 0 && Number(amount) <= 1e10);
  const ready = done === options.questions.length && amountOk;

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    const q = new URLSearchParams({ answers: answers.join(","), rule });
    if (amount.trim()) q.set("amount", String(Math.round(Number(amount))));
    startTransition(() => router.push(`/portfolio/designer?${q.toString()}#result`));
  };

  return (
    <Panel icon={ClipboardList} title="Your risk profile" description={`Answer ${options.questions.length} questions; a short horizon or selling in a fall caps the profile`}
      info="Each answer carries points; the total places you on a five-step ladder from Conservative to Aggressive. Some answers cap the result, whatever the total.">
      <form onSubmit={submit} className="space-y-4">
        <ol className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {options.questions.map((q, qi) => (
            <li key={q.key}>
              <fieldset>
                <legend className="mb-1.5 text-xs font-semibold text-strong"><span className="mr-1.5 font-mono text-faint">{qi + 1}.</span>{q.text}</legend>
                <div className="flex flex-wrap gap-1.5">
                  {q.options.map((o, oi) => {
                    const sel = answers[qi] === oi;
                    return (
                      <label key={o} className="relative cursor-pointer">
                        <input type="radio" name={q.key} value={oi} checked={sel} className="peer sr-only"
                          onChange={() => setAnswers((a) => a.map((x, i) => (i === qi ? oi : x)))} />
                        <span className={cn("inline-block rounded-lg border px-2.5 py-1.5 text-xs transition-colors peer-focus-visible:ring-1 peer-focus-visible:ring-blue-500/70",
                          sel ? "border-accent bg-accent/10 font-medium text-strong" : "border-line-strong/60 text-muted hover:border-line-strong hover:text-strong")}>
                          {o}
                        </span>
                      </label>
                    );
                  })}
                </div>
              </fieldset>
            </li>
          ))}
        </ol>
        <div className="flex flex-wrap items-end gap-4 border-t border-line pt-4">
          <fieldset>
            <legend className="mb-1 text-xs text-muted">How to choose funds in each building block</legend>
            <div className="flex items-center rounded-lg border border-line bg-panel p-0.5">
              {options.rules.map((r) => (
                <label key={r.key} className="relative cursor-pointer" title={r.description}>
                  <input type="radio" name="rule" value={r.key} checked={rule === r.key} onChange={() => setRule(r.key)} className="peer sr-only" />
                  <span className={cn("inline-block rounded px-2.5 py-1 text-[11px] peer-focus-visible:ring-1 peer-focus-visible:ring-blue-500/70",
                    rule === r.key ? "bg-blue-600 font-semibold text-white shadow-sm" : "font-medium text-muted hover:text-strong")}>{r.label}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <label className="flex flex-col gap-1 text-xs">
            <span className="text-muted">Amount to invest (₹, optional)</span>
            {/* step="any": with a step the browser silently blocks submitting amounts that are not exact multiples. Range is checked above. */}
            <input type="number" inputMode="numeric" min={1} step="any" placeholder="e.g. 500000" value={amount} onChange={(e) => setAmount(e.target.value)}
              className={cn(inputCls, "w-40 font-mono", !amountOk && "border-down")} aria-invalid={!amountOk} />
          </label>
          <button type="submit" disabled={!ready || pending} className={btnPrimary} aria-busy={pending}>
            {pending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />} {pending ? "Designing…" : "Design my portfolio"}
          </button>
          <span className={cn("text-[11px]", pending ? "text-accent" : "text-faint")} aria-live="polite">
            {pending ? "Building your portfolio from real NAV history. The first request after a quiet period can take up to a minute."
              : done < options.questions.length ? `${done} of ${options.questions.length} answered` : !amountOk ? "Enter a positive amount up to ₹1,000 crore, or leave it empty" : "Ready"}
          </span>
        </div>
      </form>
    </Panel>
  );
}
