
import { useEffect, useMemo, useState } from "react";
import { Info } from "lucide-react";

import { formatRelationshipRisk } from "@/lib/risk";
import { DemoBadge, PageHeader, ProvenanceTag, Section } from "@/components/common/primitives";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { RelationshipGraph, type GraphFilters } from "@/components/graph/RelationshipGraph";
import { edgeDetail, nodeDetail, relationshipDetail } from "@/lib/detail";
import { entityLabel } from "@/data/demo";
import { useAppState } from "@/state/app-state";

function RelationshipScoringInfo() {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="icon" className="size-8 shrink-0" aria-label="Relationship scoring criteria">
          <Info className="size-4" aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        aria-labelledby="relationship-scoring-title"
        className="max-h-[var(--radix-popover-content-available-height)] w-[25rem] max-w-[calc(100vw_-_2rem)] space-y-4 overflow-y-auto text-sm"
      >
        <h3 id="relationship-scoring-title" className="font-semibold">Relationship scoring criteria</h3>
        <div className="space-y-2">
          <h4 className="font-medium">Risk score</h4>
          <p className="text-muted-foreground">
            Add the contributions below (maximum 60 + 30 + 10 = 100). The score starts at 0.
          </p>
          <dl className="space-y-2">
            <div>
              <dt className="font-medium">Evidence and key attributes · up to 60 points</dt>
              <dd>Multiply the 0–100 evidence score by 0.60. The applicable attributes depend on the relationship type.</dd>
            </div>
            <div>
              <dt className="font-medium">Sanctions-list match · 30 points</dt>
              <dd>Apply once if either entity has a sanctions-list match.</dd>
            </div>
            <div>
              <dt className="font-medium">Shared address · 10 points</dt>
              <dd>Apply when both entities share an address used by at least four distinct companies or people.</dd>
            </div>
          </dl>
        </div>
        <div className="space-y-2 border-t border-border pt-3">
          <h4 className="font-medium">Evidence score</h4>
          <p className="text-muted-foreground">
            A 0–100 score taken from the key attributes of the relationship, in three steps.
          </p>
          <ol className="list-decimal space-y-2 pl-5">
            <li>
              <span className="font-medium">Read the value.</span> The attribute used depends on the relationship type:
              a percentage (guarantee coverage, purchase or revenue share, commodity dependency, ownership and
              voting rights), months until a maturity, refinancing or policy-expiry date, or a weighted
              geographic share (40% revenue, 30% assets, 30% supplier).
            </li>
            <li>
              <span className="font-medium">Rate it 1–5.</span> The value is mapped to a rating using the configured
              rating bands. Some types use fixed ratings: formal group classification (borrower 3, economic 4,
              regulatory connected 5), joint-venture reserved matters (4), branch of head office (5), and
              sponsor ownership (above 50% is 5, 20–50% is 3, 10–20% is 2, below 10% is 1).
            </li>
            <li>
              <span className="font-medium">Convert to 0–100.</span> Evidence score = (rating − 1) ÷ 4 × 100.
              Evidence points = 0.60 × evidence score.
            </li>
          </ol>
          <p className="text-muted-foreground">
            If the attribute is missing, or a date has already passed, evidence is unavailable and adds 0 points.
          </p>
        </div>
      </PopoverContent>
    </Popover>
  );
}

