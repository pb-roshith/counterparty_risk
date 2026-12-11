import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { Bookmark, ChevronDown, ChevronRight, Folder, Grid2x2, Search } from "lucide-react";
import "@fontsource/nunito-sans/400.css";
import "@fontsource/nunito-sans/600.css";
import "@fontsource/nunito-sans/700.css";
import "@gorules/jdm-editor/dist/style.css";
import { cn } from "@/lib/utils";
import { fetchFormulas, type FormulaCatalog } from "@/lib/api";
import { ancestorKeys, buildTree, filterTree, type TreeNode } from "@/lib/gorules-groups";
import { FormulaNavContext, FormulaView } from "@/components/rules/formula-view";
import { Variables } from "@/components/rules/variables-view";
import { Rules, modelNames } from "@/components/rules/rules-view";

// Sidebar icons: a folder (pink) for a group of groups, a component (blue) for a group of items, a story bookmark (teal) for an item.
const isLeaf = (n: TreeNode) => !n.children;
const iconFor = (n: TreeNode) => isLeaf(n)
  ? <Bookmark className="size-4 shrink-0 text-[#37d5d3]" />
  : n.children!.every(isLeaf) ? <Grid2x2 className="size-4 shrink-0 text-[#1ea7fd]" /> : <Folder className="size-4 shrink-0 text-[#ff4785]" />;

interface TreeProps { nodes: TreeNode[]; selected: string; open: Set<string>; forceOpen: boolean; onToggle: (key: string) => void; onSelect: (key: string) => void; depth?: number }

function Tree({ nodes, selected, open, forceOpen, onToggle, onSelect, depth = 1 }: TreeProps) {
  return (
    <ul className="space-y-0.5">
      {nodes.map((n) => {
        const expanded = forceOpen || open.has(n.key);
        const active = selected === n.key;
        return (
          <li key={n.key}>
            <button type="button" style={{ paddingLeft: 8 + depth * 16 }} aria-expanded={n.children ? expanded : undefined} aria-current={active || undefined}
              onClick={() => (n.children ? onToggle(n.key) : onSelect(n.key))}
              className={cn("group/row flex w-full items-center gap-2.5 rounded-md py-2 pr-2 text-left text-[15px] transition-colors",
                active ? "bg-[#0b6bff] font-semibold text-white" : "text-[#c9cdcf] hover:bg-white/10")}>
              {n.children ? (
                // The group's icon turns into its expand / collapse arrow while the row is hovered.
                <span className="relative flex size-4 shrink-0 items-center justify-center">
                  <span className="group-hover/row:hidden">{iconFor(n)}</span>
                  <span className="hidden group-hover/row:block">{expanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}</span>
                </span>
              ) : iconFor(n)}
              <span className="min-w-0 flex-1 truncate">{n.label}</span>
            </button>
            {n.children && expanded && <Tree nodes={n.children} selected={selected} open={open} forceOpen={forceOpen} onToggle={onToggle} onSelect={onSelect} depth={depth + 1} />}
          </li>
        );
      })}
    </ul>
  );
}

/** Rule Management: browse and edit the formulas, variables and decision models behind the scores. */
export function GoRulesPage() {
  const [params, setParams] = useSearchParams();
  const [catalog, setCatalog] = useState<FormulaCatalog | null>(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [rulesClosed, setRulesClosed] = useState(false);
  // Every group starts collapsed; opening a link to an item (?view=...) opens just the groups above it.
  const [open, setOpen] = useState<Set<string>>(new Set());

  useEffect(() => { fetchFormulas().then(setCatalog).catch((e: Error) => setError(e.message)); }, []);
  const tree = useMemo(() => buildTree(catalog), [catalog]);
  const search = query.trim().toLowerCase();
  const visible = useMemo(() => filterTree(tree, search), [tree, search]);
  const reveal = (key: string) => setOpen((o) => new Set([...o, ...ancestorKeys(tree, key)]));
  const toggle = (key: string) => setOpen((o) => { const next = new Set(o); if (next.has(key)) next.delete(key); else next.add(key); return next; });
  const requested = params.get("view");
  useEffect(() => { if (requested) setOpen((o) => new Set([...o, ...ancestorKeys(tree, requested)])); }, [tree]); // eslint-disable-line react-hooks/exhaustive-deps

  const selected = requested ?? "";
  const model = modelNames.includes(params.get("model") ?? "") ? params.get("model")! : modelNames[0]!;
  const select = (view: string) => { reveal(view); setParams((p) => { const next = new URLSearchParams(p); next.set("view", view); return next; }); };
  const selectModel = (name: string) => setParams((p) => { const next = new URLSearchParams(p); next.set("model", name); return next; });

  const [kind, value = ""] = [selected.slice(0, selected.indexOf(":")), selected.slice(selected.indexOf(":") + 1)];
  let content: React.ReactNode;
  if (kind === "formula") content = <FormulaView key={value} formulaId={value} />;
  else if (kind === "variables") content = <Variables key={value} kind={value === "dynamic" ? "dynamic" : "static"} search="" />;
  else if (kind === "models") {
    content = (
      <div className="space-y-3">
        <label className="flex items-center gap-2 text-xs">Model
          <select value={model} onChange={(e) => selectModel(e.target.value)} className="h-8 rounded-md border border-input bg-transparent px-2 text-sm">
            {modelNames.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
        <Rules key={`${model}-${value}`} model={model} view={value === "tables" ? "tables" : "graph"} />
      </div>
    );
  } else {
    // Nothing is selected until the user opens an item.
    content = (
      <div className="flex min-h-[60vh] flex-col items-center justify-center gap-2 text-center">
        <h1 className="text-2xl font-semibold">Rule Management</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          Select a formula, variable set or decision model from the panel on the left to view and manage it.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-1 flex-col lg:flex-row">
        <aside className="shrink-0 bg-[#1b1c1d] p-3 font-['Nunito_Sans',ui-sans-serif,system-ui,sans-serif] text-[#c9cdcf] lg:sticky lg:top-[57px] lg:h-[calc(100vh-57px)] lg:w-72 lg:self-start lg:overflow-y-auto">
          <label className="mb-4 flex h-10 items-center gap-2 rounded-lg border border-white/15 px-3 focus-within:border-[#1ea7fd]">
            <Search className="size-4 shrink-0 text-[#c9cdcf]/70" />
            <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find components" aria-label="Search rules"
              className="w-full bg-transparent text-[15px] text-white placeholder:text-[#c9cdcf]/60 focus:outline-none" />
          </label>
          <button type="button" aria-expanded={!rulesClosed} onClick={() => setRulesClosed((c) => !c)}
            className="mb-1 flex w-full items-center gap-2 px-2 py-1.5 text-left text-[15px] font-semibold text-[#c9cdcf]/80 hover:text-white">
            {rulesClosed ? <ChevronRight className="size-4" /> : <ChevronDown className="size-4" />}Rules
          </button>
          {!rulesClosed && <Tree nodes={visible} selected={selected} open={open} forceOpen={search !== ""} onToggle={toggle} onSelect={select} />}
        </aside>
        <div className="min-w-0 flex-1 bg-surface p-6">
          {error && <p role="alert" className="mb-3 text-xs text-destructive">Backend not reachable: {error}</p>}
          <FormulaNavContext.Provider value={(id) => select(`formula:${id}`)}>{content}</FormulaNavContext.Provider>
        </div>
    </div>
  );
}
