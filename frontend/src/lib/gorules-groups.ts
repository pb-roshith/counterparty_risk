import type { FormulaCatalog } from "@/lib/api";

export interface TreeNode {
  /** Unique key; also the value kept in the URL: `formula:<id>`, `variables:static|dynamic`, `models:graph|tables`. */
  key: string;
  label: string;
  children?: TreeNode[];
}

// How the formula sections of the catalog are grouped in the sidebar.
const GROUPS: [group: string, sections: string[]][] = [
  ["Risk score", ["Overall risk", "Category scores"]],
  ["Contagion", ["Contagion"]],
  ["Early warning", ["Early warning"]],
  ["Relationships", ["Relationship graph scoring", "Relationship scores (editable weights)", "Relationship parameter formulas and rating scales"]],
  ["Rules & bands", ["Fixed rules and bands"]],
];
const SPLIT_ABOVE = 30;

const clean = (text: string) => text.replace(/[^\x20-\x7e]+/g, " ").replace(/\s+/g, " ").trim();

/** The sidebar tree, built from the live formula catalog. */
export function buildTree(catalog: FormulaCatalog | null): TreeNode[] {
  const formulaNodes = (formulas: { id: string; name: string }[]): TreeNode[] =>
    formulas.map((f) => ({ key: `formula:${f.id}`, label: clean(f.name) }));
  const formulas: TreeNode[] = [];
  for (const [group, titles] of GROUPS) {
    const sections = (catalog?.sections ?? []).filter((s) => titles.includes(s.title));
    const all = sections.flatMap((s) => s.formulas);
    if (all.length === 0) continue;
    formulas.push(sections.length > 1 && all.length > SPLIT_ABOVE
      ? { key: `group:${group}`, label: group, children: sections.filter((s) => s.formulas.length).map((s) => ({ key: `group:${group}/${s.title}`, label: s.title, children: formulaNodes(s.formulas) })) }
      : { key: `group:${group}`, label: group, children: formulaNodes(all) });
  }
  return [
    { key: "group:Formulas", label: "Formulas", children: formulas },
    { key: "group:Variables", label: "Variables", children: [{ key: "variables:static", label: "Static variables" }, { key: "variables:dynamic", label: "Dynamic variables" }] },
    { key: "group:Decision models", label: "Decision models", children: [{ key: "models:graph", label: "Graph" }, { key: "models:tables", label: "Tables" }] },
  ];
}

/** Keeps the nodes whose label matches, or that have a matching descendant. */
export function filterTree(nodes: TreeNode[], query: string): TreeNode[] {
  if (!query) return nodes;
  return nodes.flatMap((n): TreeNode[] => {
    if (n.label.toLowerCase().includes(query)) return [n];
    const children = n.children ? filterTree(n.children, query) : [];
    return children.length ? [{ ...n, children }] : [];
  });
}

/** Keys of the groups that contain `key`, outermost first; empty when it is not in the tree. */
export function ancestorKeys(nodes: TreeNode[], key: string, path: string[] = []): string[] {
  for (const n of nodes) {
    if (n.key === key) return path;
    const found = n.children ? ancestorKeys(n.children, key, [...path, n.key]) : [];
    if (found.length) return found;
  }
  return [];
}

