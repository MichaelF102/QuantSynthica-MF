import Link from "next/link";
import { ArrowRight, BookOpen, Gauge, Layers, ListChecks, PieChart, ShieldCheck } from "lucide-react";
import { Banner, BarRow, EmptyState, PageHeader, Panel, StatTile } from "@/components/ui/ui";
import { Caveats, ScorePill, TH } from "@/components/quant/QuantUi";
import { ProfileLinkLabel } from "@/components/portfolio/ProfileLinkLabel";
import { RiskQuestionnaire } from "@/components/portfolio/RiskQuestionnaire";
import type { SP } from "@/components/portfolio/server";
import { ApiError, api, type DesignResult, type DesignRiskCheck, type DesignerOptions } from "@/lib/api";
import { encode } from "@/lib/portfolio-url";
import { crore, dash, fmtInt, fmtPct, tone } from "@/lib/format";
import { cn } from "@/lib/utils";

const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
const rupees = (v: number | null | undefined) => (v === null || v === undefined ? dash : `₹${fmtInt(v)}`);
const STATUS = {
  within: { text: "Within the target range", cls: "border-up/40 bg-up/15 text-up" },
  above: { text: "Above the target range", cls: "border-warn/40 bg-warn/15 text-warn" },
  below: { text: "Below the target range", cls: "border-warn/40 bg-warn/15 text-warn" },
} as const;
// Series palette in its fixed order (DESIGN.md §4.4): blue, green, amber, purple, red.
const SLEEVE_COLOR: Record<string, string> = {
  short_debt: "bg-[#2563EB]", core_bonds: "bg-[#16A34A]", large_cap: "bg-[#D97706]", diversified: "bg-[#7C3AED]", mid_small: "bg-[#DC2626]",
};

export default async function DesignerPage({ searchParams }: { searchParams: SP }) {
  const sp = await searchParams;
  const rawAnswers = first(sp.answers);
  const answers = rawAnswers ? rawAnswers.split(",").map((x) => (/^\d+$/.test(x) ? Number(x) : NaN)) : null;
  const profileKey = first(sp.profile);
  const rule = first(sp.rule) ?? "established";
  const amountRaw = first(sp.amount) ?? "";
  const amount = amountRaw && Number(amountRaw) > 0 ? Number(amountRaw) : undefined;

  let options: DesignerOptions | null = null;
  let r: DesignResult | null = null;
  let error: string | null = null;
  try { options = await api.designerOptions(); } catch { error = "The risk profiler could not be loaded. Please try again shortly."; }
  if (options && (answers || profileKey)) {
    try {
      r = await api.design({ ...(answers ? { answers: answers.map((x) => (Number.isFinite(x) ? x : -1)) } : { profile: profileKey }), selection: rule, ...(amount ? { amount } : {}) });
    } catch (e) { error = e instanceof ApiError ? e.message : "Could not design the portfolio."; }
  }
  const holdings = r ? r.holdings.map((h) => ({ scheme_id: h.scheme_id, weight: h.weight_pct })) : [];
  const p = encode(holdings);
  const keep = new URLSearchParams({ rule, ...(amount ? { amount: String(amount) } : {}) }).toString();

  return (
    <>
      <PageHeader title="Risk" accent="Profiler" subtitle="PORTFOLIOS"
        description="Answer five questions to find your risk profile, and get a model portfolio of Direct Growth funds built for it by published rules. Every figure is from the funds' real NAV history; nothing is forecast." />
      {error && <Banner tone="down">{error}</Banner>}
      {options && (
        <RiskQuestionnaire options={options}
          initial={{ answers: answers?.map((x) => (Number.isFinite(x) ? x : null)) ?? [], rule, amount: amount ? String(amount) : "" }} />
      )}
      {r && <Result r={r} p={p} />}
      {options && <ProfileLadder options={options} active={r?.profile.key} keep={keep} />}
      {options && !r && !error && (
        <Panel><EmptyState icon={Layers} title="No portfolio designed yet" hint="Answer the questions above, or pick a profile from the ladder." /></Panel>
      )}
    </>
  );
}

