import { useEffect, useMemo, useState } from "react";
import { cn } from "@/lib/utils";
import { fetchCounterpartyVariables, type FormulaCatalog, type FormulaParameter } from "@/lib/api";
import { useAppState } from "@/state/app-state";

type Mode = "static" | "dynamic";

const MODES: { id: Mode; label: string; hint: string }[] = [
  { id: "static", label: "Static variables", hint: "Same for every counterparty. Edit a value and apply it to recalculate." },
  { id: "dynamic", label: "Dynamic variables", hint: "Different for each counterparty. Taken from its data or calculated, so they cannot be edited here." },
];

interface Props {
  catalog: FormulaCatalog;
  draft: Record<string, string>;
  search: string;
  onChange: (key: string, value: string) => void;
  busy: boolean;
  onSave: (parameter: FormulaParameter, value: number) => void;
}

const formatValue = (value: number | undefined) =>
  value === undefined ? "—" : value.toLocaleString(undefined, { maximumFractionDigits: 4 });

export function VariablesPanel({ catalog, draft, search, onChange, busy, onSave }: Props) {
  const { counterparties, counterpartyId } = useAppState();
  const [mode, setMode] = useState<Mode>("static");
  const [selected, setSelected] = useState(counterpartyId);
  const [values, setValues] = useState<Record<string, number> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const entityId = counterparties.some((c) => c.id === selected) ? selected : (counterparties[0]?.id ?? "");

  useEffect(() => {
    const controller = new AbortController();
    setValues(null);
    setError(null);
    if (mode !== "dynamic" || !entityId) return () => controller.abort();
    fetchCounterpartyVariables(entityId, controller.signal)
      .then(setValues)
      .catch((e: Error) => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [mode, entityId, catalog.version]);

  const staticGroups = useMemo(() => {
    const groups = new Map<string, FormulaParameter[]>();
    for (const p of catalog.variables.static) {
      if (search && !`${p.label} ${p.key} ${p.category ?? ""} ${(p.usedIn ?? []).join(" ")}`.toLowerCase().includes(search)) continue;
      const title = p.category ?? "Other";
      groups.set(title, [...(groups.get(title) ?? []), p]);
    }
    return [...groups.entries()];
  }, [catalog, search]);
  const dynamicGroups = useMemo(
    () => ["Variables", "Formula results"].map((group): [string, FormulaCatalog["sources"]] => [
      group === "Variables" ? "Counterparty data" : "Calculated results",
      catalog.sources.filter((s) => s.group === group && (!search || `${s.label} ${s.id}`.toLowerCase().includes(search))),
    ]).filter(([, rows]) => rows.length > 0),
    [catalog, search],
  );

  const inputRows = useMemo(
    () => catalog.variables.inputs.filter((s) => !search || `${s.label} ${s.id} ${s.usedIn.join(" ")}`.toLowerCase().includes(search)),
    [catalog, search],
  );

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 border-b border-border px-4 py-3">
        <div role="group" aria-label="Variable type" className="inline-flex rounded-md border border-border p-0.5">
          {MODES.map((m) => (
            <button key={m.id} type="button" aria-pressed={mode === m.id} onClick={() => setMode(m.id)}
              className={cn("rounded px-3 py-1.5 text-xs font-medium", mode === m.id ? "bg-primary text-primary-foreground" : "hover:bg-surface-muted")}>
              {m.label} <span className="opacity-70">{m.id === "static" ? catalog.variables.static.length : catalog.sources.length + catalog.variables.inputs.length}</span>
            </button>
          ))}
        </div>
        <p className="min-w-0 flex-1 text-xs text-muted-foreground">{MODES.find((m) => m.id === mode)!.hint}</p>
        {mode === "dynamic" && counterparties.length > 0 && (
          <select aria-label="Counterparty" value={entityId} onChange={(e) => setSelected(e.target.value)}
            className="h-9 max-w-xs rounded-md border border-input bg-transparent px-2 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
            {counterparties.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        )}
      </div>

      {mode === "static" && staticGroups.length === 0 && <p className="px-4 py-6 text-sm text-muted-foreground">No static variables match.</p>}
      {mode === "static" && staticGroups.map(([title, rows]) => (
        <div key={title} className="border-b border-border last:border-0">
          <h3 className="label-caps flex items-center justify-between bg-surface-muted px-4 py-2">
            <span>{title}</span>
            <span className="text-muted-foreground">{rows.length}</span>
          </h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="text-muted-foreground">
                <tr>
                  <th className="px-4 py-2 font-medium">Variable</th>
                  <th className="px-4 py-2 font-medium">Name</th>
                  <th className="px-4 py-2 font-medium">Used in</th>
                  <th className="px-4 py-2 text-right font-medium">Default</th>
                  <th className="px-4 py-2 text-right font-medium">Value</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((p) => {
                  const value = Number(draft[p.key]);
                  const dirty = value !== p.value;
                  const valid = draft[p.key] !== "" && !Number.isNaN(value) && value >= p.min && value <= p.max;
                  return (
                    <tr key={p.key} className="border-t border-border/70">
                      <td className="px-4 py-2 text-foreground">{p.label}</td>
                      <td className="num px-4 py-2 text-muted-foreground">{p.key}</td>
                      <td className="px-4 py-2 text-muted-foreground">{p.readOnly ? "Demo data generation · read only" : (p.usedIn ?? []).join(", ") || "—"}</td>
                      <td className="num px-4 py-2 text-right text-muted-foreground">{p.default}{p.edited ? " · customised" : ""}</td>
                      <td className="whitespace-nowrap px-4 py-1.5 text-right">
                        <input
                          type="number"
                          step="any"
                          min={p.min}
                          max={p.max}
                          disabled={p.readOnly}
                          aria-label={p.label}
                          value={draft[p.key] ?? ""}
                          onChange={(e) => onChange(p.key, e.target.value)}
                          className={cn(
                            "num h-8 w-28 rounded-md border bg-transparent px-2 text-right text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60",
                            dirty ? "border-primary" : "border-input",
                          )}
                        />
                        {!p.readOnly && (
                          <button type="button" onClick={() => onSave(p, value)} disabled={busy || !dirty || !valid}
                            title={valid ? undefined : `Must be between ${p.min} and ${p.max}`}
                            className="ml-2 rounded-md bg-primary px-2.5 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50">Save</button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ))}

      {mode === "dynamic" && error && <p role="alert" className="border-b border-border px-4 py-2 text-xs text-destructive">{error}</p>}
      {mode === "dynamic" && counterparties.length === 0 && (
        <p className="border-b border-border px-4 py-2 text-xs text-muted-foreground">No counterparties yet, so there are no values to show.</p>
      )}
      {mode === "dynamic" && inputRows.length > 0 && (
        <div className="border-b border-border last:border-0">
          <h3 className="label-caps flex items-center justify-between bg-surface-muted px-4 py-2">
            <span>Relationship and formula inputs</span>
            <span className="text-muted-foreground">{inputRows.length}</span>
          </h3>
          <div>
            <table className="w-full table-fixed text-left text-xs [overflow-wrap:anywhere]">
              <thead className="text-muted-foreground">
                <tr>
                  <th className="px-4 py-2 font-medium">Variable</th>
                  <th className="px-4 py-2 font-medium">Name</th>
                  <th className="px-4 py-2 font-medium">Used in</th>
                </tr>
              </thead>
              <tbody>
                {inputRows.map((s) => (
                  <tr key={s.id} className="border-t border-border/70">
                    <td className="px-4 py-2 text-foreground">{s.label}</td>
                    <td className="num px-4 py-2 text-muted-foreground">{s.id.slice(s.id.indexOf(":") + 1)}</td>
                    <td className="px-4 py-2 text-muted-foreground">{s.usedIn.join(", ") || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {mode === "dynamic" && dynamicGroups.length === 0 && inputRows.length === 0 && <p className="px-4 py-6 text-sm text-muted-foreground">No dynamic variables match.</p>}
      {mode === "dynamic" && dynamicGroups.map(([title, rows]) => (
        <div key={title} className="border-b border-border last:border-0">
          <h3 className="label-caps flex items-center justify-between bg-surface-muted px-4 py-2">
            <span>{title}</span>
            <span className="text-muted-foreground">{rows.length}</span>
          </h3>
          <div>
            <table className="w-full table-fixed text-left text-xs [overflow-wrap:anywhere]">
              <thead className="text-muted-foreground">
                <tr>
                  <th className="px-4 py-2 font-medium">Variable</th>
                  <th className="px-4 py-2 font-medium">Name</th>
                  <th className="px-4 py-2 font-medium">Scale</th>
                  <th className="px-4 py-2 text-right font-medium">Value</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((s) => (
                  <tr key={s.id} className="border-t border-border/70">
                    <td className="px-4 py-2 text-foreground">{s.label}</td>
                    <td className="num px-4 py-2 text-muted-foreground">{s.id.slice(s.id.indexOf(":") + 1)}</td>
                    <td className="px-4 py-2 text-muted-foreground">{title === "Counterparty data" && s.scale !== "0–100" ? "raw value" : s.scale}</td>
                    <td className="num px-4 py-2 text-right text-foreground">{values ? formatValue(values[s.id]) : entityId && !error ? "…" : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
}
