import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import type { WorkoutStep } from "@/types/risk";
import { fetchFormulaHistory, fetchFormulas, formulaModelUrl, type FormulaEntry, type FormulaVersion, resetFormulas, saveFormulas, type FormulaCatalog, type FormulaParameter, type FormulaText } from "@/lib/api";
import { FormulaBuilder } from "@/components/formulas/FormulaBuilder";
import { VariablesPanel } from "@/components/formulas/VariablesPanel";
import { Section } from "@/components/common/primitives";
import { WorkoutItem } from "@/components/common/DetailDrawer";
import { useAppState } from "@/state/app-state";

const SUM_TOLERANCE = 1e-6;
const VARIABLES_TAB = "variables";
const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export const TABS: { id: string; label: string; sections: string[] }[] = [
  { id: "risk", label: "Risk scores", sections: ["Overall risk", "Category scores"] },
  { id: "contagion", label: "Contagion", sections: ["Contagion"] },
  { id: "early", label: "Early warning", sections: ["Early warning"] },
  { id: "relationships", label: "Relationships", sections: ["Relationship graph scoring", "Relationship scores (editable weights)", "Relationship parameter formulas and rating scales"] },
  { id: "rules", label: "Rules & bands", sections: ["Fixed rules and bands", "Manufactured inputs"] },
  { id: VARIABLES_TAB, label: "Variables", sections: [] },
];

