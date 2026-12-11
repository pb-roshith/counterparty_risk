import { useEffect, useState } from "react";
import { DecisionTable, JdmConfigProvider, type DecisionTableType } from "@gorules/jdm-editor";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { plainCell } from "./plain-cell";
import { addStaticVariable, deleteStaticVariable, fetchFormulas, saveFormulas, updateStaticVariable, type FormulaCatalog, type FormulaParameter } from "@/lib/api";

type Row = Record<string, string>;
const table = (inputs: [string, string][], outputs: [string, string][], rules: Row[]): DecisionTableType => ({
  hitPolicy: "collect",
  inputs: inputs.map(([id, name]) => ({ id, name, field: id })),
  outputs: outputs.map(([id, name]) => ({ id, name, field: id })),
  rules,
} as DecisionTableType);

const name = (id: string) => id.slice(id.indexOf(":") + 1);
const group = <T,>(items: T[], key: (item: T) => string) => {
  const groups = new Map<string, T[]>();
  for (const item of items) groups.set(key(item), [...(groups.get(key(item)) ?? []), item]);
  return [...groups];
};

interface Section { title: string; table: DecisionTableType }

/** Static variables: one value per variable, the same for every counterparty; one section per category. */
function staticSections(catalog: FormulaCatalog, wanted: string): Section[] {
  const rows = catalog.variables.static.map((p) => ({
    category: p.category ?? "Other", variable: p.label, name: p.key, value: p.key, default: String(p.default),
    usedIn: p.readOnly ? "Demo data generation · read only" : (p.usedIn ?? []).join(", ") || "—",
  })).filter((r) => !wanted || Object.values(r).join(" ").toLowerCase().includes(wanted));
  return group(rows, (r) => r.category).map(([title, rs]) => ({
    title, table: table([["variable", "Variable"], ["name", "Name"]], [["value", "Value"], ["default", "Default"], ["usedIn", "Used in"]], rs),
  }));
}

/** Dynamic variables differ per counterparty, so only their definitions are shown, not values. */
function dynamicSections(catalog: FormulaCatalog, wanted: string): Section[] {
  const rows = [
    ...catalog.sources.map((s) => ({
      kind: s.group === "Variables" ? "Counterparty data" : "Calculated result", variable: s.label, name: name(s.id),
      scale: s.group === "Variables" && s.scale !== "0–100" ? "raw value" : s.scale,
    })),
    ...catalog.variables.inputs.map((v) => ({ kind: "Relationship and formula input", variable: v.label, name: name(v.id), scale: v.usedIn.join(", ") || "—" })),
  ].filter((r) => !wanted || Object.values(r).join(" ").toLowerCase().includes(wanted));
  return group(rows, (r) => r.kind).map(([title, rs]) => ({
    title, table: table([["variable", "Variable"], ["name", "Name"]], [["scale", "Scale / used in"]], rs),
  }));
}

const inputClass = "num h-8 w-28 rounded-md border bg-transparent px-2 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60";

