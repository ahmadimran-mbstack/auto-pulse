import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { buildPlanFeatureRows, formatPlanFeatureRowText } from "./plan-features";
import type { PublicPlan, PublicPlansResponse } from "@/types/plans";

let mockedPlansResponse: PublicPlansResponse;

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    [key: string]: unknown;
  }) => React.createElement("a", { href, ...rest }, children),
}));

vi.mock("@/app/(marketing)/components/use-session-status", () => ({
  useSessionStatus: () => ({
    isLoaded: true,
    isSignedIn: false,
    currentPlanId: undefined,
    currentStatus: undefined,
  }),
}));

vi.mock("@/app/(marketing)/components/scroll-reveal", () => ({
  ScrollReveal: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
}));

vi.mock("@/lib/queries", () => ({
  usePublicPlans: () => ({
    data: mockedPlansResponse,
    isLoading: false,
  }),
}));

import { LandingPricingCards } from "@/app/(marketing)/components/pricing-cards";
import { PricingPageClient } from "@/app/(marketing)/components/pricing-page-client";
import { PlanCards } from "@/components/app/PlanCards";

function makePlan(overrides: Partial<PublicPlan> = {}): PublicPlan {
  return {
    id: "lite",
    name: "Lite",
    monthly_price_usd: 4.99,
    monthly_price_pkr_approx: 1397,
    annual_price_usd: 56.88,
    annual_price_pkr_approx: 15926,
    annual_monthly_equivalent_usd: 4.74,
    annual_monthly_equivalent_pkr_approx: 1327,
    plan_length_days: 30,
    sort_order: 2,
    is_popular: false,
    is_system: false,
    is_purchasable: true,
    extra_features: [],
    limits: {
      linkedin_profiles: 1,
      scheduled_posts: 7,
      playground_runs: 10,
      playground_runs_per_day: 4,
      max_post_days_per_week: 3,
    },
    features: {
      approval_email: true,
      approval_slack: false,
      docs_token_limit: 1000,
      analytics_level: "basic",
      support: "Ticket support + email",
    },
    ...overrides,
  };
}

function makeFreeTrialPlan(): PublicPlan {
  return makePlan({
    id: "trial",
    name: "Free trial",
    monthly_price_usd: 0,
    monthly_price_pkr_approx: 0,
    annual_price_usd: null,
    annual_price_pkr_approx: null,
    annual_monthly_equivalent_usd: null,
    annual_monthly_equivalent_pkr_approx: null,
    plan_length_days: 3,
    sort_order: 1,
    is_system: true,
    is_purchasable: false,
    limits: {
      linkedin_profiles: 1,
      scheduled_posts: 3,
      playground_runs: 2,
      playground_runs_per_day: 2,
      max_post_days_per_week: 3,
    },
    features: {
      approval_email: true,
      approval_slack: false,
      docs_token_limit: 0,
      analytics_level: "none",
      support: "help docs",
    },
  });
}

function extractListItems(html: string): { text: string; included: boolean }[] {
  const ulMatches = [...html.matchAll(/<ul class="space-y-2\.5 text-xs">([\s\S]*?)<\/ul>/g)];
  expect(ulMatches.length).toBeGreaterThan(0);
  const items: { text: string; included: boolean }[] = [];
  for (const ulMatch of ulMatches) {
    const liMatches = [...ulMatch[1].matchAll(/<li class="flex items-start gap-2">([\s\S]*?)<\/li>/g)];
    for (const liMatch of liMatches) {
      const liHtml = liMatch[1];
      const included = liHtml.includes("lucide-check");
      const spanMatch = liHtml.match(/<span[^>]*>([\s\S]*?)<\/span>/);
      const text = spanMatch ? spanMatch[1].replace(/<[^>]+>/g, "").trim() : "";
      items.push({ text, included });
    }
  }
  return items;
}

