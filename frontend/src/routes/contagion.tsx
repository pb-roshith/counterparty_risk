import { ArrowRight, ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";

import { DemoBadge, MetricCard, PageHeader, ProvenanceTag } from "@/components/common/primitives";
import { formatRelationshipRisk, graphRiskStyle, levelFromScore, riskStyle } from "@/lib/risk";
import { cn } from "@/lib/utils";
import { useAppState } from "@/state/app-state";
import type { ContagionPath } from "@/types/risk";

function RelationshipConnector({ hop }: { hop: ContagionPath["hops"][number] }) {
  const score = hop.relationshipRiskScore;
  const level = score == null ? "UNKNOWN" : (hop.relationshipRiskLevel ?? levelFromScore(score));
  const tone = graphRiskStyle(level);

  return (
    <div className="flex w-40 shrink-0 flex-col items-center justify-center gap-1.5 px-2 text-center">
      <span className="text-xs font-medium leading-tight text-foreground">
        {hop.relationshipType}
      </span>
      <div aria-hidden="true" className={cn("flex w-full items-center", tone.text)}>
        <span className="h-px flex-1 bg-current" />
        <ArrowRight className="-ml-1 size-4" />
      </div>
      <span
        className={cn(
          "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-semibold tabular-nums text-foreground",
          tone.bg,
          tone.border,
        )}
      >
        <span aria-hidden="true" className={cn("size-1.5 rounded-full", tone.dot)} />
        {score == null
          ? "Risk unscored"
          : `${riskStyle(level).label} · ${formatRelationshipRisk(score)}`}
      </span>
    </div>
  );
}

export function ContagionPage() {
  const { dossier, openDetail } = useAppState();
  const paths = dossier.contagionPaths;
  const [page, setPage] = useState(0);
  const pageCount = Math.max(1, Math.ceil(paths.length / 10));
  useEffect(() => setPage(0), [dossier.company.id]);
  const currentPage = Math.min(page, pageCount - 1);
  const visiblePaths = paths.slice(currentPage * 10, currentPage * 10 + 10);

  const pagination = (
    <nav
      aria-label="Contagion paths pagination"
      className="flex items-center justify-between gap-3"
    >
      <Button
        variant="outline"
        size="sm"
        disabled={currentPage === 0}
        onClick={() => setPage(currentPage - 1)}
      >
        Previous
      </Button>
      <span className="text-sm text-muted-foreground">
        {paths.length
          ? `${currentPage * 10 + 1}–${Math.min((currentPage + 1) * 10, paths.length)} of ${paths.length}`
          : "0 paths"}
      </span>
      <Button
        variant="outline"
        size="sm"
        disabled={currentPage >= pageCount - 1}
        onClick={() => setPage(currentPage + 1)}
      >
        Next
      </Button>
    </nav>
  );

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Contagion"
        title="How risk could spread"
        description="Each path traces distress from the counterparty through connected entities, and shows where it returns to the bank."
        actions={<DemoBadge />}
      />

      <div className="grid gap-3 sm:grid-cols-2">
        <MetricCard label="Transmission paths" value={paths.length} accent />
        <MetricCard
          label="Total exposure"
          money={dossier.exposure.total}
          provenance={dossier.exposure.provenance}
        />
      </div>

      <div className="space-y-3">
        {pagination}
        {visiblePaths.map((path) => {
          return (
            <article key={path.id} className="panel overflow-hidden">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3 sm:px-5">
                <h2 className="text-sm font-semibold text-foreground">
                  {path.transmissionChannel}
                </h2>
                <ProvenanceTag provenance={path.provenance} />
              </header>

              <div className="overflow-x-auto bg-muted/35">
                <div className="mx-auto flex w-max items-stretch px-4 py-5 sm:px-5">
                  {path.hops.map((hop, i) => (
                    <div key={`${hop.entityId}-${i}`} className="flex shrink-0 items-stretch">
                      <button
                        type="button"
                        onClick={() =>
                          openDetail({
                            kind: "ENTITY",
                            title: hop.entityName,
                            subtitle: `${hop.entityType.toLowerCase()} · hop ${i + 1} of ${path.hops.length}`,
                            provenance: path.provenance,
                            rows: [
                              { label: "Entity ID", value: hop.entityId },
                              { label: "Relationship", value: hop.relationshipType ?? "—" },
                              { label: "Channel", value: path.transmissionChannel },
                            ],
                            actions: [{ label: "View Graph", to: "/relationships" }],
                          })
                        }
                        className={cn(
                          "group flex w-44 items-center justify-between gap-2 rounded-lg border bg-surface p-3 text-left shadow-xs transition hover:border-primary/50 hover:shadow-raised focus-visible:outline-2 focus-visible:outline-ring sm:w-48",
                          i === 0 ? "border-primary/40" : "border-border",
                        )}
                      >
                        <span className="min-w-0">
                          <span className="block text-[11px] font-medium text-muted-foreground">
                            {i === 0 ? "Starting counterparty" : hop.entityType}
                          </span>
                          <span className="mt-1 block text-sm leading-snug font-semibold wrap-anywhere text-foreground">
                            {hop.entityName}
                          </span>
                        </span>
                        <ChevronRight
                          aria-hidden="true"
                          className="size-3.5 shrink-0 text-muted-foreground group-hover:text-primary"
                        />
                      </button>
                      {path.hops[i + 1] && <RelationshipConnector hop={path.hops[i + 1]} />}
                    </div>
                  ))}
                </div>
              </div>
            </article>
          );
        })}
        {pagination}
      </div>
    </div>
  );
}