function Result({ r, p }: { r: DesignResult; p: string }) {
  const rc = r.risk_check;
  const quiz = r.questionnaire;
  const houses = new Set(r.holdings.map((h) => h.amc)).size;
  const hasAmount = r.amount !== null;
  return (
    <div id="result" className="scroll-mt-20 space-y-6">
      <Banner tone="accent">
        <span><strong className="font-semibold">Model portfolio, not investment advice.</strong> Built by fixed rules from your answers; it does not know your taxes, other investments or goals. Past risk does not cap future losses.</span>
      </Banner>
      {quiz && quiz.caps_applied.length > 0 && (
        <Banner tone="warn">
          <span>Your answers scored {quiz.score} of {quiz.max_score}, which on its own points to a riskier profile. It was lowered to {r.profile.label}: {quiz.caps_applied.join(" ")}</span>
        </Banner>
      )}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
        <StatTile label="Risk profile" value={r.profile.label} sub={quiz ? `score ${quiz.score} of ${quiz.max_score}` : "chosen directly"} />
        <StatTile label="Equity / debt" value={`${Math.round(r.profile.equity_pct)} / ${Math.round(r.profile.debt_pct)}`} sub={`horizon ${r.profile.horizon}`} />
        <StatTile label="Funds" value={String(r.holdings.length)} sub={`from ${houses} fund house${houses === 1 ? "" : "s"}`} />
        <StatTile label="Volatility (3Y)" value={fmtPct(rc.volatility_pct, 1, false)} valueClass={rc.status === "within" ? "text-up" : rc.available ? "text-warn" : undefined}
          sub={`target ${r.profile.vol_band.low}% to ${r.profile.vol_band.high}%`} />
        <StatTile label="Max drawdown (3Y)" value={fmtPct(rc.max_drawdown_pct, 1)} valueClass="text-down" sub={rc.max_drawdown_full_pct != null ? `${fmtPct(rc.max_drawdown_full_pct, 1)} over all history` : undefined} />
        <StatTile label="Return (3Y CAGR)" value={fmtPct(rc.cagr_pct, 1)} valueClass={tone(rc.cagr_pct)} sub="past, not a forecast" />
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Panel className="lg:col-span-5" icon={PieChart} title="Allocation" description={`${r.profile.label}: how the money is split across building blocks`}
          info="Each risk profile is a fixed split across five building blocks of fund categories. More equity means more growth potential and deeper falls.">
          {r.sleeves.map((s) => (
            <div key={s.key} title={s.role}>
              <BarRow label={s.label} value={s.weight_pct} max={100} text={`${s.weight_pct.toFixed(1)}%`} color={SLEEVE_COLOR[s.key] ?? "bg-accent"} labelClass="w-36 sm:w-44" />
            </div>
          ))}
          <ul className="mt-3 space-y-1 border-t border-line pt-3 text-[11px] text-muted">
            {r.sleeves.map((s) => <li key={s.key}><span className="font-medium text-fg">{s.label}</span>: {s.role}</li>)}
          </ul>
        </Panel>
        <Panel className="lg:col-span-7" icon={Gauge} tone={rc.status === "within" ? "up" : "warn"} title="Risk check"
          description="How volatile this exact mix has been, rebalanced monthly, against the profile's target range"
          info="Annualised volatility of daily returns over the last three years of the funds' common history. The target range is part of the profile's definition, not an estimate.">
          <RiskCheck rc={rc} band={r.profile.vol_band} />
        </Panel>
      </div>

      <Panel icon={ListChecks} title="Suggested funds" description={`${r.selection.label}, one fund house per fund where possible`}
        info={r.selection.description}
        right={<div className="flex flex-wrap justify-end gap-x-3 gap-y-1">
          {[["Open in Portfolio Builder", "/portfolio/builder"], ["Stress test", "/portfolio/stress-testing"], ["SIP simulator", "/portfolio/sip-swp"]].map(([label, href]) => (
            <Link key={href} href={`${href}?p=${p}`} className="group inline-flex items-center gap-1 text-[11px] font-medium text-accent hover:text-blue-300">
              {label} <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-0.5" />
            </Link>
          ))}
        </div>}>
        <div className="w-full overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-line">
                <th className={TH}>Fund</th><th className={TH}>Building block</th><th className={TH}>Category</th><th className={TH}>Fund house</th>
                <th className={`${TH} text-right`}>Weight</th>{hasAmount && <th className={`${TH} text-right`}>Amount</th>}
                <th className={`${TH} text-right`}>Size</th><th className={`${TH} text-right`}>History</th>
                <th className={`${TH} text-right`}>3Y return</th><th className={`${TH} text-right`}>3Y volatility</th><th className={`${TH} text-right`}>Max DD (3Y)</th>
                <th className={`${TH} text-center`}>Score</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/50">
              {r.holdings.map((h) => (
                <tr key={h.scheme_id} className="transition-colors hover:bg-hover">
                  <td className="max-w-[280px] truncate px-2 py-2 font-medium text-fg"><Link href={`/funds/${h.scheme_id}`} className="hover:text-accent" title={h.name}>{h.name}</Link></td>
                  <td className="whitespace-nowrap px-2 py-2 text-muted">{h.sleeve_label}</td>
                  <td className="whitespace-nowrap px-2 py-2 text-muted">{h.category}</td>
                  <td className="max-w-[180px] truncate px-2 py-2 text-muted" title={h.amc}>{h.amc}</td>
                  <td className="px-2 py-2 text-right font-mono font-semibold text-strong">{h.weight_pct.toFixed(1)}%</td>
                  {hasAmount && <td className="whitespace-nowrap px-2 py-2 text-right font-mono">{rupees(h.amount)}</td>}
                  <td className="whitespace-nowrap px-2 py-2 text-right font-mono">{crore(h.aum)}</td>
                  <td className="whitespace-nowrap px-2 py-2 text-right font-mono">{h.years.toFixed(1)}y</td>
                  <td className={cn("px-2 py-2 text-right font-mono", tone(h.ret_3y))}>{fmtPct(h.ret_3y, 1)}</td>
                  <td className="px-2 py-2 text-right font-mono">{fmtPct(h.vol_3y, 1, false)}</td>
                  <td className="px-2 py-2 text-right font-mono text-down">{fmtPct(h.max_dd_3y, 1)}</td>
                  <td className="px-2 py-2 text-center"><ScorePill v={h.composite} /></td>
                </tr>
              ))}
            </tbody>
            {hasAmount && (
              <tfoot><tr className="border-t border-line font-semibold">
                <td className="px-2 py-2 text-fg" colSpan={4}>Total</td>
                <td className="px-2 py-2 text-right font-mono">100.0%</td>
                <td className="whitespace-nowrap px-2 py-2 text-right font-mono">{rupees(r.amount)}</td>
                <td colSpan={6} />
              </tr></tfoot>
            )}
          </table>
        </div>
        <p className="mt-2 text-[11px] text-faint">Size is net assets from the latest QuantSynthica data snapshot. The score ranks a fund within its peer group; it has no demonstrated power to predict returns.</p>
      </Panel>

      {r.notes.length > 0 && <Banner tone="warn"><ul className="space-y-1">{r.notes.map((n) => <li key={n}>{n}</li>)}</ul></Banner>}

      <Panel icon={BookOpen} title="How this was built" description={`Method ${r.version}`}>
        <ol className="mb-3 list-decimal space-y-1 pl-4 text-xs text-fg">
          <li>Your answers give a score; the score places you on the five-step profile ladder below. A short horizon or selling in a fall caps the profile.</li>
          <li>The profile fixes the split across building blocks. Blocks of 15% or more hold two or three funds, so no single fund carries a large share.</li>
          <li>{r.selection.description}</li>
          <li>Only Direct Growth schemes with a confirmed link to official NAV records and at least five years of history are used (three if a block has too few).</li>
          <li>The risk check rebuilds the mix from real NAVs, rebalanced monthly, and compares its volatility with the profile&rsquo;s target range.</li>
        </ol>
        <Caveats items={r.caveats} />
      </Panel>
    </div>
  );
}

