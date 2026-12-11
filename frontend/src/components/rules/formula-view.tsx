import { Fragment, createContext, useContext, useEffect, useRef, useState } from "react";
import { DecisionTable, JdmConfigProvider, type DecisionTableType } from "@gorules/jdm-editor";
import { plainCell } from "./plain-cell";
import { fetchFormulaHistory, fetchFormulas, saveFormulas, type FormulaCatalog, type FormulaEntry, type FormulaName, type FormulaVersion } from "@/lib/api";
import { NUMBER, checkExpression, customOf, ownersOf } from "@/lib/formula-text";

type Row = Record<string, string>;
const table = (rules: Row[]): DecisionTableType => ({
  hitPolicy: "collect",
  inputs: [{ id: "item", name: "Item", field: "item" }],
  outputs: [{ id: "value", name: "Value", field: "value" }],
  rules,
} as DecisionTableType);

/** One formula as a read-only table: its expression, then each parameter and text it uses. */
const rowsOf = (f: FormulaEntry): Row[] => [
  { item: "Expression", value: f.expression },
  ...(f.details ? [{ item: "Details", value: f.details }] : []),
  ...f.parameters.map((p) => ({ item: p.label, value: String(p.value) })),
  ...f.texts.map((t) => ({ item: t.label, value: t.value })),
];

const inputClass = "num h-8 w-28 rounded-md border bg-transparent px-2 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60";
const areaClass = "w-full rounded-md border bg-transparent px-2 py-1 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60";


/** One labelled row of a formula page: the name on the left, its value or control on the right. */
function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-1 border-b py-3 sm:grid-cols-[14rem_1fr] sm:gap-6">
      <div className="text-sm font-medium">{label}</div>
      <div className="min-w-0 text-sm">{children}</div>
    </div>
  );
}

/** The default expression with each weight or threshold written as its name ("Standalone weight × Standalone") instead of its number.
 *  While a custom expression is in use the catalog's expression is that custom text, so the default is rebuilt from the weights. */
function readable(formula: FormulaEntry, catalog: FormulaCatalog): { text: string; labels: Set<string> } {
  const custom = customOf(catalog, formula);
  const text = custom?.active ? custom.default.replace(/ \* /g, " × ") : formula.expression;
  const owners = ownersOf(formula, text);
  const labels = new Set<string>();
  let i = 0;
  return { text: text.replace(NUMBER, (n) => { const label = owners[i++]?.label; if (label) labels.add(label); return label ?? n; }), labels };
}

/** The formula a name in an expression stands for: a formula of the same name ("Network" is "Network risk"), or the one a result name like credit_score reads from. */
function targetOf(term: string, catalog: FormulaCatalog, self: FormulaEntry): FormulaEntry | undefined {
  const all = catalog.sections.flatMap((s) => s.formulas).filter((f) => f.id !== self.id);
  const lower = term.toLowerCase().replace(/_/g, " ");
  const source = catalog.names.find((n) => n.name === term)?.id.split(":")[1]?.toLowerCase();
  return all.find((f) => f.name.toLowerCase() === lower) ?? all.find((f) => f.name.toLowerCase().startsWith(`${lower} `))
    ?? (source ? all.find((f) => f.name.toLowerCase() === source) : undefined);
}

/** The page provides this so a formula name in an expression can open that formula. Without it the names are plain text. */
export const FormulaNavContext = createContext<((formulaId: string) => void) | null>(null);

/** The default expression as text, where each formula or variable it uses opens that formula's own page. */
function ExpressionText({ formula, catalog }: { formula: FormulaEntry; catalog: FormulaCatalog }) {
  const open = useContext(FormulaNavContext);
  const { text, labels } = readable(formula, catalog);
  const pageOf = (term: string) => {
    const target = open ? targetOf(term, catalog, formula) : undefined;
    return target && { id: target.id, name: target.name };
  };
  // Weight and threshold names stay plain text; every other word that names a formula becomes a link.
  const parts: React.ReactNode[] = [];
  let rest = text;
  for (const label of [...labels].sort((a, b) => b.length - a.length)) rest = rest.split(label).join(`\u0000${label}\u0000`);
  rest.split("\u0000").forEach((chunk, k) => {
    if (labels.has(chunk)) return void parts.push(chunk);
    chunk.split(/([A-Za-z_][A-Za-z0-9_]*)/).forEach((tok, j) => {
      const page = /^[A-Za-z_]/.test(tok) ? pageOf(tok) : undefined;
      const linkClass = "text-blue-600 underline underline-offset-2 hover:text-blue-800";
      parts.push(page && open
        ? <button key={`${k}-${j}`} type="button" onClick={() => open(page.id)} title={`Open ${page.name}`} className={linkClass}>{tok}</button>
        : tok);
    });
  });
  return <span className="[overflow-wrap:anywhere]">{parts.map((p, i) => <Fragment key={i}>{p}</Fragment>)}</span>;
}

