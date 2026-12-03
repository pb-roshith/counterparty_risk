import type { ManufacturedCounterparty } from "@/lib/api";
import { formatMoney } from "@/lib/risk";
import type { DetailPayload } from "@/state/app-state";
import type { CounterpartyDossier, WorkoutStep } from "@/types/risk";

/** Number for a workout line: rounded, without trailing zeros. */
const num = (value: number, digits = 2) => String(Number(value.toFixed(digits)));
const step = (label: string, work: string, result: number, digits = 2): WorkoutStep => ({ label, work, result: num(result, digits) });

/** Collateral → recovery chain, using the same inputs as the backend recovery estimate. */
function recoveryWorkout(record: ManufacturedCounterparty): WorkoutStep[] {
  const ead = record.exposure.ead;
  const market = record.collateral_market_value?.amount ?? 0;
  const haircut = record.collateral_haircut ?? 0;
  const lgd = record.exposure.lgd;
  const eligible = market * (1 - haircut);
  const unsecured = Math.max(0, ead - eligible);
  const recovery = Math.min(ead, eligible + unsecured * (1 - lgd));
  return [
    step("Post-haircut collateral", `${num(market)} × (1 − ${haircut})`, eligible),
    step("Unsecured exposure", `max(0, ${num(ead)} − ${num(eligible)})`, unsecured),
    step("Estimated recovery", `min(${num(ead)}, ${num(eligible)} + ${num(unsecured)} × (1 − ${lgd}))`, recovery),
    step("Recovery percentage", `${num(recovery)} ÷ ${num(ead)} × 100 (rounded)`, ead > 0 ? Math.round(recovery / ead * 100) : 0),
  ];
}

/** "Count of …" cards: list what was counted, then the count. */
const countWorkout = (label: string, items: string[]): WorkoutStep[] => [
  { label, work: items.length ? items.join(", ") : "none", result: String(items.length) },
];

