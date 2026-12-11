export interface BackendRiskSummary {
  counterparty_id: string;
  network_risk_score: number;
  final_risk: {
    score: number;
    band: "Low" | "Moderate" | "Elevated" | "High" | "Critical";
    calculated_at: string;
    methodology_version: string;
  };
  provenance: "DEMO" | "OBSERVED" | "CALCULATED" | "MODEL_OUTPUT" | "ANALYST_JUDGMENT";
  synthetic_data: boolean;
  workout?: WorkoutStep[];
}

const apiBase = import.meta.env["VITE_API_BASE_URL"] ?? "http://127.0.0.1:8000";

export interface RiskCopilotReply {
  answer: string;
  sources: { store: string; label: string; id: string }[];
  limitations: string[];
}

export async function askRiskCopilot(question: string, entityId: string): Promise<RiskCopilotReply> {
  const response = await fetch(`${apiBase}/api/risk-copilot/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, entity_id: entityId }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? `Risk Copilot returned ${response.status}`);
  }
  return response.json() as Promise<RiskCopilotReply>;
}

import type { Asset, Company, ContagionPath, EarlyWarningIndicator, ExposureBreakdownItem, Guarantee, Money, Relationship, RelationshipGraphData, Risk, RiskDriver, WorkoutStep } from "@/types/risk";
import type { CounterpartyDossier } from "@/types/risk";

export type ReportSection = "exposure" | "contagion" | "risk-overview" | "evidence-sources";

export async function generateReportPdf(section: ReportSection, dossier: CounterpartyDossier): Promise<Blob> {
  const response = await fetch(`${apiBase}/api/reports/${section}/pdf`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dossier }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? `Report API returned ${response.status}`);
  }
  return response.blob();
}

export interface ManufacturedCounterparty {
  batch_id: string;
  entity: { canonical_entity_id: string };
  company: Company;
  exposure: { ead: number; pd: number; lgd: number };
  funded_exposure?: Money;
  unfunded_exposure?: Money;
  potential_future_exposure?: Money;
  exposure_breakdown?: ExposureBreakdownItem[];
  assets?: Asset[];
  guarantees?: Guarantee[];
  contagion_paths?: ContagionPath[];
  early_warning_indicators?: EarlyWarningIndicator[];
  collateral: Money;
  net_exposure: Money;
  expected_credit_loss: number;
  risk: { score: number; band: string; calculated_at: string };
  risks?: Risk[];
  risk_drivers?: RiskDriver[];
  relationships?: Relationship[];
  graph_data?: RelationshipGraphData;
  category_model_version?: string;
  recovery?: { eligible_collateral: number; estimated_recovery: number; formula: string };
  estimated_recovery?: Money;
  collateral_market_value?: Money;
  collateral_haircut?: number;
  methodology_version: string;
  generated_at: string;
  synthetic_data: true;
}

export async function fetchManufacturedCounterparties(): Promise<ManufacturedCounterparty[]> {
  const response = await fetch(`${apiBase}/api/manufactured-counterparties`);
  if (!response.ok) throw new Error(`Counterparty API returned ${response.status}`);
  return response.json() as Promise<ManufacturedCounterparty[]>;
}

export interface CounterpartySenzingDetails {
  senzing_entity_id: string;
  record: {
    DATA_SOURCE: string;
    RECORD_ID: string;
    SYNTHETIC_DATA?: boolean;
    FEATURES: Record<string, string | number | boolean>[];
  };
}

export async function fetchCounterpartySenzing(id: string, signal: AbortSignal): Promise<CounterpartySenzingDetails | null> {
  const response = await fetch(`${apiBase}/api/counterparties/${encodeURIComponent(id)}/senzing`, { signal });
  if (response.status === 404) return null;
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? "Unable to load Senzing details.");
  }
  return response.json() as Promise<CounterpartySenzingDetails>;
}

export interface SenzingFeatureScore {
  feature: string;
  score: number | null;
  inbound: string | null;
  candidate: string | null;
  behavior: string | null;
}
export interface SenzingWhy { why_key: string | null; rule_code: string | null; match_level: string | null; feature_scores: SenzingFeatureScore[] }

async function fetchSenzing<T>(path: string, signal: AbortSignal): Promise<T | null> {
  const response = await fetch(`${apiBase}/api/senzing/${path}`, { signal });
  if (response.status === 404) return null;
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? "Unable to load the Senzing explanation.");
  }
  return response.json() as Promise<T>;
}

export const fetchSenzingWhy = (a: string, b: string, signal: AbortSignal) =>
  fetchSenzing<SenzingWhy>(`why?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`, signal);
export async function deleteCounterparty(counterpartyId: string): Promise<void> {
  const response = await fetch(`${apiBase}/api/counterparties/${encodeURIComponent(counterpartyId)}`, { method: "DELETE" });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? `Delete API returned ${response.status}`);
  }
}

export async function generateManufacturedCounterparties(count: number): Promise<{ batch_id: string; created_count: number }> {
  const response = await fetch(`${apiBase}/api/manufactured-counterparties/generate`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ count }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? `Generate API returned ${response.status}`);
  }
  return response.json() as Promise<{ batch_id: string; created_count: number }>;
}

export interface DemoCategoryAssessment {
  risks: Risk[];
  risk_drivers: RiskDriver[];
  estimated_recovery: number;
  net_exposure: number;
  recovery_pct: number;
  model_version: string;
  provenance: "DEMO";
}

export async function assessDemoCategories(profile: Record<string, string | number>, signal?: AbortSignal): Promise<DemoCategoryAssessment> {
  const response = await fetch(`${apiBase}/api/demo/category-assessment`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(profile), ...(signal ? { signal } : {}),
  });
  if (!response.ok) throw new Error(`Category assessment API returned ${response.status}`);
  return response.json() as Promise<DemoCategoryAssessment>;
}

export async function fetchRiskSummary(counterpartyId: string, signal?: AbortSignal): Promise<BackendRiskSummary> {
  const response = await fetch(`${apiBase}/api/counterparties/${encodeURIComponent(counterpartyId)}/risk`, signal ? { signal } : {});
  if (!response.ok) throw new Error(`Risk API returned ${response.status}`);
  return response.json() as Promise<BackendRiskSummary>;
}

export interface FormulaParameter {
  key: string;
  label: string;
  value: number;
  default: number;
  min: number;
  max: number;
  group: string | null;
  groupTitle: string | null;
  edited: boolean;
  slot?: boolean;
  source?: string;
  category?: string;
  readOnly?: boolean;
  usedIn?: string[];
  /** Added by a user rather than defined in the backend; such a variable has a name usable inside formula expressions. */
  custom?: boolean;
  name?: string;
}

export interface FormulaText {
  key: string;
  label: string;
  value: string;
  default: string;
  edited: boolean;
}

export interface FormulaSource {
  id: string;
  label: string;
  group: string;
  scale: string;
}

export interface FormulaEntry {
  id: string;
  name: string;
  expression: string;
  model?: string;
  details: string | null;
  texts: FormulaText[];
  parameters: FormulaParameter[];
}

export interface FormulaName {
  name: string;
  id: string;
  label: string;
  group: string;
}

export interface CustomFormula {
  id: string;
  key: string;
  name: string;
  /** The custom expression in use; empty when the default expression is in use. */
  value: string;
  /** The custom expression the user saved, whether or not it is in use. */
  saved: string;
  active: boolean;
  default: string;
  description: string;
  /** Inputs of this formula, usable by name in its expression. */
  names: FormulaName[];
}

export interface FormulaNode {
  name: string;
  expression: string | null;
  /** Id of this node's value in a counterparty's variables, when it has one. */
  source: string | null;
  /** Term as written in the expression → key of the node behind it. */
  links: Record<string, string>;
}

export interface FormulaCatalog {
  version: string;
  names: FormulaName[];
  custom: CustomFormula[];
  edited: boolean;
  sources: FormulaSource[];
  total: number;
  sections: { title: string; formulas: FormulaEntry[] }[];
  variables: { static: FormulaParameter[]; inputs: { id: string; label: string; usedIn: string[] }[] };
  /** Formulas and variables a formula term opens into, keyed by formula name or `var:<variable>`. */
  hierarchy: Record<string, FormulaNode>;
  recalculated?: number;
}

/** Values of one counterparty's variables and formula results, keyed by formula source id. */
export async function fetchCounterpartyVariables(counterpartyId: string, signal?: AbortSignal): Promise<Record<string, number>> {
  const response = await fetch(`${apiBase}/api/counterparties/${encodeURIComponent(counterpartyId)}/variables`, signal ? { signal } : {});
  if (!response.ok) throw new Error(`Variables API returned ${response.status}`);
  return response.json() as Promise<Record<string, number>>;
}

async function formulaRequest(path: string, init?: RequestInit): Promise<FormulaCatalog> {
  const response = await fetch(`${apiBase}/api/formulas${path}`, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? `Formula API returned ${response.status}`);
  }
  return response.json() as Promise<FormulaCatalog>;
}

export const fetchFormulas = () => formulaRequest("");
export const formulaModelUrl = (model: string) => `${apiBase}/api/formulas/models/${encodeURIComponent(model)}.json`;
export interface FormulaVersion {
  id: number;
  name: string;
  saved_at: string;
  values: Record<string, number | string>;
  labels: Record<string, string>;
}

export const saveFormulas = (values: Record<string, number | string>, formula?: { id: string; name: string }) => formulaRequest("", {
  method: "PUT", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ values, formula_id: formula?.id, formula_name: formula?.name }),
});
const variableRequest = (path: string, method: string, body?: object) => formulaRequest(`/variables${path}`, {
  method, ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
});
export const addStaticVariable = (variable: { name: string; label: string; value: number }) => variableRequest("", "POST", variable);
export const updateStaticVariable = (name: string, change: { label?: string; value?: number }) => variableRequest(`/${encodeURIComponent(name)}`, "PUT", change);
export const deleteStaticVariable = (name: string) => variableRequest(`/${encodeURIComponent(name)}`, "DELETE");
export async function fetchFormulaHistory(formulaId: string): Promise<FormulaVersion[]> {
  const response = await fetch(`${apiBase}/api/formulas/history?formula_id=${encodeURIComponent(formulaId)}`);
  if (!response.ok) throw new Error(`Formula history returned ${response.status}`);
  return ((await response.json()) as { entries: FormulaVersion[] }).entries;
}
export const resetFormulas = () => formulaRequest("/reset", { method: "POST" });