/** The custom expression box: while a name is being typed, the variables that match it are offered below, and a choice replaces the typed part. */
function ExpressionInput({ value, names, disabled, changed, invalid, onChange }: { value: string; names: FormulaName[]; disabled: boolean; changed: boolean; invalid: boolean; onChange: (text: string) => void }) {
  const box = useRef<HTMLTextAreaElement>(null);
  const [caret, setCaret] = useState(0);
  const [active, setActive] = useState(0);
  const [open, setOpen] = useState(false);
  const typed = /[A-Za-z_][A-Za-z0-9_]*$/.exec(value.slice(0, caret))?.[0] ?? "";
  const matches = !open || !typed ? [] : names.filter((n) => n.name.toLowerCase().includes(typed.toLowerCase()) && n.name !== typed)
    .sort((a, b) => Number(b.name.toLowerCase().startsWith(typed.toLowerCase())) - Number(a.name.toLowerCase().startsWith(typed.toLowerCase()))).slice(0, 12);
  const pick = (name: string) => {
    const start = caret - typed.length;
    onChange(value.slice(0, start) + name + value.slice(caret));
    setOpen(false);
    requestAnimationFrame(() => { box.current?.focus(); box.current?.setSelectionRange(start + name.length, start + name.length); setCaret(start + name.length); });
  };
  return (
    <div className="relative">
      <textarea ref={box} aria-label="Custom expression" rows={Math.max(2, Math.ceil(value.length / 70) + 1)} spellCheck={false} disabled={disabled} value={value}
        className={`${areaClass} num ${invalid ? "border-red-500" : changed ? "border-blue-500" : ""}`} aria-invalid={invalid}
        onChange={(e) => { onChange(e.target.value); setCaret(e.target.selectionStart); setActive(0); setOpen(true); }}
        onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => {
          if (matches.length === 0) return;
          if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => (i + 1) % matches.length); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => (i + matches.length - 1) % matches.length); }
          else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pick(matches[Math.min(active, matches.length - 1)]!.name); }
          else if (e.key === "Escape") setOpen(false);
        }} />
      {matches.length > 0 && (
        <ul role="listbox" className="absolute z-10 mt-1 max-h-60 w-full max-w-md overflow-auto rounded-md border bg-white text-sm shadow-md dark:bg-neutral-900">
          {matches.map((n, i) => (
            <li key={n.id} role="option" aria-selected={i === active} onMouseDown={(e) => { e.preventDefault(); pick(n.name); }}
              className={`flex cursor-pointer items-baseline justify-between gap-4 px-2 py-1 ${i === active ? "bg-blue-600 text-white" : "hover:bg-black/5"}`}>
              <span className="num">{n.name}</span>
              <span className={`truncate text-xs ${i === active ? "opacity-90" : "opacity-60"}`}>{n.label} · {n.group}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** A single formula, read live from the backend (http://127.0.0.1:8000) and editable: saving recalculates every counterparty. */
export function FormulaView({ formulaId }: { formulaId: string }) {
  const [catalog, setCatalog] = useState<FormulaCatalog | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [versions, setVersions] = useState<FormulaVersion[] | null>(null);
  const toggleHistory = async () => {
    if (versions) return setVersions(null);
    try { setVersions(await fetchFormulaHistory(formulaId)); } catch (e) { setError((e as Error).message); }
  };
  const load = (next: FormulaCatalog) => {
    setCatalog(next);
    setDraft({});
  };
  useEffect(() => { fetchFormulas().then(load).catch((e) => setError(String(e))); }, []);
  if (error && !catalog) return <p className="text-sm text-red-600">Backend not reachable on port 8000: {error}</p>;
  if (!catalog) return <p className="text-sm">Loading formula…</p>;

  const section = catalog.sections.find((s) => s.formulas.some((f) => f.id === formulaId));
  const formula = section?.formulas.find((f) => f.id === formulaId);
  if (!section || !formula) return <p className="text-sm">This formula no longer exists in the backend. Reload the page to refresh the list.</p>;

  const custom = customOf(catalog, formula);
  const editable = !formula.id.startsWith("variable:");
  const set = (key: string, value: string) => setDraft((d) => ({ ...d, [key]: value }));
  const current = (key: string, fallback: string) => draft[key] ?? fallback;

  const changedParams = formula.parameters.filter((p) => !p.readOnly && draft[p.key] !== undefined && Number(draft[p.key]) !== p.value);
  const changedTexts = formula.texts.filter((t) => draft[t.key] !== undefined && draft[t.key] !== t.value);
  const customChanged = custom !== undefined && draft[custom.key] !== undefined && draft[custom.key]!.trim() !== custom.saved;
  const changes = changedParams.length + changedTexts.length + (customChanged ? 1 : 0);

  const customText = custom ? (draft[custom.key] ?? (custom.saved || custom.default)) : "";
  const allNames = custom ? [...custom.names, ...catalog.names.filter((n) => !custom.names.some((m) => m.name === n.name))] : [];
  const expressionProblem = custom && draft[custom.key] !== undefined ? checkExpression(customText, allNames.map((n) => n.name)) : "";

  const problems: string[] = [];
  if (expressionProblem) problems.push(`Custom expression: ${expressionProblem}`);
  for (const p of formula.parameters) {
    const v = draft[p.key];
    if (v !== undefined && (v === "" || Number.isNaN(Number(v)) || Number(v) < p.min || Number(v) > p.max)) problems.push(`${p.label} must be between ${p.min} and ${p.max}`);
  }
  for (const t of formula.texts) if (draft[t.key] !== undefined && draft[t.key]!.trim() === "") problems.push(`${t.label} cannot be empty`);
  const groups = new Map<string, { title: string; total: number }>();
  for (const p of formula.parameters) {
    if (!p.group) continue;
    const entry = groups.get(p.group) ?? { title: p.groupTitle ?? p.group, total: 0 };
    entry.total += Number(current(p.key, String(p.value))) || 0;
    groups.set(p.group, entry);
  }
  groups.forEach(({ title, total }) => { if (Math.abs(total - 1) > 1e-6) problems.push(`${title} add up to ${+total.toFixed(6)}, they must add up to 1`); });

  const send = async (values: Record<string, number | string>, done: string) => {
    setBusy(true); setError(""); setNote("");
    try {
      const next = await saveFormulas(values, { id: formula.id, name: formula.name });
      load(next);
      setNote(`${done} ${next.recalculated ?? 0} counterparties recalculated.`);
      if (versions) setVersions(await fetchFormulaHistory(formulaId));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  // Saving the custom text keeps whichever expression is in use; the buttons at the end switch between them.
  const save = () => send({
    ...Object.fromEntries(changedParams.map((p) => [p.key, Number(draft[p.key])])),
    ...Object.fromEntries(changedTexts.map((t) => [t.key, draft[t.key]!])),
    ...(customChanged && custom ? { [custom.key]: draft[custom.key]!.trim(), [`mode.${custom.id}`]: custom.active ? "custom" : "default" } : {}),
  }, "Saved.");
  const useCustom = () => custom && send({ [custom.key]: customText.trim(), [`mode.${custom.id}`]: "custom" }, "Now using the custom expression.");
  const useDefault = () => custom && send({ [`mode.${custom.id}`]: "default" }, "Now using the default expression.");

  return (
    <div className="max-w-5xl">
      <p className="mb-1 text-xs opacity-60">{section.title}</p>
      <h2 className="mb-3 text-lg font-semibold">{formula.name}</h2>
      {editable && (
        <div className="mb-4 flex flex-wrap items-center gap-3 text-sm">
          <button className="rounded-md border px-3 py-1 disabled:opacity-50" disabled={busy || changes === 0 || problems.length > 0} onClick={save}>
            Save{changes ? ` ${changes} change${changes === 1 ? "" : "s"}` : ""}
          </button>
          <button className="rounded-md border px-3 py-1 disabled:opacity-50" disabled={busy || Object.keys(draft).length === 0}
            onClick={() => { setDraft({}); setNote(""); setError(""); }}>Discard</button>
          <button className="rounded-md border px-3 py-1 disabled:opacity-50" aria-pressed={versions !== null} disabled={busy} onClick={toggleHistory}>History</button>
          <span className="opacity-60">Saving recalculates every counterparty.</span>
          {note && <span className="text-green-700">{note}</span>}
          {error && <span className="text-red-600">{error}</span>}
        </div>
      )}
      {versions && (
        <div className="mb-4 rounded-md border p-3 text-sm">
          <h3 className="mb-2 font-medium">History</h3>
          {versions.length === 0 ? <p className="opacity-60">No saved versions yet. Each save is recorded here.</p> : (
            <ul className="space-y-3">
              {versions.map((v) => (
                <li key={v.id} className="border-b pb-2 last:border-b-0 last:pb-0">
                  <p className="text-xs opacity-60">{new Date(v.saved_at).toLocaleString()}</p>
                  <ul className="mt-1 space-y-0.5">
                    {Object.entries(v.values).map(([key, value]) => (
                      <li key={key} className="[overflow-wrap:anywhere]"><span className="font-medium">{v.labels[key] ?? key}:</span> <span className="num">{String(value)}</span></li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {problems.length > 0 && <ul className="mb-3 list-disc pl-5 text-sm text-red-600">{problems.map((m) => <li key={m}>{m}</li>)}</ul>}

      <h3 className="mb-2 text-xl font-semibold">Default</h3>
      <div className="border-t">
        <Field label="Default expression"><ExpressionText formula={formula} catalog={catalog} /></Field>
        {formula.details && <Field label="Details"><span className="[overflow-wrap:anywhere]">{formula.details}</span></Field>}
        {formula.parameters.map((p) => {
          const v = current(p.key, String(p.value));
          return (
            <Field key={p.key} label={p.label}>
              {p.readOnly ? <span>{p.value}</span> : (
                <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                  <span className="flex items-center gap-2">
                    <input type="number" step="any" min={p.min} max={p.max} aria-label={p.label} disabled={busy || !editable} value={v}
                      className={`${inputClass} ${Number(v) !== p.value ? "border-blue-500" : ""}`} onChange={(e) => set(p.key, e.target.value)} />
                    <span className="text-xs opacity-60">{p.min}–{p.max}</span>
                  </span>
                </div>
              )}
            </Field>
          );
        })}
        {formula.texts.map((t) => {
          const v = current(t.key, t.value);
          return (
            <Field key={t.key} label={t.label}>
              <textarea aria-label={t.label} rows={Math.max(2, Math.ceil(v.length / 70))} disabled={busy} value={v}
                className={`${areaClass} ${v !== t.value ? "border-blue-500" : ""}`} onChange={(e) => set(t.key, e.target.value)} />
            </Field>
          );
        })}
      </div>


      {custom && (
        <>
          <hr className="mb-6 mt-8 border-t-2" />
          <h3 className="mb-2 text-xl font-semibold">Custom</h3>
          <div className="border-t">
          <Field label="Custom expression">
            <ExpressionInput value={customText} names={allNames} disabled={busy} changed={customChanged} invalid={expressionProblem !== ""} onChange={(text) => set(custom.key, text)} />
            {expressionProblem && <p role="alert" className="mt-1 text-xs text-red-600">⚠ {expressionProblem}</p>}
            <p className="mt-1 text-xs opacity-60">Written with plain numbers and any formula or variable name; suggestions appear as you type. It is only used after you press "Use custom expression" below.</p>
          </Field>
          </div>
        </>
      )}

      {custom && (
        <div role="group" aria-label="Expression in use" className="mt-4 inline-flex rounded-md border p-0.5 text-sm">
          {([["default", "Default expression"], ["custom", "Custom expression"]] as const).map(([mode, label]) => {
            const on = (mode === "custom") === custom.active;
            return (
              <button key={mode} type="button" aria-pressed={on} disabled={busy || on || (mode === "custom" && (!customText.trim() || expressionProblem !== ""))}
                className={`rounded px-4 py-1.5 transition-colors ${on ? "bg-blue-600 font-medium text-white" : "hover:bg-black/5 disabled:opacity-50"}`}
                onClick={mode === "custom" ? useCustom : useDefault}>{label}</button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** Every formula of the given catalog sections on one page: a heading per section, a table per formula. */
export function GroupView({ sections, search }: { sections: string[]; search: string }) {
  const [catalog, setCatalog] = useState<FormulaCatalog | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { fetchFormulas().then(setCatalog).catch((e) => setError(String(e))); }, []);
  if (error) return <p className="text-sm text-red-600">Backend not reachable on port 8000: {error}</p>;
  if (!catalog) return <p className="text-sm">Loading formulas…</p>;

  const wanted = search.toLowerCase();
  return (
    <JdmConfigProvider>
      <div className="space-y-8">
        {catalog.sections.filter((s) => sections.includes(s.title)).map((s) => {
          const formulas = s.formulas.filter((f) => !wanted || [f.name, ...rowsOf(f).flatMap((r) => Object.values(r))].join(" ").toLowerCase().includes(wanted));
          return formulas.length === 0 ? null : (
            <section key={s.title}>
              <h2 className="mb-3 text-base font-semibold">{s.title}</h2>
              <div className="space-y-6">
                {formulas.map((f) => (
                  <div key={f.id}>
                    <h3 className="mb-2 text-sm font-medium">{f.name}</h3>
                    <DecisionTable tableHeight="none" disabled disableHitPolicy cellRenderer={plainCell} value={table(rowsOf(f))} />
                  </div>
                ))}
              </div>
            </section>
          );
        })}
      </div>
    </JdmConfigProvider>
  );
}
