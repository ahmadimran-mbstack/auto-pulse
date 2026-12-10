import type { PublicPlan } from "@/types/plans";

export interface PlanFeatureRow {
  key: string;
  label: string;
  value: string;
  included: boolean;
}

export function formatPlanFeatureRowText(row: PlanFeatureRow): string {
  return row.value ? `${row.label}: ${row.value}` : row.label;
}

export function buildPlanFeatureRows(plan: PublicPlan): PlanFeatureRow[] {
  const isFree = Boolean(plan.is_system || plan.monthly_price_usd === 0);
  const docsLimit = plan.features.docs_token_limit ?? 0;

  const scheduledValue =
    plan.limits.scheduled_posts === null
      ? "Unlimited"
      : `${plan.limits.scheduled_posts}${isFree ? " total" : "/month"}`;

  const playgroundValue =
    plan.limits.playground_runs === null
      ? "Unlimited"
      : `${plan.limits.playground_runs}${isFree ? " total" : "/month"}${
          plan.limits.playground_runs_per_day !== null
            ? ` (${plan.limits.playground_runs_per_day}/day)`
            : ""
        }`;

  const docsValue =
    plan.features.docs_token_limit === null
      ? "unlimited tokens"
      : docsLimit > 0
        ? `${docsLimit.toLocaleString()} tokens`
        : "no";

  const rows: PlanFeatureRow[] = [
    {
      key: "scheduled_posts",
      label: "Scheduled posts",
      value: scheduledValue,
      included: true,
    },
    {
      key: "playground_runs",
      label: "Playground runs",
      value: playgroundValue,
      included: true,
    },
    {
      key: "approval_email",
      label: "Email approval",
      value: plan.features.approval_email ? "included" : "no",
      included: Boolean(plan.features.approval_email),
    },
    {
      key: "approval_slack",
      label: "Slack approval",
      value: plan.features.approval_slack ? "included" : "no",
      included: Boolean(plan.features.approval_slack),
    },
    {
      key: "business_documents",
      label: "Business documents",
      value: docsValue,
      included: plan.features.docs_token_limit === null || docsLimit > 0,
    },
    {
      key: "analytics",
      label: "Analytics",
      value: plan.features.analytics_level,
      included: plan.features.analytics_level !== "none",
    },
    {
      key: "support",
      label: "Support",
      value: plan.features.support,
      included: true,
    },
  ];

  if (plan.limits.max_post_days_per_week !== undefined) {
    rows.push({
      key: "posting_days",
      label: "Posting days per week",
      value:
        plan.limits.max_post_days_per_week === null
          ? "unlimited"
          : `up to ${plan.limits.max_post_days_per_week}`,
      included: true,
    });
  }

  if (plan.limits.linkedin_profiles !== undefined) {
    rows.push({
      key: "linkedin_profiles",
      label: "LinkedIn profiles",
      value:
        plan.limits.linkedin_profiles === null
          ? "unlimited"
          : `${plan.limits.linkedin_profiles}`,
      included: true,
    });
  }

  (plan.extra_features ?? []).forEach((feat, idx) => {
    rows.push({
      key: `extra_${idx}`,
      label: feat,
      value: "",
      included: true,
    });
  });

  rows.push({
    key: "coming_soon",
    label: "Facebook and Instagram",
    value: "coming soon",
    included: false,
  });

  return rows;
}
