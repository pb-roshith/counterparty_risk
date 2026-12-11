import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { ChevronDown, ChevronUp, Network, Play } from "lucide-react";

import type { WorkoutStep } from "@/types/risk";
import { cn } from "@/lib/utils";
import { graphRiskStyle, riskStyle } from "@/lib/risk";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ProvenanceTag, RiskBadge } from "@/components/common/primitives";
import { useAppState } from "@/state/app-state";
import { fetchSenzingWhy, type SenzingFeatureScore, type SenzingWhy } from "@/lib/api";

const kindLabel: Record<string, string> = {
  RISK: "Risk detail",
  RELATIONSHIP: "Relationship detail",
  ENTITY: "Entity detail",
  EVIDENCE: "Evidence detail",
  ACTION: "Action detail",
  ASSET: "Asset detail",
};

const actionIcon = (label: string) => {
  if (label.toLowerCase().includes("graph")) return Network;
  return Play;
};

/** One workout line; steps with `children` get an up/down arrow that reveals the next level of working. */
export function WorkoutItem({ step, index, className }: { step: WorkoutStep; index: number; className?: string }) {
  const [open, setOpen] = useState(false);
  const children = step.children ?? [];
  return (
    <li className={cn("rounded-md border px-3 py-2", className)}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[11px] font-medium text-muted-foreground">
            <span className="num mr-1.5">{index + 1}.</span>{step.label}
          </p>
          {(step.work !== "" || step.result !== "") && (
            <p className="num mt-0.5 break-words text-[13px] leading-relaxed text-foreground">
              {step.work}{step.result !== "" && <> = <span className="font-semibold">{step.result}</span></>}
            </p>
          )}
        </div>
        {children.length > 0 && (
          <button
            type="button"
            aria-expanded={open}
            aria-label={open ? `Hide working for ${step.label}` : `Show working for ${step.label}`}
            title={open ? "Hide working" : "Show working"}
            onClick={() => setOpen((value) => !value)}
            className="mt-0.5 shrink-0 rounded border border-border p-0.5 text-muted-foreground hover:bg-surface-muted hover:text-foreground"
          >
            {open ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}
          </button>
        )}
      </div>
      {open && (
        <ol className="mt-2 space-y-2 border-l-2 border-border pl-2">
          {children.map((child, i) => (
            <WorkoutItem key={`${child.label}-${i}`} step={child} index={i} className="border-border/70 bg-surface" />
          ))}
        </ol>
      )}
    </li>
  );
}

/** A titled card whose body folds away behind a chevron. */
function Collapsible({ title, summary, defaultOpen = true, children }: {
  title: string; summary?: React.ReactNode; defaultOpen?: boolean; children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section aria-label={title} className="overflow-hidden rounded-lg border border-border bg-surface">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center justify-between gap-3 bg-surface-muted px-3 py-2.5 text-left hover:bg-surface-muted/70"
      >
        <span className="min-w-0">
          <span className="label-caps block">{title}</span>
          {summary && <span className="mt-0.5 block truncate text-sm font-medium text-foreground">{summary}</span>}
        </span>
        {open ? <ChevronUp className="size-4 shrink-0 text-muted-foreground" /> : <ChevronDown className="size-4 shrink-0 text-muted-foreground" />}
      </button>
      {open && <div className="space-y-3 border-t border-border px-3 py-3">{children}</div>}
    </section>
  );
}

const matchLevelStyle: Record<string, string> = {
  RESOLVED: "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  POSSIBLY_SAME: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  POSSIBLY_RELATED: "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
};

const titleCase = (value: string) => value.toLowerCase().replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

function MatchLevelBadge({ level }: { level: string | null }) {
  if (!level) return null;
  return (
    <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", matchLevelStyle[level] ?? "border-border text-muted-foreground")}>
      {titleCase(level)}
    </span>
  );
}

/** The Senzing match key (+NAME+ADDRESS-DOB) as chips: + for features that agree, - for ones that conflict. */
function MatchKey({ value }: { value: string | null }) {
  const tokens = (value ?? "").match(/[+-][A-Z_]+/g) ?? [];
  if (!tokens.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {tokens.map((token) => (
        <span
          key={token}
          className={cn(
            "rounded-md border px-1.5 py-0.5 text-[11px] font-medium",
            token.startsWith("+")
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
              : "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300",
          )}
        >
          {titleCase(token.slice(1))}
        </span>
      ))}
    </div>
  );
}