export function RelationshipsPage() {
  const { dossier, openDetail } = useAppState();
  const [selectedDirectId, setSelectedDirectId] = useState<string | null>(null);
  const [selectedRelationType, setSelectedRelationType] = useState("ALL");
  const [graphLevel, setGraphLevel] = useState<"LEVEL_1" | "LEVEL_2">("LEVEL_1");

  useEffect(() => {
    setSelectedDirectId(null);
    setSelectedRelationType("ALL");
    setGraphLevel("LEVEL_1");
  }, [dossier.company.id]);

  const filters: GraphFilters = { levels: "ALL", riskLevels: [] };

  const directRows = useMemo(() => dossier.relationships.filter((row) => row.level === "LEVEL_1"), [dossier.relationships]);
  const relationTypes = useMemo(() => [...new Set(directRows.map((row) => row.type))].sort(), [directRows]);
  const directNodes = useMemo(() => {
    const ids = new Set(directRows.map((row) => row.entityA === dossier.graph.centerId ? row.entityB : row.entityA));
    return dossier.graph.nodes.filter((node) => ids.has(node.id));
  }, [directRows, dossier.graph]);
  const directNodeIds = useMemo(() => new Set(directNodes.map((node) => node.id)), [directNodes]);
  const expandedRows = useMemo(() => selectedDirectId ? dossier.relationships.filter(
    (row) => row.level === "LEVEL_2" && (row.entityA === selectedDirectId || row.entityB === selectedDirectId),
  ) : [], [dossier.relationships, selectedDirectId]);
  const visibleDirectRows = useMemo(() => selectedDirectId ? directRows.filter(
    (row) => row.entityA === selectedDirectId || row.entityB === selectedDirectId,
  ) : directRows.filter((row) => selectedRelationType === "ALL" || row.type === selectedRelationType), [directRows, selectedDirectId, selectedRelationType]);
  const rows = useMemo(() => graphLevel === "LEVEL_2"
    ? dossier.relationships.filter((row) => row.level === "LEVEL_1" || row.level === "LEVEL_2")
    : [...visibleDirectRows, ...expandedRows], [graphLevel, dossier.relationships, visibleDirectRows, expandedRows]);

  const graphData = useMemo(() => {
    const relationshipIds = new Set(rows.map((row) => row.relationshipId));
    const edges = dossier.graph.edges.filter((edge) => relationshipIds.has(edge.relationshipId));
    const nodeIds = new Set([dossier.graph.centerId, ...edges.flatMap((edge) => [edge.from, edge.to])]);
    const nodes = dossier.graph.nodes.filter((node) => nodeIds.has(node.id));
    return { ...dossier.graph, edges, nodes };
  }, [dossier.graph, rows]);
  const selectedDirectNode = directNodes.find((node) => node.id === selectedDirectId);
  const nodeLabels = useMemo(() => new Map(dossier.graph.nodes.map((node) => [node.id, node.label])), [dossier.graph.nodes]);
  const label = (id: string) => nodeLabels.get(id) ?? entityLabel(id);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Relationship intelligence"
        title="Relationship graph"
        description="Who the counterparty is connected to, how strong each connection is, and how risk could travel along it."
        actions={
          <>
            <DemoBadge />
            {selectedDirectId && <Button variant="outline" size="sm" onClick={() => setSelectedDirectId(null)}>Back to Level 1</Button>}
          </>
        }
      />

      <p className="text-sm text-muted-foreground">
        {graphLevel === "LEVEL_2"
          ? "Showing all Level 1 and Level 2 relationships."
          : selectedDirectNode
          ? `Showing ${expandedRows.length} further relationship${expandedRows.length === 1 ? "" : "s"} for ${selectedDirectNode.label}. Use Back to Level 1 to choose another node.`
          : "Showing Level 1 relationships. Select a direct node to expand its relationships."}
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-1" role="group" aria-label="Graph level">
          {(["LEVEL_1", "LEVEL_2"] as const).map((level) => (
            <Button key={level} size="sm" variant={graphLevel === level ? "default" : "outline"}
              aria-pressed={graphLevel === level}
              onClick={() => { setGraphLevel(level); setSelectedDirectId(null); }}>
              {level === "LEVEL_1" ? "Level 1" : "Level 2"}
            </Button>
          ))}
        </div>
      {graphLevel === "LEVEL_1" && !selectedDirectId && (
        <>
          <label htmlFor="relation-type-filter" className="text-sm font-medium">Relation type</label>
          <Select value={selectedRelationType} onValueChange={setSelectedRelationType}>
            <SelectTrigger id="relation-type-filter" className="w-[240px] bg-surface">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="ALL">All relations</SelectItem>
              {relationTypes.map((type) => <SelectItem key={type} value={type}>{type}</SelectItem>)}
            </SelectContent>
          </Select>
        </>
      )}
      </div>
      <RelationshipGraph
        key={`${dossier.company.id}-${graphLevel}-${selectedDirectId ?? "all"}`}
        data={graphData}
        mode="RELATIONSHIP"
        layout={graphLevel === "LEVEL_2" ? "clusters" : "radial"}
        height={graphLevel === "LEVEL_2" ? 800 : 620}
        filters={filters}
        onSelectNode={(node) => {
          if (graphLevel === "LEVEL_1" && directNodeIds.has(node.id)) {
            setSelectedDirectId(node.id);
          }
          openDetail(nodeDetail(node, dossier.relationships, label, { showExposure: false }));
        }}
        onSelectEdge={(edge) => openDetail(edgeDetail(edge, dossier.relationships, label))}
      />

      <Section
        title={`Relationship register · ${rows.length}`}
        description="Every mapped relationship with risk score and source."
        actions={
          <div className="ml-auto flex items-center gap-2">
            <ProvenanceTag provenance={dossier.company.provenance} />
            <RelationshipScoringInfo />
          </div>
        }
        dense
      >
        <div>
          <table className="w-full table-fixed text-sm [overflow-wrap:anywhere] [&_td]:px-2 [&_th]:px-2 sm:[&_td]:px-4 sm:[&_th]:px-4">
            <thead>
              <tr className="border-b border-border bg-surface-muted text-left">
                <th className="label-caps py-2">Entity A</th>
                <th className="label-caps py-2">Relationship</th>
                <th className="label-caps py-2">Entity B</th>
                <th className="label-caps w-[16%] py-2">Level</th>
                <th className="label-caps w-[16%] py-2 text-right">Risk score</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((rel) => (
                <tr
                  key={rel.relationshipId}
                  onClick={() => openDetail(relationshipDetail(rel, label, dossier.relationships))}
                  className="cursor-pointer border-b border-border/70 last:border-0 hover:bg-surface-muted"
                >
                  <td className="py-2.5 font-medium text-foreground">{label(rel.entityA)}</td>
                  <td className="py-2.5">
                    <span className="rounded-sm border border-border bg-surface-muted px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                      {rel.type}
                    </span>
                  </td>
                  <td className="py-2.5 font-medium text-foreground">{label(rel.entityB)}</td>
                  <td className="py-2.5 text-xs">{rel.level.replace("_", " ")}</td>
                  <td className="num py-2.5 text-right">{formatRelationshipRisk(rel.riskScore)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>

    </div>
  );
}
