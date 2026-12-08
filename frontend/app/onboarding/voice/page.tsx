"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  getMe,
  getProfile,
  saveStep2,
  completeOnboarding,
  ApiClientError,
} from "@/lib/api";
import { getPostAuthRoute, type MeResponse } from "@/lib/auth/post-auth";
import { queryClient } from "@/lib/queries";
import { setOnboardingCompletedCookieAction } from "../actions";
import { OnboardingShell, OnboardingSkeleton } from "../components/OnboardingShell";
import { Badge } from "@/components/ui/badge";
import type { ToneChoice } from "@/types/profile";

interface ToneOption {
  value: ToneChoice;
  label: string;
  example: string;
}

const TONE_OPTIONS: ToneOption[] = [
  {
    value: "professional",
    label: "Professional",
    example:
      '"We evaluated 100 enterprise migrations to identify the leading causes of production downtime."',
  },
  {
    value: "friendly",
    label: "Friendly",
    example:
      '"Here is what I learned this week while refactoring our core deployment workflow over coffee."',
  },
  {
    value: "direct",
    label: "Direct",
    example:
      '"Most software systems fail for one straightforward reason: unmanaged state complexity."',
  },
  {
    value: "educational",
    label: "Educational",
    example:
      '"Let us break down how distributed consensus protocols handle network partitions step by step."',
  },
  {
    value: "inspiring",
    label: "Inspiring",
    example:
      '"Every breakthrough architecture began as an unpolished prototype someone refused to abandon."',
  },
];

// Step 2 of 2: Writing tone selection and final onboarding completion
export default function OnboardingVoicePage() {
  const router = useRouter();

  const [loading, setLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [generalError, setGeneralError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const [tone, setTone] = useState<ToneChoice>("professional");

  // Guard: prevents jumping ahead if Step 1 was skipped
  useEffect(() => {
    let isMounted = true;

    async function loadData() {
      try {
        const profile = await getProfile();
        if (!isMounted) return;

        if (!profile.niche_description || (profile.onboarding_step ?? 0) < 1) {
          router.replace("/onboarding/topics");
          return;
        }

        if (profile.tone) setTone(profile.tone);
      } catch (err: unknown) {
        if (!isMounted) return;
        const msg = err instanceof Error ? err.message : "Failed to load profile";
        setGeneralError(msg);
      } finally {
        if (isMounted) setLoading(false);
      }
    }

    loadData();

    return () => {
      isMounted = false;
    };
  }, [router]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSaving) return;

    setGeneralError(null);
    setFieldErrors({});

    if (!tone) {
      setFieldErrors({ tone: "Please select a tone for your posts." });
      return;
    }

    setIsSaving(true);
    try {
      // 1. Save writing tone
      await saveStep2({ tone });

      // 2. Mark onboarding as finalized in backend database
      await completeOnboarding();

      // 3. Update /me cache immediately so AppGate does not redirect back
      const isMeQuery = (q: { queryKey: readonly unknown[] }) =>
        Array.isArray(q.queryKey) && q.queryKey[0] === "autopulse" && q.queryKey[2] === "me";
      queryClient.setQueriesData<MeResponse>({ predicate: isMeQuery }, (old) =>
        old ? { ...old, onboarding_completed: true } : old
      );
      await queryClient.invalidateQueries({ predicate: isMeQuery });

      // 4. Set signed httpOnly cookie (non-blocking best-effort)
      try {
        await setOnboardingCompletedCookieAction();
      } catch (cookieErr) {
        console.warn("Failed to set onboarding completion cookie:", cookieErr);
      }

      // 5. Route via shared getPostAuthRoute helper (dashboard Overview)
      const freshMe = await getMe().catch(() => null);
      if (freshMe) {
        router.replace(getPostAuthRoute({ ...freshMe, onboarding_completed: true }));
      } else {
        router.replace("/app");
      }
    } catch (err: unknown) {
      if (err instanceof ApiClientError) {
        if (err.status === 422 && err.fields) {
          if (err.fields.niche_description || err.fields.role_title) {
            router.push("/onboarding/topics");
            return;
          }
          setFieldErrors(err.fields);
          setGeneralError(err.message);
        } else {
          setGeneralError(err.message);
        }
      } else {
        setGeneralError(
          err instanceof Error
            ? err.message
            : "An unexpected error occurred while saving. Please try again."
        );
      }
    } finally {
      setIsSaving(false);
    }
  };

  if (loading) {
    return <OnboardingSkeleton />;
  }

  return (
    <OnboardingShell
      step={2}
      title="How should your posts sound?"
      subtitle="Select your preferred tone to match your authentic writing style."
      backHref="/onboarding/topics"
      onSubmit={handleSubmit}
      isSaving={isSaving}
      saveButtonText="Finish setup"
      errorMessage={generalError}
    >
      {/* Radio options for writing tone */}
      <fieldset className="space-y-3 text-left">
        <legend className="text-body font-medium text-foreground mb-1">
          Writing tone <span className="text-primary">*</span>
        </legend>
        <p id="tone-hint" className="text-caption text-muted-foreground mb-3">
          Choose the default voice that best matches your target audience.
        </p>

        <div
          role="radiogroup"
          aria-describedby="tone-hint"
          className="space-y-2.5"
        >
          {TONE_OPTIONS.map((opt) => {
            const isSelected = tone === opt.value;
            return (
              <label
                key={opt.value}
                htmlFor={`tone-${opt.value}`}
                className={`flex items-start gap-3 p-3.5 rounded-md border cursor-pointer transition-colors ${
                  isSelected
                    ? "border-primary bg-signal-soft/40"
                    : "border-border bg-card hover:bg-secondary/40"
                }`}
              >
                <input
                  type="radio"
                  id={`tone-${opt.value}`}
                  name="tone"
                  value={opt.value}
                  checked={isSelected}
                  onChange={() => setTone(opt.value)}
                  className="mt-1 size-4 text-primary border-border focus:ring-ring"
                />
                <div className="space-y-1 text-left flex-1">
                  <div className="text-body font-medium text-foreground flex items-center justify-between">
                    <span>{opt.label}</span>
                    {isSelected && <Badge variant="approved">Selected</Badge>}
                  </div>
                  <p className="text-caption text-muted-foreground leading-relaxed italic">
                    {opt.example}
                  </p>
                </div>
              </label>
            );
          })}
        </div>

        {fieldErrors.tone && (
          <p role="alert" className="text-caption text-destructive pt-1">
            {fieldErrors.tone}
          </p>
        )}
      </fieldset>
    </OnboardingShell>
  );
}
