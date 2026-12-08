import { redirect } from "next/navigation";

// Removed onboarding step 4: redirect legacy URLs to /onboarding (never 404)
export default function RemovedOnboardingSchedulePage() {
  redirect("/onboarding");
}
