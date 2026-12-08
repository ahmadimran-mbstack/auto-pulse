import { redirect } from "next/navigation";

// Removed onboarding step 3: redirect legacy URLs to /onboarding (never 404)
export default function RemovedOnboardingApprovalsPage() {
  redirect("/onboarding");
}
