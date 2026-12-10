import React from "react";
import { Check, Minus } from "lucide-react";

import {
  formatPlanFeatureRowText,
  type PlanFeatureRow,
} from "@/lib/plan-features";

interface PlanFeatureListProps {
  rows: PlanFeatureRow[];
  tone?: "marketing" | "app";
}

export function PlanFeatureList({
  rows,
  tone = "marketing",
}: PlanFeatureListProps) {
  const checkClass =
    tone === "app"
      ? "w-3.5 h-3.5 mt-0.5 text-emerald-600 dark:text-emerald-400 shrink-0"
      : "w-3.5 h-3.5 mt-0.5 text-[var(--lp-ice)] shrink-0";
  const minusClass =
    tone === "app"
      ? "w-3.5 h-3.5 mt-0.5 text-muted-foreground shrink-0"
      : "w-3.5 h-3.5 mt-0.5 text-[var(--lp-text-muted)] shrink-0";
  const includedTextClass =
    tone === "app" ? "" : "text-[var(--lp-text-heading)]";
  const mutedTextClass =
    tone === "app" ? "text-muted-foreground" : "text-[var(--lp-text-muted)]";

  return (
    <ul className="space-y-2.5 text-xs">
      {rows.map((row) => (
        <li key={row.key} className="flex items-start gap-2">
          {row.included ? (
            <Check className={checkClass} aria-hidden="true" />
          ) : (
            <Minus className={minusClass} aria-hidden="true" />
          )}
          <span className={row.included ? includedTextClass : mutedTextClass}>
            {formatPlanFeatureRowText(row)}
          </span>
        </li>
      ))}
    </ul>
  );
}
