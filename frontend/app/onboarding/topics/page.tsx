"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { getProfile, saveStep1, ApiClientError } from "@/lib/api";
import { nicheDescriptionField, ROLE_MAX_LENGTH } from "@/app/app/settings/settings-schemas";
import { OnboardingShell, OnboardingSkeleton } from "../components/OnboardingShell";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { z } from "zod";

const step1Schema = z.object({
  role_title: z.string().trim().max(ROLE_MAX_LENGTH, `Use at most ${ROLE_MAX_LENGTH} characters.`).optional(),
  niche_description: nicheDescriptionField,
});

// Step 1 of 2: Role and niche description for the user's LinkedIn profile
export default function OnboardingTopicsPage() {
  const router = useRouter();

  const [loading, setLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [generalError, setGeneralError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const [roleTitle, setRoleTitle] = useState("");
  const [nicheDescription, setNicheDescription] = useState("");

  const nicheRef = useRef<HTMLTextAreaElement>(null);
  const roleTitleRef = useRef<HTMLInputElement>(null);

  // Loads previously saved profile data so refresh/Back keeps entered values
  useEffect(() => {
    let isMounted = true;

    async function loadData() {
      try {
        const profile = await getProfile();
        if (!isMounted) return;

        if (profile.role_title) setRoleTitle(profile.role_title);
        if (profile.niche_description) setNicheDescription(profile.niche_description);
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
  }, []);

  const validateForm = (): Record<string, string> => {
    const parsed = step1Schema.safeParse({
      role_title: roleTitle,
      niche_description: nicheDescription,
    });
    if (parsed.success) return {};
    const errors: Record<string, string> = {};
    for (const issue of parsed.error.issues) {
      const key = String(issue.path[0] || "");
      if (key && !errors[key]) {
        errors[key] = issue.message;
      }
    }
    return errors;
  };

  const focusFirstError = (errors: Record<string, string>) => {
    if (errors.role_title) {
      roleTitleRef.current?.focus();
    } else if (errors.niche_description) {
      nicheRef.current?.focus();
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSaving) return;

    setGeneralError(null);
    setFieldErrors({});

    const localErrors = validateForm();
    if (Object.keys(localErrors).length > 0) {
      setFieldErrors(localErrors);
      focusFirstError(localErrors);
      return;
    }

    setIsSaving(true);
    try {
      await saveStep1({
        role_title: roleTitle.trim() || null,
        niche_description: nicheDescription.trim() || null,
      });

      router.push("/onboarding/voice");
    } catch (err: unknown) {
      if (err instanceof ApiClientError) {
        if (err.status === 422 && err.fields) {
          setFieldErrors(err.fields);
          focusFirstError(err.fields);
        } else {
          setGeneralError(err.message);
        }
      } else {
        setGeneralError("An unexpected error occurred while saving. Please try again.");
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
      step={1}
      title="What do you post about?"
      subtitle="Tell us about your work and the topics you want to explore on LinkedIn."
      onSubmit={handleSubmit}
      isSaving={isSaving}
      saveButtonText="Save and continue"
      errorMessage={generalError}
    >
      {/* Role or title input (optional) */}
      <div className="space-y-1.5 text-left">
        <Label htmlFor="role_title">
          Role or title <span className="text-muted-foreground font-normal">(optional)</span>
        </Label>
        <Input
          id="role_title"
          ref={roleTitleRef}
          type="text"
          maxLength={80}
          value={roleTitle}
          onChange={(e) => setRoleTitle(e.target.value)}
          placeholder="For example, VP of Engineering or Head of Growth"
          aria-describedby={fieldErrors.role_title ? "role_title-error" : undefined}
          className={fieldErrors.role_title ? "border-destructive" : ""}
        />
        {fieldErrors.role_title && (
          <p id="role_title-error" role="alert" className="text-caption text-destructive">
            {fieldErrors.role_title}
          </p>
        )}
      </div>

      {/* Niche description required textarea */}
      <div className="space-y-1.5 text-left">
        <div className="flex items-center justify-between">
          <Label htmlFor="niche_description">
            Niche description <span className="text-primary">*</span>
          </Label>
          <span
            className={`text-caption font-mono tabular-nums ${
              nicheDescription.length > 500 ? "text-destructive" : "text-muted-foreground"
            }`}
          >
            {nicheDescription.length} / 500 characters
          </span>
        </div>
        <p id="niche_description-hint" className="text-caption text-muted-foreground">
          Two or three sentences about what you want to be known for.
        </p>
        <Textarea
          id="niche_description"
          ref={nicheRef}
          rows={4}
          value={nicheDescription}
          onChange={(e) => setNicheDescription(e.target.value)}
          placeholder="For example: I help B2B tech leaders build reliable distributed systems and scale engineering teams with clear architecture principles."
          aria-describedby={`niche_description-hint ${
            fieldErrors.niche_description ? "niche_description-error" : ""
          }`.trim()}
          className={fieldErrors.niche_description ? "border-destructive" : ""}
        />
        {fieldErrors.niche_description && (
          <p id="niche_description-error" role="alert" className="text-caption text-destructive">
            {fieldErrors.niche_description}
          </p>
        )}
      </div>
    </OnboardingShell>
  );
}
