import type { DashboardProfile } from "@/types/dashboard";
import type { Profile } from "@/types/profile";

export interface BusinessCompletenessResult {
  score: number;
  filled: number;
  total: number;
  missingFields: string[];
  isComplete: boolean;
}

interface FieldCheck {
  label: string;
  isFilled: (profile?: Profile | null, dashProfile?: DashboardProfile | null) => boolean;
}

const BUSINESS_FIELDS: FieldCheck[] = [
  {
    label: "Display name",
    isFilled: (p, d) => Boolean((p?.display_name ?? d?.display_name)?.trim()),
  },
  {
    label: "Role / Title",
    isFilled: (p) => Boolean(p?.role_title?.trim()),
  },
  {
    label: "Industry",
    isFilled: (p) => Boolean(p?.industry?.trim()),
  },
  {
    label: "Niche description",
    isFilled: (p, d) => Boolean((p?.niche_description ?? d?.niche_description)?.trim()),
  },
  {
    label: "Target audience",
    isFilled: (p) => Boolean(p?.audience?.trim()),
  },
  {
    label: "Topics to include",
    isFilled: (p) => Boolean(p?.topics_include && p.topics_include.length > 0),
  },
  {
    label: "Writing tone",
    isFilled: (p, d) => Boolean(p?.tone ?? d?.tone),
  },
  {
    label: "Brand name",
    isFilled: (p, d) => Boolean((p?.brand_name ?? d?.brand_name)?.trim()),
  },
  {
    label: "Posting days",
    isFilled: (p, d) => Boolean(((p?.post_days ?? d?.post_days) ?? []).length > 0),
  },
];

export function computeBusinessCompleteness(
  profile?: Profile | null,
  dashProfile?: DashboardProfile | null
): BusinessCompletenessResult {
  const missingFields: string[] = [];
  let filled = 0;

  for (const field of BUSINESS_FIELDS) {
    if (field.isFilled(profile, dashProfile)) {
      filled += 1;
    } else {
      missingFields.push(field.label);
    }
  }

  const total = BUSINESS_FIELDS.length;
  const score = Math.round((filled / total) * 100);

  return {
    score,
    filled,
    total,
    missingFields,
    isComplete: missingFields.length === 0,
  };
}
