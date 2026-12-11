import { DecisionGraph, DecisionTable, JdmConfigProvider, type DecisionGraphType, type DecisionTableType } from "@gorules/jdm-editor";

// The decision models the backend serves at /api/formulas/models/<name>.json
const files = import.meta.glob("../../../../backend/app/configuration/models/*.json", { eager: true, import: "default" }) as Record<string, DecisionGraphType>;
export const models = Object.fromEntries(Object.entries(files).map(([path, graph]) => [path.split("/").pop()!.replace(".json", ""), graph]));
export const modelNames = Object.keys(models);

export interface RulesProps { model: string; view: "graph" | "tables" }

export function Rules({ model, view }: RulesProps) {
  const graph = models[model]!;
  const tables = graph.nodes.filter((n) => n.type === "decisionTableNode");
  return (
    <JdmConfigProvider>
      {view === "graph" ? (
        <div style={{ height: "80vh" }}><DecisionGraph value={graph} disabled /></div>
      ) : (
        <div className="space-y-6">
          {tables.map((n) => (
            <section key={n.id}>
              <h3 className="mb-2 text-sm font-semibold">{n.name}</h3>
              <DecisionTable tableHeight="none" value={n.content as DecisionTableType} disabled />
            </section>
          ))}
        </div>
      )}
    </JdmConfigProvider>
  );
}