function RiskCheck({ rc, band }: { rc: DesignRiskCheck; band: { low: number; high: number } }) {
  if (!rc.available || rc.volatility_pct === undefined || !rc.status) {
    return <EmptyState icon={ShieldCheck} title="Risk check not available" hint={rc.reason ?? "The selected funds do not share enough history."} />;
  }
  const scale = Math.max(20, Math.ceil((Math.max(band.high, rc.volatility_pct) + 2) / 5) * 5);
  const at = (v: number) => `${Math.min(100, (v / scale) * 100)}%`;
  const st = STATUS[rc.status];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className={cn("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[11px] font-bold uppercase tracking-wider", st.cls)}>
          <ShieldCheck className="h-3.5 w-3.5" /> {st.text}
        </span>
        <span className="text-[11px] text-muted">{rc.window?.start} to {rc.window?.end} ({rc.window?.years} years)</span>
      </div>
      <div aria-label={`Volatility ${rc.volatility_pct.toFixed(1)}%, target ${band.low}% to ${band.high}%`} role="img">
        <div className="relative h-3 rounded bg-raised">
          <div className="absolute inset-y-0 rounded bg-up/25" style={{ left: at(band.low), width: `calc(${at(band.high)} - ${at(band.low)})` }} />
          <div className="absolute -top-1 h-5 w-1 rounded bg-strong" style={{ left: `calc(${at(rc.volatility_pct)} - 2px)` }} />
        </div>
        <div className="mt-1 flex justify-between font-mono text-[10px] text-faint"><span>0%</span><span>annualised volatility</span><span>{scale}%</span></div>
      </div>
      <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
        {[
          ["Volatility", fmtPct(rc.volatility_pct, 1, false), ""],
          ["Target range", `${band.low}% to ${band.high}%`, ""],
          ["Worst 12 months", fmtPct(rc.worst_12m_return_pct, 1), "text-down"],
          ["Max drawdown, all history", fmtPct(rc.max_drawdown_full_pct, 1), "text-down"],
        ].map(([k, v, c]) => (
          <div key={k}><dt className="text-[10px] text-muted">{k}</dt><dd className={cn("font-mono text-sm font-semibold text-strong", c)}>{v}</dd></div>
        ))}
      </dl>
      <p className="text-[11px] text-faint">
        Common history {rc.full_history?.start} to {rc.full_history?.end}. Worst 12 months and the all-history drawdown show what this mix has already lived through; future falls can be larger.
      </p>
    </div>
  );
}

