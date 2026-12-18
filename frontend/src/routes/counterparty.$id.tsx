import { Link, useNavigate, useParams } from "react-router";
import { useEffect, useState } from "react";
import { Network, Trash2 } from "lucide-react";

import { formatMoney, formatNumber } from "@/lib/risk";
import { fetchCounterpartySenzing, type CounterpartySenzingDetails } from "@/lib/api";
import { previousQuarterLabel } from "@/lib/reporting-period";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DemoBadge,
  KeyValueList,
  MetricCard,
  PageHeader,
  ProvenanceTag,
  RiskBadge,
  Section,
} from "@/components/common/primitives";
import { RiskGauge } from "@/components/risk/RiskGauge";
import { useAppState } from "@/state/app-state";

const senzingLabels: Record<string, string> = {
  NAME_ORG: "Organization name", NAME_TYPE: "Name type", LEI_NUMBER: "LEI",
  NATIONAL_ID_NUMBER: "Registration number", NATIONAL_ID_TYPE: "Registration number type",
  NATIONAL_ID_COUNTRY: "Registration number country", DUNS_NUMBER: "DUNS number",
  ADDR_TYPE: "Address type", ADDR_LINE1: "Address line 1", ADDR_LINE2: "Address line 2",
  ADDR_CITY: "City", ADDR_STATE: "State or region", ADDR_POSTAL_CODE: "Postal code",
  ADDR_COUNTRY: "Address country", LINKEDIN: "LinkedIn",
};

const senzingLabel = (key: string) =>
  senzingLabels[key] ?? key.toLowerCase().replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());

type SenzingFeature = Record<string, string | number | boolean>;

const senzingGroups: { title: string; test: (key: string) => boolean }[] = [
  { title: "Identity", test: (k) => k.startsWith("NAME_") },
  { title: "Registration & identifiers", test: (k) => /^(LEI|DUNS|NATIONAL_ID|TAX_ID|REGISTRATION)/.test(k) },
  { title: "Address", test: (k) => k.startsWith("ADDR_") },
  { title: "Contact & web", test: (k) => /^(PHONE|WEBSITE|EMAIL|LINKEDIN|FAX)/.test(k) },
];

function Field({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="min-w-0 rounded-md border bg-muted/30 px-3 py-2">
      <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className={`mt-0.5 break-words text-sm ${mono ? "font-mono" : "font-medium"}`}>{value}</div>
    </div>
  );
}

function SenzingGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">{title}</h4>
      {children}
    </div>
  );
}

function SenzingBody({ details }: { details: CounterpartySenzingDetails }) {
  const features = details.record.FEATURES as SenzingFeature[];
  const grouped = senzingGroups.map((group) => ({
    title: group.title,
    fields: features.flatMap((f) => Object.entries(f).filter(([k]) => group.test(k))),
  }));
  const claimed = (key: string) => senzingGroups.some((g) => g.test(key));
  // Linking identifiers: an id number is paired with its type, e.g. "Facility ID · FAC-001".
  const linking = features.flatMap((f) => {
    const number = f["OTHER_ID_NUMBER"];
    if (number === undefined) return [];
    return [{ type: String(f["OTHER_ID_TYPE"] ?? "OTHER_ID"), number: String(number) }];
  });
  const linkingByType = new Map<string, string[]>();
  for (const { type, number } of linking) linkingByType.set(type, [...(linkingByType.get(type) ?? []), number]);
  const other = features.flatMap((f) => Object.entries(f).filter(([k]) => !claimed(k) && !k.startsWith("OTHER_ID")));

  return (
    <div className="space-y-5">
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Senzing entity ID" value={details.senzing_entity_id} mono />
        <Field label="Data source" value={details.record.DATA_SOURCE} />
        <Field label="Source record ID" value={details.record.RECORD_ID} mono />
        {details.record.SYNTHETIC_DATA && <Field label="Data type" value="Synthetic" />}
      </div>
      {grouped.filter((g) => g.fields.length > 0).map((g) => (
        <SenzingGroup key={g.title} title={g.title}>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {g.fields.map(([key, value], i) => <Field key={`${key}-${i}`} label={senzingLabel(key)} value={String(value)} />)}
          </div>
        </SenzingGroup>
      ))}
      {linkingByType.size > 0 && (
        <SenzingGroup title="Linking identifiers">
          <div className="space-y-2">
            {[...linkingByType.entries()].map(([type, numbers]) => (
              <div key={type} className="flex flex-wrap items-center gap-2">
                <span className="w-40 shrink-0 text-sm text-muted-foreground">{senzingLabel(type)}</span>
                {numbers.map((n) => (
                  <span key={n} className="break-all rounded-full border bg-muted/40 px-2.5 py-0.5 font-mono text-xs">{n}</span>
                ))}
              </div>
            ))}
          </div>
        </SenzingGroup>
      )}
      {other.length > 0 && (
        <SenzingGroup title="Other">
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {other.map(([key, value], i) => <Field key={`${key}-${i}`} label={senzingLabel(key)} value={String(value)} />)}
          </div>
        </SenzingGroup>
      )}
    </div>
  );
}

function SenzingDetails({ id }: { id: string }) {
  const [details, setDetails] = useState<CounterpartySenzingDetails | null | undefined>();
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    void fetchCounterpartySenzing(id, controller.signal).then((record) => {
      if (!controller.signal.aborted) setDetails(record);
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error ? cause.message : "Unable to load Senzing details.");
      }
    });
    return () => controller.abort();
  }, [id]);

  return (
    <Section title="Senzing Details" description="Organization identity and identifiers stored in Senzing.">
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p>
        : details === undefined ? <p role="status" className="text-sm text-muted-foreground">Loading Senzing details…</p>
        : details === null ? <p className="text-sm text-muted-foreground">No Senzing record is available for this counterparty.</p>
        : <SenzingBody details={details} />}
    </Section>
  );
}

