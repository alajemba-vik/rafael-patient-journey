import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { useScenarios, useStartScenario, type ScenarioKey } from "../../../api/scenarios";
import { paths } from "../../../app/paths";
import { QueryState } from "../../../components/feedback/QueryState";
import { Button } from "../../../components/forms/Button";
import { PageHeader } from "../../../components/layout/PageHeader";

/** The screen each scenario starts on. */
const START_PAGE: Record<ScenarioKey, string> = {
  reception_day: paths.reception.board,
  booking: paths.reception.patients,
  care_pathway: paths.pro.patients,
  practitioner_day: paths.pro.schedule,
  patient_portal: paths.patient.home,
};

export function ScenariosPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const scenarios = useScenarios();
  const start = useStartScenario();

  return (
    <div style={{ maxWidth: "800px", margin: "0 auto" }}>
      <PageHeader title={t("scenarios.title")} />

      <p className="rf-lead" style={{ color: "var(--ink-muted)", marginBottom: "var(--space-6)" }}>
        {t("scenarios.intro")}
      </p>

      {start.isError && (
        <p className="rf-banner" role="alert">
          {t("scenarios.error")}
        </p>
      )}

      <QueryState query={scenarios} empty={{ isEmpty: (list) => list.length === 0, title: t("scenarios.empty") }}>
        {(list) =>
          list.map(({ key, role }) => (
            <section key={key} className="rf-panel" aria-labelledby={`scenario-${key}`}>
              <h2 id={`scenario-${key}`}>{t(`scenarios.items.${key}.title`)}</h2>
              <p>
                <span className="rf-tag">{t(`labels.role.${role}`)}</span>
              </p>
              <p>{t(`scenarios.items.${key}.intro`)}</p>
              <ol>
                {t(`scenarios.items.${key}.steps`, { returnObjects: true }).map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
              <Button
                pending={start.isPending && start.variables === key}
                disabled={start.isPending}
                onClick={() => start.mutate(key, { onSuccess: () => navigate(START_PAGE[key]) })}
              >
                {t("scenarios.start", { title: t(`scenarios.items.${key}.title`) })}
              </Button>
            </section>
          ))
        }
      </QueryState>
    </div>
  );
}