/** Shared calculation descriptions for metrics wherever they appear. */
export function metricDetail(label: string, dossier: CounterpartyDossier, record?: ManufacturedCounterparty): DetailPayload | undefined {
  const { exposure: e, recovery: r } = dossier;
  const exposureRows = [
    { label: "Total exposure (EAD)", value: formatMoney(e.total) },
    { label: "Collateral held", value: formatMoney(e.collateral) },
  ];
  const collateralWorkout = record?.collateral_market_value
    ? [step("Collateral held", `${num(record.collateral_market_value.amount)} × (1 − ${record.collateral_haircut ?? 0})`,
        record.collateral_market_value.amount * (1 - (record.collateral_haircut ?? 0)))]
    : undefined;
  if (label === "Eligible collateral") {
    const marketValue = record?.collateral_market_value;
    const haircut = record?.collateral_haircut ?? r.blendedHaircutPct / 100;
    return {
      kind: "RISK", title: label, subtitle: "Collateral calculation and available inputs",
      narrative: "This card shows the collateral value before haircuts. The recovery calculation applies the haircut to determine the eligible amount used for recovery.",
      reasons: [
        marketValue ? "Displayed eligible collateral = collateral market value (before haircut)" : record ? "Displayed eligible collateral = collateral held (fallback when market value is unavailable)" : "Displayed eligible collateral = the supplied recovery.eligibleCollateral value",
        "Eligible collateral used for recovery = collateral market value × (1 - haircut)",
      ],
      rows: [
        { label: "Displayed eligible collateral", value: formatMoney(r.eligibleCollateral) },
        { label: "Collateral market value", value: marketValue ? formatMoney(marketValue) : record ? "Not available in the current data" : formatMoney(r.eligibleCollateral) },
        { label: "Haircut", value: `${Number((haircut * 100).toFixed(2))}%` },
        { label: "Calculation", value: `${marketValue?.amount ?? r.eligibleCollateral.amount} × (1 - ${haircut})` },
        { label: "Post-haircut value used for recovery", value: formatMoney(e.collateral) },
      ],
      workout: collateralWorkout,
      provenance: r.provenance,
    };
  }
  const indicatorNames = (match: (status: string, adverse: boolean) => boolean) =>
    dossier.indicators.filter((item) => match(item.status, Boolean(item.adverse))).map((item) => item.indicator);
  const actionNames = (match: (priority: string, status: string) => boolean) =>
    dossier.actions.filter((item) => match(item.priority, item.status)).map((item) => item.recommendedAction);
  const pathExposures = dossier.contagionPaths.map((path) => path.exposure.amount);
  const formulas: Record<string, { formula: string; rows?: DetailPayload["rows"]; workout?: WorkoutStep[] | undefined }> = {
    "Total exposure": { formula: record ? "Total exposure = funded exposure + unfunded exposure." : "Total exposure = funded exposure + unfunded exposure + potential future exposure", rows: [
      { label: "Funded exposure", value: formatMoney(e.funded) },
      { label: "Unfunded exposure", value: formatMoney(e.unfunded) },
      { label: "Potential future exposure", value: formatMoney(e.potentialFutureExposure) },
      { label: "Total exposure", value: formatMoney(e.total) },
    ], workout: record
      ? [step("Total exposure", `${num(e.funded.amount)} + ${num(e.unfunded.amount)}`, e.funded.amount + e.unfunded.amount)]
      : [step("Total exposure", `${num(e.funded.amount)} + ${num(e.unfunded.amount)} + ${num(e.potentialFutureExposure.amount)}`,
          e.funded.amount + e.unfunded.amount + e.potentialFutureExposure.amount)] },
    "Net exposure": { formula: "Net exposure = max(0, total exposure - collateral held)", rows: [...exposureRows, { label: "Net exposure", value: formatMoney(e.net) }],
      workout: [step("Net exposure", `max(0, ${num(e.total.amount)} − ${num(e.collateral.amount)})`, Math.max(0, e.total.amount - e.collateral.amount))] },
    "Collateral held": { formula: "Collateral held = collateral market value × (1 - haircut)", rows: [
      { label: "Collateral market value", value: formatMoney(record?.collateral_market_value ?? r.eligibleCollateral) },
      { label: "Haircut", value: `${(record?.collateral_haircut ?? r.blendedHaircutPct / 100) * 100}%` },
      { label: "Post-haircut value", value: formatMoney(e.collateral) },
    ], workout: collateralWorkout },
    "Estimated recovery": { formula: record?.recovery?.formula ?? "min(EAD, eligible collateral + max(0, EAD - eligible collateral) × (1 - LGD))", rows: [
      ...exposureRows,
      ...(record ? [{ label: "Loss given default (LGD)", value: `${record.exposure.lgd * 100}%` }] : []),
      { label: "Estimated recovery", value: formatMoney(r.estimatedRecovery) },
      { label: "Recovery percentage", value: `${r.recoveryPct}%` },
    ], workout: record?.collateral_market_value ? recoveryWorkout(record) : undefined },
    "Blended haircut": { formula: "Blended haircut (%) = (1 - post-haircut collateral value / collateral market value) × 100", rows: [
      { label: "Collateral market value", value: formatMoney(r.eligibleCollateral) },
      { label: "Post-haircut value", value: formatMoney(r.collateralValue) },
    ], workout: r.eligibleCollateral.amount > 0
      ? [step("Blended haircut (%)", `(1 − ${num(r.collateralValue.amount)} ÷ ${num(r.eligibleCollateral.amount)}) × 100`,
          (1 - r.collateralValue.amount / r.eligibleCollateral.amount) * 100)]
      : undefined },
    "Transmission paths": { formula: "Count of mapped contagion paths",
      workout: countWorkout("Transmission paths", dossier.contagionPaths.map((path) => path.hops.map((hop) => hop.entityName).join(" → "))) },
    "Sum of path exposures": { formula: "Sum of exposure amounts across all contagion paths (paths may overlap)", rows: dossier.contagionPaths.map((p) => ({ label: p.id, value: formatMoney(p.exposure) })),
      workout: pathExposures.length ? [step("Sum of path exposures", pathExposures.map((amount) => num(amount)).join(" + "), pathExposures.reduce((sum, amount) => sum + amount, 0))] : undefined },
    "Total actions": { formula: "Count of all risk actions", workout: countWorkout("Total actions", actionNames(() => true)) },
    "P1 priority": { formula: "Count of risk actions where priority = P1", workout: countWorkout("P1 priority", actionNames((priority) => priority === "P1")) },
    "Open": { formula: "Count of risk actions where status = Open", workout: countWorkout("Open", actionNames((_, status) => status === "Open")) },
    "Escalated": { formula: "Count of risk actions where status = Escalated", workout: countWorkout("Escalated", actionNames((_, status) => status === "Escalated")) },
    "Indicators tracked": { formula: "Count of all early warning indicators", workout: countWorkout("Indicators tracked", indicatorNames(() => true)) },
    "Threshold breached": { formula: "Count of indicators where status = Breached", workout: countWorkout("Threshold breached", indicatorNames((status) => status === "Breached")) },
    "On watch": { formula: "Count of indicators where status = Watch", workout: countWorkout("On watch", indicatorNames((status) => status === "Watch")) },
    "Adverse trend": { formula: "Count of indicators marked as adverse", workout: countWorkout("Adverse trend", indicatorNames((_, adverse) => adverse)) },
    "Overall risk": { formula: "Overall risk = 0.45 × standalone risk + 0.35 × network risk + 0.10 × concentration risk + 0.10 × event risk",
      workout: dossier.overallRisk.workout },
  };
  const aliases: Record<string, string> = { "Collateral": "Collateral held", "Post-haircut value": "Collateral held", "Direct bank exposure": "Total exposure" };
  if (label === "Assets and recovery") {
    return {
      kind: "RISK", title: label, subtitle: "Recovery calculation and available inputs",
      reasons: [
        "Post-haircut collateral = collateral market value × (1 - haircut)",
        "Unsecured exposure = max(0, EAD - post-haircut collateral)",
        "Estimated recovery = min(EAD, post-haircut collateral + unsecured exposure × (1 - LGD))",
        "Recovery percentage = estimated recovery / EAD × 100 (rounded; 0 when EAD is 0)",
      ],
      narrative: "EAD is total exposure. LGD is loss given default, expressed as a fraction. Total assets and collateral market value are source inputs to the recovery assessment.",
      rows: [
        { label: "Total assets", value: formatMoney(r.totalAssets) },
        { label: "Collateral market value", value: formatMoney(record?.collateral_market_value ?? r.eligibleCollateral) },
        { label: "Haircut", value: `${(record?.collateral_haircut ?? r.blendedHaircutPct / 100) * 100}%` },
        ...exposureRows,
        { label: "Unsecured exposure", value: formatMoney({ ...e.total, amount: Math.max(0, e.total.amount - e.collateral.amount) }) },
        { label: "LGD", value: record ? `${record.exposure.lgd * 100}%` : "Not available in the current data" },
        { label: "Estimated recovery", value: formatMoney(r.estimatedRecovery) },
        { label: "Recovery percentage", value: `${r.recoveryPct}%` },
      ],
      workout: record?.collateral_market_value ? recoveryWorkout(record) : undefined,
      provenance: r.provenance,
    };
  }
  const calculation = formulas[aliases[label] ?? label];
  if (!calculation) return undefined;
  return { kind: "RISK", title: label, subtitle: "Calculation and available inputs", reasons: [calculation.formula], rows: calculation.rows,
           workout: calculation.workout, provenance: dossier.exposure.provenance };
}