/** Variables come live from the backend (http://127.0.0.1:8000). Static values can be edited here and saved back to it. */
export function Variables({ kind, search }: { kind: "static" | "dynamic"; search: string }) {
  const [catalog, setCatalog] = useState<FormulaCatalog | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<FormulaParameter | null>(null);
  const [fresh, setFresh] = useState({ name: "", label: "", value: "0" });
  const load = (next: FormulaCatalog) => { setCatalog(next); setDraft({}); };
  useEffect(() => { fetchFormulas().then(load).catch((e) => setError(String(e))); }, []);
  if (error && !catalog) return <p className="text-sm text-red-600">Backend not reachable on port 8000: {error}</p>;
  if (!catalog) return <p className="text-sm">Loading variables…</p>;

  const byKey = new Map<string, FormulaParameter>(catalog.variables.static.map((p) => [p.key, p]));
  const changed = catalog.variables.static.filter((p) => draft[p.key] !== undefined && draft[p.key] !== "" && Number(draft[p.key]) !== p.value);
  const invalid = (p: FormulaParameter) => { const v = draft[p.key]; return v !== undefined && (v === "" || Number.isNaN(Number(v)) || Number(v) < p.min || Number(v) > p.max); };
  const blocked = catalog.variables.static.some(invalid);

  // `run` keeps the backend's answer (the new catalog) or shows why it refused.
  const run = async (action: () => Promise<FormulaCatalog>) => {
    setBusy(true); setError("");
    try { load(await action()); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  };
  const save = () => run(async () => {
    const own = changed.filter((p) => !p.custom);
    let next = own.length ? await saveFormulas(Object.fromEntries(own.map((p) => [p.key, Number(draft[p.key])]))) : catalog;
    for (const p of changed.filter((c) => c.custom)) next = await updateStaticVariable(p.name!, { value: Number(draft[p.key]) });
    return next;
  });
  const add = () => run(async () => {
    const next = await addStaticVariable({ name: fresh.name.trim(), label: fresh.label.trim(), value: Number(fresh.value) });
    setFresh({ name: "", label: "", value: "0" });
    return next;
  });
  const confirmRemove = () => { const p = pending; setPending(null); if (p) void run(() => deleteStaticVariable(p.name!)); };

  /** The value cell holds the variable key; it is drawn as a number input, read-only variables as plain text. */
  const cell = ({ column, value }: { column?: { field?: string }; value: string }) => {
    const p = column?.field === "value" || column?.field === "name" ? byKey.get(value) : undefined;
    if (!p) return plainCell({ value });
    if (column?.field === "name") {
      return (
        <div className="flex items-center gap-2 px-2 py-1 text-sm">
          <span className="[overflow-wrap:anywhere]">{p.custom ? p.name : p.key}</span>
          {p.custom && <button className="rounded border px-2 text-xs text-red-600 disabled:opacity-50" disabled={busy} onClick={() => setPending(p)}>Delete</button>}
        </div>
      );
    }
    if (p.readOnly) return plainCell({ value: String(p.value) });
    return (
      <div className="px-2 py-1">
        <input type="number" step="any" min={p.min} max={p.max} className={`${inputClass} ${invalid(p) ? "border-red-500" : ""}`} aria-label={p.label}
          value={draft[p.key] ?? String(p.value)} onChange={(e) => setDraft((d) => ({ ...d, [p.key]: e.target.value }))} />
        <span className="ml-2 text-xs opacity-60">{p.min}–{p.max}</span>
      </div>
    );
  };

  const wanted = search.toLowerCase();
  const sections = kind === "static" ? staticSections(catalog, wanted) : dynamicSections(catalog, wanted);
  return (
    <JdmConfigProvider>
      {kind === "static" && (
        <div className="mb-4 flex flex-wrap items-end gap-3 text-sm">
          <label className="flex flex-col gap-1">Name (used in formulas)
            <input className={`${inputClass} w-44`} placeholder="my_variable" value={fresh.name} onChange={(e) => setFresh({ ...fresh, name: e.target.value })} /></label>
          <label className="flex flex-col gap-1">Label
            <input className={`${inputClass} w-56`} placeholder="My variable" value={fresh.label} onChange={(e) => setFresh({ ...fresh, label: e.target.value })} /></label>
          <label className="flex flex-col gap-1">Value
            <input type="number" step="any" className={inputClass} value={fresh.value} onChange={(e) => setFresh({ ...fresh, value: e.target.value })} /></label>
          <button className="rounded-md border px-3 py-1 disabled:opacity-50" disabled={busy || !fresh.name.trim() || !fresh.label.trim() || fresh.value === "" || Number.isNaN(Number(fresh.value))} onClick={add}>Add variable</button>
        </div>
      )}
      {kind === "static" && (
        <div className="mb-4 flex items-center gap-3 text-sm">
          <button className="rounded-md border px-3 py-1 disabled:opacity-50" disabled={busy || changed.length === 0 || blocked} onClick={save}>Save {changed.length || ""} change{changed.length === 1 ? "" : "s"}</button>
          <button className="rounded-md border px-3 py-1 disabled:opacity-50" disabled={busy || Object.keys(draft).length === 0} onClick={() => setDraft({})}>Discard</button>
          {blocked && <span className="text-red-600">A value is empty or outside its range.</span>}
          {error && <span className="text-red-600">{error}</span>}
        </div>
      )}
      <div className="space-y-8">
        {sections.map((s) => (
          <section key={s.title}>
            <h2 className="mb-3 text-base font-semibold">{s.title}</h2>
            <DecisionTable tableHeight="none" disabled disableHitPolicy cellRenderer={cell} value={s.table} />
          </section>
        ))}
      </div>
      <AlertDialog open={pending !== null} onOpenChange={(open) => { if (!open) setPending(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete variable?</AlertDialogTitle>
            <AlertDialogDescription>
              "{pending?.label}" ({pending?.name}) will be removed. Formulas that still use it must be changed first, otherwise the delete is refused.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={confirmRemove}>Delete</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </JdmConfigProvider>
  );
}