describe("plan-features parity across landing, /pricing, and /app/billing", () => {
  it("renders identical row labels, values, and order across all three components", () => {
    const litePlan = makePlan({
      extra_features: ["Priority onboarding"],
    });
    mockedPlansResponse = {
      currency: "USD",
      pkr_per_usd: 280,
      annual_discount: 0.05,
      trial_days: 3,
      plans: [litePlan],
    };

    const expectedRows = buildPlanFeatureRows(litePlan).map((r) => ({
      text: formatPlanFeatureRowText(r),
      included: r.included,
    }));

    const landingHtml = renderToStaticMarkup(
      React.createElement(LandingPricingCards, { data: mockedPlansResponse })
    );
    const pricingHtml = renderToStaticMarkup(
      React.createElement(PricingPageClient, { data: mockedPlansResponse })
    );
    const billingHtml = renderToStaticMarkup(React.createElement(PlanCards));

    const landingItems = extractListItems(landingHtml);
    const pricingItems = extractListItems(pricingHtml);
    const billingItems = extractListItems(billingHtml);

    expect(landingItems).toEqual(expectedRows);
    expect(pricingItems).toEqual(expectedRows);
    expect(billingItems).toEqual(expectedRows);

    // Check price and toggle wording consistency
    expect(landingHtml).toContain("about Rs 1,397");
    expect(pricingHtml).toContain("about Rs 1,397");
    expect(billingHtml).toContain("about Rs 1,397");

    expect(landingHtml).toContain("Annual (5% off)");
    expect(pricingHtml).toContain("Annual (5% off)");
    expect(billingHtml).toContain("Annual (5% off)");

    // Ensure no lock icon or combined approval row or "Everything in" remains on billing/pricing
    expect(billingHtml).not.toContain("lucide-lock");
    expect(billingHtml).not.toContain("Slack + email approval");
    expect(pricingHtml).not.toContain("Everything in");
  });

  it.each([
    {
      name: "email only",
      approval_email: true,
      approval_slack: false,
      expectedEmail: { text: "Email approval: included", included: true },
      expectedSlack: { text: "Slack approval: no", included: false },
    },
    {
      name: "Slack only",
      approval_email: false,
      approval_slack: true,
      expectedEmail: { text: "Email approval: no", included: false },
      expectedSlack: { text: "Slack approval: included", included: true },
    },
    {
      name: "both",
      approval_email: true,
      approval_slack: true,
      expectedEmail: { text: "Email approval: included", included: true },
      expectedSlack: { text: "Slack approval: included", included: true },
    },
    {
      name: "neither",
      approval_email: false,
      approval_slack: false,
      expectedEmail: { text: "Email approval: no", included: false },
      expectedSlack: { text: "Slack approval: no", included: false },
    },
  ])(
    "handles approval case ($name) identically on landing, pricing, and billing",
    ({ approval_email, approval_slack, expectedEmail, expectedSlack }) => {
      const plan = makePlan({
        features: {
          approval_email,
          approval_slack,
          docs_token_limit: 1000,
          analytics_level: "basic",
          support: "Ticket support + email",
        },
      });
      mockedPlansResponse = {
        currency: "USD",
        pkr_per_usd: 280,
        annual_discount: 0.05,
        trial_days: 3,
        plans: [plan],
      };

      const landingItems = extractListItems(
        renderToStaticMarkup(
          React.createElement(LandingPricingCards, { data: mockedPlansResponse })
        )
      );
      const pricingItems = extractListItems(
        renderToStaticMarkup(
          React.createElement(PricingPageClient, { data: mockedPlansResponse })
        )
      );
      const billingItems = extractListItems(
        renderToStaticMarkup(React.createElement(PlanCards))
      );

      for (const items of [landingItems, pricingItems, billingItems]) {
        expect(items[2]).toEqual(expectedEmail);
        expect(items[3]).toEqual(expectedSlack);
      }
    }
  );

  it("shows both approval rows on Free trial across all pages", () => {
    const trialPlan = makeFreeTrialPlan();
    mockedPlansResponse = {
      currency: "USD",
      pkr_per_usd: 280,
      annual_discount: 0.05,
      trial_days: 3,
      plans: [trialPlan],
    };

    const landingItems = extractListItems(
      renderToStaticMarkup(
        React.createElement(LandingPricingCards, { data: mockedPlansResponse })
      )
    );
    const pricingItems = extractListItems(
      renderToStaticMarkup(
        React.createElement(PricingPageClient, { data: mockedPlansResponse })
      )
    );
    const billingItems = extractListItems(
      renderToStaticMarkup(React.createElement(PlanCards))
    );

    for (const items of [landingItems, pricingItems, billingItems]) {
      expect(items[0]).toEqual({ text: "Scheduled posts: 3 total", included: true });
      expect(items[1]).toEqual({ text: "Playground runs: 2 total (2/day)", included: true });
      expect(items[2]).toEqual({ text: "Email approval: included", included: true });
      expect(items[3]).toEqual({ text: "Slack approval: no", included: false });
    }
  });
});