function FeatureScores({ scores }: { scores: SenzingFeatureScore[] }) {
  if (!scores.length) return null;
  return (
    <ul className="space-y-2.5">
      {scores.map((item, i) => {
        const score = Math.max(0, Math.min(100, item.score ?? 0));
        return (
          <li key={`${item.feature}-${i}`} className="text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-foreground">{titleCase(item.feature)}</span>
              {item.score != null && <span className="num font-semibold text-foreground">{item.score}</span>}
            </div>
            {item.score != null && (
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-border/60">
                <div className={cn("h-full rounded-full", score >= 80 ? "bg-emerald-500" : score >= 50 ? "bg-amber-500" : "bg-rose-500")} style={{ width: `${score}%` }} />
              </div>
            )}
            {(item.inbound || item.candidate) && (
              <p className="mt-1 break-words text-muted-foreground">
                {item.inbound}
                {item.inbound && item.candidate && <span className="mx-1.5 text-foreground">↔</span>}
                {item.candidate}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** Senzing "why entities": why the two entities of a relationship are related, fetched on open. */
function SenzingWhyEntity({ pair }: { pair: [string, string] }) {
  const [result, setResult] = useState<SenzingWhy | null | undefined>();
  const [error, setError] = useState<string | null>(null);
  const [a, b] = pair;

  useEffect(() => {
    const controller = new AbortController();
    void fetchSenzingWhy(a, b, controller.signal).then(setResult, (cause: unknown) => {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Unable to load the Senzing explanation.");
    });
    return () => controller.abort();
  }, [a, b]);

  if (error) return <p className="rounded-md border border-border px-3 py-2 text-xs text-muted-foreground">{error}</p>;
  if (result === undefined) return <p role="status" className="text-xs text-muted-foreground">Loading Senzing explanation…</p>;
  if (!result) return null;
  return (
    <Collapsible title="Why entity · Senzing" summary={<MatchLevelBadge level={result.match_level} />}>
      <MatchKey value={result.why_key} />
      {result.rule_code && <p className="text-xs text-muted-foreground">Resolution rule <span className="num font-medium text-foreground">{result.rule_code}</span></p>}
      <FeatureScores scores={result.feature_scores} />
    </Collapsible>
  );
}

/**
 * Reusable right-side drawer. Every clickable risk, relationship, entity,
 * or action funnels through here so the interaction model is uniform.
 * On small screens the Sheet renders full-width.
 */
export function DetailDrawer() {
  const { detail, closeDetail } = useAppState();
  const calculationRef = useRef<HTMLDivElement>(null);

  if (!detail) return null;
  const graph = detail.kind === "RELATIONSHIP" || detail.kind === "ENTITY";
  const s = detail.riskLevel ? (graph ? graphRiskStyle : riskStyle)(detail.riskLevel) : null;
  const rows = (detail.rows ?? []).filter((row) => !/\b(evidence|sources?)\b/i.test(row.label));
  const actions = (detail.actions ?? []).filter((action) => action.to !== "/evidence" && !/\b(evidence|sources?)\b/i.test(action.label));

  return (
    <Sheet open onOpenChange={(open) => !open && closeDetail()}>
      <SheetContent
        side={detail.side ?? "right"}
        className="w-full gap-0 overflow-y-auto p-0 sm:max-w-[440px]"
      >
        <SheetHeader className={cn("gap-2 border-b border-border p-5", s?.bg)}>
          <p className="label-caps">{kindLabel[detail.kind] ?? "Detail"}</p>
          <SheetTitle className="text-lg leading-snug">{detail.title}</SheetTitle>
          {detail.subtitle && (
            <p className="text-xs text-muted-foreground">{detail.subtitle}</p>
          )}
          <div className="mt-1 flex flex-wrap items-center gap-2">
            {detail.riskLevel && <RiskBadge level={detail.riskLevel} graph={graph} />}
            {detail.score !== undefined && (
              <span className="num text-sm font-semibold text-foreground">Score {Math.round(detail.score)}</span>
            )}
            {detail.provenance && <ProvenanceTag provenance={detail.provenance} />}
          </div>
        </SheetHeader>

        <div className="space-y-5 p-5">
          {detail.narrative && (
            <p className="text-sm leading-relaxed text-muted-foreground">{detail.narrative}</p>
          )}

          {detail.reasons && detail.reasons.length > 0 && (
            <div>
              <p className="label-caps">{detail.kind === "RISK" ? "Formula" : "Why?"}</p>
              <ul className="mt-2 space-y-1.5">
                {detail.reasons.map((r) => (
                  <li key={r} className="flex gap-2 text-sm text-foreground">
                    <span className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", s?.dot ?? "bg-primary")} />
                    <span className="leading-relaxed">{r}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {rows.length > 0 && (
            <div>
              <p className="label-caps">Attributes</p>
              <dl className="mt-2">
                {rows.map((row) => (
                  <div
                    key={row.label}
                    className="flex items-baseline justify-between gap-4 border-b border-border/70 py-2 last:border-0"
                  >
                    <dt className="text-xs text-muted-foreground">{row.label}</dt>
                    <dd className="num text-right text-sm font-medium text-foreground">
                      {graph && row.label === "Risk score" && !!detail.workout?.length ? (
                        <button
                          type="button"
                          title="Go to the risk score calculation"
                          onClick={() => calculationRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })}
                          className="text-primary underline underline-offset-2 hover:opacity-80"
                        >
                          {row.value}
                        </button>
                      ) : row.value}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          )}

          {!!detail.relationshipEvidence?.length && (
            <section aria-label="Evidence and key attributes">
              <h3 className="label-caps">Evidence and key attributes</h3>
              <div className="mt-2 space-y-3">
                {detail.relationshipEvidence.map((relationship) => (
                  <div key={relationship.id} className="rounded-md border border-border px-3 py-2">
                    <h4 className="text-sm font-semibold">{relationship.title}</h4>
                    <p className="mt-1 text-xs text-muted-foreground">{relationship.connection}</p>
                    <dl className="mt-2 divide-y divide-border/70">
                      {relationship.rows.map((row) => (
                        <div key={row.label} className="grid grid-cols-[2fr_3fr] gap-3 py-2 text-xs">
                          <dt className="text-muted-foreground">{row.label}</dt>
                          <dd className="break-words font-medium text-foreground">{row.value}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                ))}
              </div>
            </section>
          )}

          {detail.senzingWhy && <SenzingWhyEntity pair={detail.senzingWhy} />}

          {detail.workout && detail.workout.length > 0 && (
            <div ref={calculationRef} className="scroll-mt-4">
              <p className="label-caps">{graph ? "Relationship risk calculation" : "Workout"}</p>
              <ol className="mt-2 space-y-2">
                {detail.workout.map((step, index) => {
                  const final = graph || index === detail.workout!.length - 1;
                  return (
                    <WorkoutItem
                      key={`${step.label}-${index}`}
                      step={step}
                      index={index}
                      className={final ? cn("border-border-strong", s?.bg ?? "bg-surface-muted") : "border-border/70"}
                    />
                  );
                })}
              </ol>
            </div>
          )}

          {detail.lastUpdated && (
            <p className="num text-[11px] text-muted-foreground">Last updated {detail.lastUpdated}</p>
          )}
        </div>

        {actions.length > 0 && (
          <div className="sticky bottom-0 mt-auto flex flex-wrap gap-2 border-t border-border bg-surface p-4">
            {actions.map((a) => {
              const Icon = actionIcon(a.label);
              if (a.to) {
                return (
                  <Button key={a.label} asChild variant="outline" size="sm" className="gap-1.5">
                    <Link to={a.to} onClick={closeDetail}>
                      <Icon className="size-3.5" />
                      {a.label}
                    </Link>
                  </Button>
                );
              }
              return (
                <Button
                  key={a.label}
                  variant="outline"
                  size="sm"
                  className="gap-1.5"
                  onClick={() => a.onSelect?.()}
                >
                  <Icon className="size-3.5" />
                  {a.label}
                </Button>
              );
            })}
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}