export function FormulaEditor() {
  const { refreshManufactured } = useAppState();
  const [catalog, setCatalog] = useState<FormulaCatalog | null>(null);

  // Drill-down under a formula: the term the user clicked, opened into the formula hierarchy behind it
  // (formulas and variables only, no counterparty values).
  const [drill, setDrill] = useState<{ formulaId: string; target: string } | null>(null);
  const stepFor = (key: string, ancestors: string[]): WorkoutStep => {
    const node = catalog!.hierarchy[key]!;
    const path = [...ancestors, key];
    const children = [...new Set(Object.values(node.links))].filter((k) => catalog!.hierarchy[k] && !path.includes(k)).map((k) => stepFor(k, path));
    return {
      label: key.startsWith("var:") ? `${node.name} (dynamic variable)` : node.name,
      work: node.expression ?? "", result: "",
      ...(children.length > 0 ? { children } : {}),
    };
  };
  const drillSteps = (formula: FormulaEntry, target: string) => [stepFor(target, [formula.name])];
  const expressionOf = (formula: FormulaEntry) => {
    const links = Object.entries(catalog?.hierarchy[formula.name]?.links ?? {}).filter(([, target]) => catalog!.hierarchy[target]);
    if (links.length === 0) return formula.expression;
    const terms = links.map(([term]) => term).sort((a, b) => b.length - a.length).map(escapeRegExp);
    return formula.expression.split(new RegExp(`\\b(${terms.join("|")})\\b`, "i")).map((part, i) => {
      if (i % 2 === 0) return part;
      const target = links.find(([term]) => term.toLowerCase() === part.toLowerCase())![1];
      const shown = drill?.formulaId === formula.id && drill.target === target;
      return (
        <button key={i} type="button" aria-expanded={shown} onClick={() => setDrill(shown ? null : { formulaId: formula.id, target })}
          title={`${shown ? "Hide" : "Show"} how ${part} is calculated`}
          className={cn("font-medium text-primary underline underline-offset-2", shown ? "decoration-solid" : "decoration-dotted hover:decoration-solid")}>{part}</button>
      );
    });
  };
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState(TABS[0]!.id);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [initialised, setInitialised] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback((next: FormulaCatalog) => {
    setCatalog(next);
    const entries: [string, string][] = next.sections.flatMap((s) => s.formulas.flatMap((f): [string, string][] => [...f.parameters.map((p): [string, string] => [p.key, String(p.value)]), ...f.parameters.filter((p) => p.slot).map((p): [string, string] => [`src.${p.key}`, p.source ?? "default"]), ...f.texts.map((t): [string, string] => [t.key, t.value])]));
    setDraft(Object.fromEntries([...next.variables.static.map((p): [string, string] => [p.key, String(p.value)]), ...entries,
      ...next.custom.map((c): [string, string] => [c.key, c.value])]));
  }, []);

  useEffect(() => {
    if (!catalog || initialised) return;
    setCollapsed(new Set());
    setInitialised(true);
  }, [catalog, initialised]);

  const search = query.trim().toLowerCase();
  const matches = (f: { name: string; expression: string; details: string | null }) =>
    !search || `${f.name} ${f.expression} ${f.details ?? ""}`.toLowerCase().includes(search);
  const matched = useMemo(
    () => (catalog?.sections ?? []).map((s) => ({ ...s, formulas: s.formulas.filter(matches) })).filter((s) => s.formulas.length > 0),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [catalog, search],
  );
  const tabOf = (title: string) => TABS.find((t) => t.sections.includes(title))?.id ?? "rules";
  const tabCount = (id: string) => id === VARIABLES_TAB
    ? (catalog?.variables.static.length ?? 0) + (catalog?.sources.length ?? 0) + (catalog?.variables.inputs.length ?? 0)
    : matched.filter((s) => tabOf(s.title) === id).reduce((n, s) => n + s.formulas.length, 0);
  const shown = matched.filter((s) => tabOf(s.title) === tab);
  const toggle = (title: string) => setCollapsed((c) => { const n = new Set(c); if (n.has(title)) n.delete(title); else n.add(title); return n; });

  useEffect(() => {
    fetchFormulas().then(load).catch((e: Error) => setError(e.message));
  }, [load]);

  // One entry per key: formula parameters first (they carry the source slot), then the remaining static variables.
  const parameters = useMemo(() => {
    const byKey = new Map<string, FormulaParameter>();
    for (const p of [...(catalog?.sections.flatMap((s) => s.formulas.flatMap((f) => f.parameters)) ?? []), ...(catalog?.variables.static ?? [])]) {
      if (!byKey.has(p.key)) byKey.set(p.key, p);
    }
    return [...byKey.values()];
  }, [catalog]);
  const texts = useMemo(() => catalog?.sections.flatMap((s) => s.formulas.flatMap((f) => f.texts)) ?? [], [catalog]);
  const numeric = (p: FormulaParameter) => Number(draft[p.key]);
  const changedNumbers = parameters.filter((p) => draft[p.key] !== undefined && numeric(p) !== p.value);
  const changedTexts = texts.filter((t: FormulaText) => draft[t.key] !== undefined && draft[t.key] !== t.value);
  const changedSources = parameters.filter((p) => p.slot && draft[`src.${p.key}`] !== undefined && draft[`src.${p.key}`] !== (p.source ?? "default"));
  const changedCustom = (catalog?.custom ?? []).filter((c) => draft[c.key] !== undefined && draft[c.key]!.trim() !== c.value);
  const changedCount = changedNumbers.length + changedTexts.length + changedSources.length + changedCustom.length;
  const customFor = (formulaId: string) => catalog?.custom.find((c) => formulaId.endsWith(`:${c.name.toLowerCase().replace(/ /g, "-")}`));
  const sourceLabel = (id: string | undefined) => catalog?.sources.find((s) => s.id === id)?.label ?? id;
  const problems = useMemo(() => {
    const list: string[] = [];
    for (const p of parameters) {
      const value = Number(draft[p.key]);
      if (draft[p.key] === "" || Number.isNaN(value) || value < p.min || value > p.max) list.push(`${p.label} must be between ${p.min} and ${p.max}`);
    }
    for (const t of texts) if (draft[t.key] !== undefined && draft[t.key]!.trim() === "") list.push(`${t.label} cannot be empty`);
    const sums = new Map<string, { title: string; total: number }>();
    for (const p of parameters) {
      if (!p.group) continue;
      const entry = sums.get(p.group) ?? { title: p.groupTitle ?? p.group, total: 0 };
      entry.total += Number(draft[p.key]) || 0;
      sums.set(p.group, entry);
    }
    sums.forEach(({ title, total }) => {
      if (Math.abs(total - 1) > SUM_TOLERANCE) list.push(`${title} add up to ${+total.toFixed(6)}, they must add up to 1`);
    });
    return [...new Set(list)];
  }, [parameters, texts, draft]);

  const run = async (action: () => Promise<FormulaCatalog>, done: string) => {
    setBusy(true);
    setError(null);
    try {
      const next = await action();
      load(next);
      await refreshManufactured();
      toast.success(done, { description: `${next.recalculated ?? 0} counterparties recalculated.` });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const apply = () => run(() => saveFormulas({
    ...Object.fromEntries(changedNumbers.map((p) => [p.key, numeric(p)])),
    ...Object.fromEntries(changedTexts.map((t) => [t.key, draft[t.key]!])),
    ...Object.fromEntries(changedCustom.map((c) => [c.key, draft[c.key]!.trim()])),
    ...Object.fromEntries(changedSources.map((p) => [`src.${p.key}`, draft[`src.${p.key}`]!])),
  }), "Formulas updated");
  // Saves one variable and keeps the other unsaved edits, which reloading the catalog would otherwise drop.
  const saveVariable = (p: FormulaParameter, value: number) => {
    const pending = Object.fromEntries(changedNumbers.filter((other) => other.key !== p.key).map((other) => [other.key, draft[other.key]!]));
    void run(() => saveFormulas({ [p.key]: value }), `${p.label} saved`).then(() => setDraft((d) => ({ ...d, ...pending })));
  };
  const [historyFor, setHistoryFor] = useState<string | null>(null);
  const [versions, setVersions] = useState<FormulaVersion[]>([]);
  const keysOf = (f: FormulaEntry, custom?: { key: string }) => [
    ...f.parameters.flatMap((p) => (p.slot ? [p.key, `src.${p.key}`] : [p.key])), ...f.texts.map((t) => t.key), ...(custom ? [custom.key] : []),
  ];
  const isChanged = (f: FormulaEntry, custom?: { key: string; value: string }) =>
    f.parameters.some((p) => numeric(p) !== p.value || (p.slot && draft[`src.${p.key}`] !== (p.source ?? "default"))) ||
    f.texts.some((t) => draft[t.key] !== t.value) || (!!custom && (draft[custom.key] ?? "").trim() !== custom.value);
  const formulaValues = (f: FormulaEntry, custom?: { key: string }) => Object.fromEntries(keysOf(f, custom).map((key) => {
    const p = f.parameters.find((x) => x.key === key);
    return [key, p ? Number(draft[key]) : (draft[key] ?? "").trim()];
  }));
  const saveFormula = (f: FormulaEntry, custom?: { key: string }) =>
    run(() => saveFormulas(formulaValues(f, custom), { id: f.id, name: f.name }), `${f.name} saved`).then(() => { if (historyFor === f.id) showHistory(f.id, true); });
  const showHistory = async (id: string, keepOpen = false) => {
    if (historyFor === id && !keepOpen) { setHistoryFor(null); return; }
    try { setVersions(await fetchFormulaHistory(id)); setHistoryFor(id); } catch (e) { setError((e as Error).message); }
  };
  const restore = (f: FormulaEntry, values: Record<string, number | string>) =>
    run(() => saveFormulas(values, { id: f.id, name: f.name }), `${f.name} restored`).then(() => showHistory(f.id, true));
  const originalValues = (f: FormulaEntry, custom?: { key: string; default: string }) => Object.fromEntries([
    ...f.parameters.flatMap((p): [string, number | string][] => (p.slot ? [[p.key, p.default], [`src.${p.key}`, "default"]] : [[p.key, p.default]])),
    ...f.texts.map((t): [string, string] => [t.key, t.default]), ...(custom ? [[custom.key, ""] as [string, string]] : []),
  ]);
  const reset = () => run(resetFormulas, "Formulas reset to defaults");

  return (
    <Section
      title="Formulas used in this application"
      description="Every weight, divisor and threshold behind the scores and indicators. Edit a value and apply it to recalculate every counterparty, card and report."
      actions={
        <div className="flex items-center gap-2">
          {catalog?.edited && <span className="rounded bg-surface-muted px-2 py-1 text-xs text-muted-foreground">Custom values active</span>}
          <button
            type="button"
            onClick={reset}
            disabled={busy || !catalog?.edited}
            className="rounded-md border border-border px-3 py-1.5 text-xs font-medium hover:bg-surface-muted disabled:opacity-50"
          >
            Reset to defaults
          </button>
          <button
            type="button"
            onClick={apply}
            disabled={busy || changedCount === 0 || problems.length > 0}
            className="rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50"
          >
            {busy ? "Applying…" : `Apply${changedCount ? ` ${changedCount} change${changedCount > 1 ? "s" : ""}` : ""}`}
          </button>
        </div>
      }
    >
      {error && <p role="alert" className="border-b border-border px-4 py-2 text-xs text-destructive">{error}</p>}
      {changedCount > 0 && problems.length > 0 && (
        <ul className="border-b border-border px-4 py-2 text-xs text-destructive">
          {problems.map((p) => <li key={p}>{p}</li>)}
        </ul>
      )}
      {catalog && (
        <div className="flex flex-wrap items-center gap-3 border-b border-border px-4 py-3">
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={tab === VARIABLES_TAB ? "Search variables" : "Search formulas and rating scales"}
            aria-label={tab === VARIABLES_TAB ? "Search variables" : "Search formulas"}
            className="h-9 w-full max-w-md rounded-md border border-input bg-transparent px-3 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          />
          <span className="text-xs text-muted-foreground">
            {tab === VARIABLES_TAB ? `${tabCount(VARIABLES_TAB)} variables`
              : search ? `${shown.reduce((n, s) => n + s.formulas.length, 0)} of ${catalog.total} shown` : `${catalog.total} formulas`}
          </span>
        </div>
      )}
      {catalog && (
        <div role="tablist" aria-label="Formula sections" className="flex flex-wrap gap-1 border-b border-border px-4 py-2">
          {TABS.map((t) => (
            <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
              className={cn("rounded-md px-3 py-1.5 text-xs font-medium", tab === t.id ? "bg-primary text-primary-foreground" : "border border-border hover:bg-surface-muted")}>
              {t.label} <span className="opacity-70">{tabCount(t.id)}</span>
            </button>
          ))}
        </div>
      )}
      {!catalog && !error && <p className="px-4 py-6 text-sm text-muted-foreground">Loading formulas…</p>}
      {catalog && tab === VARIABLES_TAB && (
        <VariablesPanel catalog={catalog} draft={draft} search={search} onChange={(key, value) => setDraft((d) => ({ ...d, [key]: value }))}
          busy={busy} onSave={saveVariable} />
      )}
      {catalog && tab !== VARIABLES_TAB && shown.length === 0 && <p className="px-4 py-6 text-sm text-muted-foreground">Nothing matches “{query}”.</p>}
      {shown.map((section) => {
        const isCollapsed = collapsed.has(section.title) && !search;
        return (
        <div key={section.title} className="border-b border-border last:border-0">
          <h3 className="bg-surface-muted">
            <button type="button" aria-expanded={!isCollapsed} onClick={() => toggle(section.title)}
              className="label-caps flex w-full items-center justify-between px-4 py-2 text-left">
              <span>{section.title}</span>
              <span className="text-muted-foreground">{section.formulas.length} {isCollapsed ? "▸" : "▾"}</span>
            </button>
          </h3>
          {!isCollapsed && <ul>
            {section.formulas.map((formula) => {
              const isOpen = open === formula.id;
              const custom = customFor(formula.id);
              const editable = !formula.id.startsWith("variable:") && (!!custom || formula.parameters.length > 0 || formula.texts.length > 0);
              return (
                <li key={formula.id} className="border-t border-border/70 px-4 py-3 first:border-t-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-medium text-foreground">{formula.name}</p>
                      <p className="num mt-1 break-words text-xs text-muted-foreground">{expressionOf(formula)}</p>
                      {drill?.formulaId === formula.id && catalog?.hierarchy[drill.target] && (
                        <div className="mt-2 rounded-md border border-border bg-surface-muted/50 p-3">
                          <p className="label-caps">{catalog.hierarchy[drill.target]!.name}</p>
                          <ol className="mt-2 space-y-2">
                            {drillSteps(formula, drill.target).map((step, index) => (
                              <WorkoutItem key={`${drill.target}-${step.label}-${index}`} step={step} index={index} className="border-border/70 bg-surface" />
                            ))}
                          </ol>
                        </div>
                      )}
                      {formula.parameters.filter((p) => p.slot && p.source && p.source !== "default").map((p) => (
                        <p key={p.key} className="mt-1 text-xs font-medium text-primary">
                          {p.label.replace(/ weight$/, "")} is taken from {sourceLabel(p.source)}
                        </p>
                      ))}
                      {formula.id.startsWith("variable:") && <p className="mt-1 text-xs text-muted-foreground">Generated demo data · read only</p>}
                      {formula.details && <p className="mt-1 break-words text-xs text-muted-foreground">{formula.details}</p>}
                      {formula.model && (
                        <a href={formulaModelUrl(formula.model)} className="mt-1 inline-block text-xs font-medium text-primary hover:underline">
                          {formula.model.startsWith("custom-") ? "Download custom JDM" : "Download JDM"}
                        </a>
                      )}
                    </div>
                    {editable && (
                      <button
                        type="button"
                        aria-expanded={isOpen}
                        onClick={() => setOpen(isOpen ? null : formula.id)}
                        className="rounded-md border border-border px-2.5 py-1 text-xs font-medium hover:bg-surface-muted"
                      >
                        {isOpen ? "Close" : "Edit values"}
                      </button>
                    )}
                  </div>
                  {isOpen && formula.texts.length > 0 && (
                    <div className="mt-3 space-y-3">
                      {formula.texts.map((t) => (
                        <label key={t.key} className="block text-xs">
                          <span className="text-muted-foreground">{t.label}</span>
                          <textarea
                            rows={t.value.length > 80 ? 3 : 1}
                            value={draft[t.key] ?? ""}
                            onChange={(e) => setDraft((d) => ({ ...d, [t.key]: e.target.value }))}
                            className={cn(
                              "mt-1 w-full rounded-md border bg-transparent px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                              draft[t.key] !== t.value ? "border-primary" : "border-input",
                            )}
                          />
                          <span className="mt-0.5 block text-muted-foreground">{t.edited ? "Customised · " : ""}Default: {t.default}</span>
                        </label>
                      ))}
                    </div>
                  )}
                  {isOpen && custom && catalog && (
                    <FormulaBuilder
                      value={draft[custom.key] ?? ""}
                      defaultValue={custom.default}
                      names={[...custom.names, ...catalog.names]}
                      dirty={(draft[custom.key] ?? "").trim() !== custom.value}
                      onChange={(v) => setDraft((d) => ({ ...d, [custom.key]: v }))}
                    />
                  )}
                  {isOpen && formula.parameters.length > 0 && (
                    <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                      {formula.parameters.map((p) => {
                        const dirty = numeric(p) !== p.value;
                        return (
                          <label key={p.key} className="block text-xs">
                            <span className="text-muted-foreground">{p.label}</span>
                            {p.slot && catalog && (
                              <select
                                aria-label={`Source for ${p.label}`}
                                value={draft[`src.${p.key}`] ?? "default"}
                                onChange={(e) => setDraft((d) => ({ ...d, [`src.${p.key}`]: e.target.value }))}
                                className={cn(
                                  "mt-1 h-9 w-full rounded-md border bg-transparent px-2 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                                  (draft[`src.${p.key}`] ?? "default") !== (p.source ?? "default") ? "border-primary" : "border-input",
                                )}
                              >
                                <option value="default">{p.label.replace(/ weight$/, "")} (default)</option>
                                {["Formula results", "Variables"].map((group) => (
                                  <optgroup key={group} label={group}>
                                    {catalog.sources.filter((s) => s.group === group).map((s) => (
                                      <option key={s.id} value={s.id}>{s.label} · {s.scale}</option>
                                    ))}
                                  </optgroup>
                                ))}
                              </select>
                            )}
                            <input
                              type="number"
                              step="any"
                              min={p.min}
                              max={p.max}
                              value={draft[p.key] ?? ""}
                              onChange={(e) => setDraft((d) => ({ ...d, [p.key]: e.target.value }))}
                              className={cn(
                                "num mt-1 h-9 w-full rounded-md border bg-transparent px-3 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                                dirty ? "border-primary" : "border-input",
                              )}
                            />
                            <span className="mt-0.5 block text-muted-foreground">
                              Default {p.default}{p.edited ? " · customised" : ""}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  )}
                  {isOpen && (
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <button type="button" onClick={() => saveFormula(formula, custom)} disabled={busy || !isChanged(formula, custom)}
                        className="rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50">Save formula</button>
                      <button type="button" onClick={() => showHistory(formula.id)} aria-expanded={historyFor === formula.id}
                        className="rounded-md border border-border px-3 py-1.5 text-xs font-medium hover:bg-surface-muted">History</button>
                    </div>
                  )}
                  {isOpen && historyFor === formula.id && (
                    <ul className="mt-3 divide-y divide-border rounded-md border border-border text-xs">
                      {[...versions.map((v) => ({ key: `v${v.id}`, title: new Date(v.saved_at).toLocaleString(), values: v.values, labels: v.labels })),
                        { key: "original", title: "Original defaults", values: originalValues(formula, custom), labels: {} as Record<string, string> }].map((v) => (
                        <li key={v.key} className="flex flex-wrap items-start justify-between gap-3 px-3 py-2">
                          <div className="min-w-0 flex-1">
                            <p className="font-medium">{v.title}</p>
                            <p className="num mt-0.5 break-words text-muted-foreground">
                              {Object.entries(v.values).filter(([k]) => !k.startsWith("src.") || v.values[k] !== "default")
                                .map(([k, val]) => (k.startsWith("expr.") ? (val === "" ? "default formula" : String(val)) : `${v.labels[k] ?? k}: ${val}`)).join(" · ")}
                            </p>
                          </div>
                          <button type="button" disabled={busy} onClick={() => restore(formula, v.values)}
                            className="rounded-md border border-border px-2.5 py-1 font-medium hover:bg-surface-muted disabled:opacity-50">Use this version</button>
                        </li>
                      ))}
                      {versions.length === 0 && <li className="px-3 py-2 text-muted-foreground">No saved versions yet. Use “Save formula” to keep one.</li>}
                    </ul>
                  )}
                </li>
              );
            })}
          </ul>}
        </div>
        );
      })}
    </Section>
  );
}