function ProfileLadder({ options, active, keep }: { options: DesignerOptions; active?: string; keep: string }) {
  return (
    <Panel icon={Layers} title="Risk profile ladder" description="Pick a profile directly to skip the questions"
      info="Target volatility is the range of annualised volatility each profile is designed for. It is a definition, not a promise.">
      <div className="w-full overflow-x-auto">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-line">
              <th className={TH}>Profile</th><th className={TH}>For</th><th className={TH}>Horizon</th>
              <th className={`${TH} text-right`}>Equity</th><th className={`${TH} text-right`}>Debt</th><th className={`${TH} text-right`}>Target volatility</th><th className={`${TH} relative`}><span className="sr-only">Action</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line/50">
            {options.profiles.map((pr) => (
              <tr key={pr.key} className={cn("transition-colors hover:bg-hover", pr.key === active && "bg-accent/10")} aria-current={pr.key === active ? "true" : undefined}>
                <td className="whitespace-nowrap px-2 py-2 font-semibold text-strong">{pr.label}</td>
                <td className="min-w-[220px] px-2 py-2 text-muted">{pr.description}</td>
                <td className="whitespace-nowrap px-2 py-2 text-muted">{pr.horizon}</td>
                <td className="px-2 py-2 text-right font-mono">{pr.equity_pct}%</td>
                <td className="px-2 py-2 text-right font-mono">{pr.debt_pct}%</td>
                <td className="whitespace-nowrap px-2 py-2 text-right font-mono">{pr.vol_band.low}% to {pr.vol_band.high}%</td>
                <td className="whitespace-nowrap px-2 py-2 text-right">
                  {pr.key === active ? <span className="text-[11px] text-faint">Shown above</span> : (
                    <Link href={`/portfolio/designer?profile=${pr.key}&${keep}#result`} className="text-[11px] font-medium text-accent hover:text-blue-300"><ProfileLinkLabel /></Link>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
