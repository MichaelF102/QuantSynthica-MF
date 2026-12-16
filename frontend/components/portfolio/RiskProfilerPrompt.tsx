import Link from "next/link";
import { ArrowRight, Bot, Sparkles } from "lucide-react";
import { btnPrimary } from "@/components/ui/ui";
import { cn } from "@/lib/utils";

/** A friendly nudge from an empty portfolio page to the Risk Profiler: a bot avatar asking the opening question. */
export function RiskProfilerPrompt() {
  return (
    <div className="mx-auto flex w-full max-w-2xl items-start gap-3 sm:gap-4">
      <div className="relative shrink-0" aria-hidden>
        <div className="flex h-11 w-11 items-center justify-center rounded-full bg-gradient-to-br from-blue-500 to-indigo-600 text-white shadow-lg shadow-blue-600/30 ring-2 ring-blue-500/20 sm:h-12 sm:w-12">
          <Bot className="h-6 w-6" />
        </div>
        <span className="absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2 border-panel bg-up" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wider text-faint">Portfolio guide</div>
        <div className="rounded-2xl rounded-tl-sm border border-accent/30 bg-accent/10 px-4 py-3 sm:px-5 sm:py-4">
          <p className="text-base font-semibold text-strong">Not sure where to start?</p>
          <p className="mt-1 text-sm leading-relaxed text-fg">
            Answer five quick questions: when you need the money, how you would handle a market fall, and a little about your savings.
            I will suggest a model portfolio of Direct Growth funds that matches your risk, ready to open and analyse here.
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <Link href="/portfolio/designer" className={cn(btnPrimary, "px-4 py-2 text-sm")}>
              <Sparkles className="h-4 w-4" /> Find my risk profile <ArrowRight className="h-4 w-4" />
            </Link>
            <span className="text-[11px] text-muted">About a minute · a model portfolio, not investment advice</span>
          </div>
        </div>
      </div>
    </div>
  );
}
