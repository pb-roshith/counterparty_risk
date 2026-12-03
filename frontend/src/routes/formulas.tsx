import { DemoBadge, PageHeader } from "@/components/common/primitives";
import { FormulaEditor } from "@/components/formulas/FormulaEditor";

export function FormulasPage() {
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Methodology"
        title="Formulas"
        description="The formulas, weights and thresholds behind every score and indicator. Edits apply across the whole application."
        actions={<DemoBadge />}
      />
      <FormulaEditor />
    </div>
  );
}