export function CompanyOverviewPage() {
  const { id } = useParams();
  const { counterpartyId, setCounterpartyId, dossierFor, dossier: activeDossier, deleteCounterparty } = useAppState();
  const navigate = useNavigate();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  // Deep links set the working context so the rest of the workspace follows.
  useEffect(() => {
    if (id && id !== counterpartyId) setCounterpartyId(id);
  }, [id, counterpartyId, setCounterpartyId]);

  const dossier = id === counterpartyId ? activeDossier : dossierFor(id ?? "");
  const { company, overallRisk, exposure, recovery } = dossier;
  const p = company.businessProfile;
  const identity = company.identity;
  const financialPeriod = previousQuarterLabel();

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Company overview"
        title={company.name}
        description={`${identity.industry} · ${identity.sector} · ${identity.country}`}
        actions={
          <>
            <DemoBadge />
            <Button asChild variant="outline" size="sm" className="gap-1.5">
              <Link to="/relationships">
                <Network className="size-3.5" />
                Relationship graph
              </Link>
            </Button>
            <Button asChild size="sm">
              <Link to="/">Risk dashboard</Link>
            </Button>
            <Button variant="destructive" size="sm" className="gap-1.5" onClick={() => { setDeleteError(null); setConfirmDelete(true); }}>
              <Trash2 className="size-3.5" />
              Delete
            </Button>
          </>
        }
      />

      <Dialog open={confirmDelete} onOpenChange={(open) => { if (!deleting) setConfirmDelete(open); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete counterparty?</DialogTitle>
            <DialogDescription>Do you want to delete {company.name}?</DialogDescription>
          </DialogHeader>
          {deleteError && <p role="alert" className="text-sm text-destructive">{deleteError}</p>}
          <DialogFooter>
            <Button variant="outline" disabled={deleting} onClick={() => setConfirmDelete(false)}>No, cancel</Button>
            <Button variant="destructive" disabled={deleting} onClick={async () => {
              setDeleting(true);
              setDeleteError(null);
              try {
                await deleteCounterparty(company.id);
                void navigate("/counterparties", { replace: true });
              } catch (error) {
                setDeleteError(error instanceof Error ? error.message : "Unable to delete counterparty. Please try again.");
              } finally {
                setDeleting(false);
              }
            }}>{deleting ? "Deleting..." : "Yes, delete"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,300px)_minmax(0,1fr)]">
        <div className="panel flex flex-col items-center p-5">
          <div className="flex w-full items-center justify-between">
            <p className="label-caps">Overall risk</p>
            <RiskBadge level={overallRisk.level} />
          </div>
          <RiskGauge score={overallRisk.score} level={overallRisk.level} size={180} className="mt-3" />
          <ProvenanceTag provenance={overallRisk.provenance} className="mt-2" />
        </div>

        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          <MetricCard label="Total exposure" money={exposure.total} provenance={exposure.provenance} />
          <MetricCard label="Net exposure" money={exposure.net} level={dossier.risks.find((risk) => risk.id === "RSK-EXPOSURE")?.score.level ?? "UNKNOWN"} />
          <MetricCard
            label="Estimated recovery"
            money={recovery.estimatedRecovery}
            sublabel={`${recovery.recoveryPct}%`}
          />
          <MetricCard label="Revenue" money={p.revenue} sublabel={financialPeriod} provenance={company.provenance} />
          <MetricCard label="EBITDA" money={p.ebitda} sublabel={financialPeriod} provenance={company.provenance} />
          <MetricCard label="Employees" value={formatNumber(p.employees)} provenance={company.provenance} />
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Section
          title="Company Identity"
          description="Golden-source identity attributes."
          actions={<ProvenanceTag provenance={company.provenance} />}
        >
          <KeyValueList
            columns={1}
            items={[
              { label: "Legal name", value: identity.legalName },
              { label: "LEI", value: identity.lei ?? "—" },
              { label: "Registration number", value: identity.registrationNumber ?? "—" },
              { label: "Country of incorporation", value: identity.country },
              { label: "Incorporation date", value: identity.incorporationDate ?? "—" },
              { label: "Industry", value: identity.industry },
              { label: "Sector", value: identity.sector },
              { label: "Parent", value: identity.parentName ?? "—" },
              { label: "Ultimate beneficial owner", value: identity.uboName ?? "—" },
              { label: "Listing status", value: identity.listing.replace("_", " ") },
              { label: "Bank customer ID", value: company.customerId ?? "—" },
              { label: "Bank relationship", value: company.bankRelationship },
            ]}
          />
        </Section>

        <div className="space-y-4">
          <Section
            title="Business Profile"
            description={`Financials for ${p.fiscalYear}.`}
            actions={<ProvenanceTag provenance={company.provenance} />}
          >
            <KeyValueList
              columns={1}
              items={[
                { label: "Revenue", value: formatMoney(p.revenue) },
                { label: "EBITDA", value: formatMoney(p.ebitda) },
                { label: "Total assets", value: formatMoney(p.totalAssets) },
                { label: "Total liabilities", value: formatMoney(p.totalLiabilities) },
                { label: "Debt", value: formatMoney(p.debt) },
                { label: "Cash", value: formatMoney(p.cash) },
                { label: "Employees", value: formatNumber(p.employees) },
              ]}
            />
          </Section>

        </div>
      </div>
      {id && <SenzingDetails key={id} id={id} />}
    </div>
  );
}
