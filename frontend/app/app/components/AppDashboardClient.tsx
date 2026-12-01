"use client";

import * as React from "react";
import { useSearchParams } from "next/navigation";
import {
  useDashboardQuery,
  usePostsQuery,
  useProfileQuery,
} from "@/lib/queries";
import { OverviewSkeleton } from "@/components/app/OverviewSkeleton";
import {
  OverviewToolsRow,
  type DateFilterRange,
  type ViewMode,
} from "@/components/app/overview-tools-row";
import { Last30DaysCard } from "@/components/app/last-30-days-card";
import { AlertsCard } from "@/components/app/alerts-card";
import { TodayCard } from "@/components/app/today-card";
import { OverviewPostsSection } from "@/components/app/overview-posts-section";
import { computeBusinessCompleteness } from "@/components/app/overview/business-completeness";
import { BusinessStickyNote } from "@/components/app/overview/BusinessStickyNote";
import { BusinessScoreCard } from "@/components/app/overview/BusinessScoreCard";
import {
  ImageAccuracyCard,
  SHOW_IMAGE_ACCURACY,
} from "@/components/app/overview/ImageAccuracyCard";
import { Button } from "@/components/ui/button";
import { mapTabToStatusFilter, type PostsTabFilter } from "@/lib/posts";
import { Globe } from "lucide-react";
import { ErrorState } from "@/components/app/ErrorState";
import { toast } from "sonner";
import { patchProfile } from "@/lib/api";
import { SlackDisconnectedBanner } from "@/components/app/SlackDisconnectedBanner";
import { cn } from "@/lib/utils";

interface AppDashboardClientProps {
  user: {
    id: string;
    name?: string | null;
    email: string;
  };
  apiUrl?: string;
}

export function AppDashboardClient({ user }: AppDashboardClientProps) {
  const searchParams = useSearchParams();
  const statusParam = searchParams.get("status") as PostsTabFilter | null;
  const mappedStatus = statusParam ? mapTabToStatusFilter(statusParam) : undefined;

  // 1. TanStack Query: Fetch dashboard stats and today preview
  const {
    data: dashboardData,
    isLoading: isDashLoading,
    isError: isDashError,
    error: dashError,
    refetch: refetchDash,
  } = useDashboardQuery(user.id);

  // 2. TanStack Query: Fetch full profile for business info completeness
  const {
    data: profileData,
    isLoading: isProfileLoading,
    isError: isProfileError,
    refetch: refetchProfile,
  } = useProfileQuery(user.id);

  // 3. TanStack Query: Fetch posts with status filter
  const [limit, setLimit] = React.useState(20);
  const {
    data: postsData,
    isLoading: isPostsLoading,
    isError: isPostsError,
    error: postsError,
    refetch: refetchPosts,
    isFetching: isFetchingPosts,
  } = usePostsQuery(user.id, {
    status: mappedStatus,
    limit,
  });

  // Client search and filter state
  const [searchQuery, setSearchQuery] = React.useState("");
  const [dateRange, setDateRange] = React.useState<DateFilterRange>("all");

  // Device timezone detection for schedule alignment
  const deviceTz = React.useSyncExternalStore(
    () => () => {},
    (): string | null => {
      try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone || null;
      } catch {
        return null;
      }
    },
    (): string | null => null
  );

  const profileTz = dashboardData?.profile?.timezone;
  const isTzMismatch = Boolean(deviceTz && profileTz && deviceTz !== profileTz);
  const [dismissTzNotice, setDismissTzNotice] = React.useState(false);
  const [isSyncingTz, setIsSyncingTz] = React.useState(false);

  const handleSyncTimezone = async () => {
    if (!deviceTz) return;
    setIsSyncingTz(true);
    try {
      await patchProfile({ timezone: deviceTz });
      toast.success(`Schedule timezone synced to ${deviceTz}`);
      refetchDash();
      refetchPosts();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to update schedule timezone");
    } finally {
      setIsSyncingTz(false);
    }
  };

  const storedViewMode = React.useSyncExternalStore(
    (callback) => {
      window.addEventListener("storage", callback);
      return () => window.removeEventListener("storage", callback);
    },
    (): ViewMode => {
      try {
        const saved = localStorage.getItem("autopulse_overview_view_mode") as ViewMode | null;
        return saved === "grid" || saved === "list" ? saved : "grid";
      } catch {
        return "grid";
      }
    },
    (): ViewMode => "grid"
  );
  const [userViewMode, setUserViewMode] = React.useState<ViewMode | null>(null);
  const viewMode = userViewMode ?? storedViewMode;

  const handleViewModeChange = (mode: ViewMode) => {
    setUserViewMode(mode);
    try {
      localStorage.setItem("autopulse_overview_view_mode", mode);
    } catch {
      // ignore
    }
  };

  // If loading, display skeleton layout matching exact shape
  if (isDashLoading || isPostsLoading) {
    return <OverviewSkeleton />;
  }

  // If initial query fails, display centered error block with Try again and Details
  if (isDashError || isPostsError || !dashboardData) {
    return (
      <div className="py-16 px-4">
        <ErrorState
          title="Unable to load dashboard"
          message="Something went wrong while fetching your posts and statistics."
          error={dashError || postsError}
          onRetry={() => {
            refetchDash();
            refetchPosts();
          }}
          className="max-w-lg mx-auto border-0 bg-transparent shadow-none"
        />
      </div>
    );
  }

  const completeness = computeBusinessCompleteness(profileData, dashboardData.profile);

  // Filter posts on client by search query and date range
  const rawPosts = postsData?.items || dashboardData.recent_posts || [];
  const now = new Date();

  const filteredPosts = rawPosts.filter((post) => {
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      const matchTitle = post.topic_title?.toLowerCase().includes(q);
      const matchCaption = post.caption_preview?.toLowerCase().includes(q);
      if (!matchTitle && !matchCaption) {
        return false;
      }
    }

    if (dateRange !== "all") {
      const postDate = new Date(post.created_at || post.run_date);
      if (!isNaN(postDate.getTime())) {
        const diffDays = (now.getTime() - postDate.getTime()) / (1000 * 60 * 60 * 24);
        if (dateRange === "7d" && diffDays > 7) {
          return false;
        }
        if (dateRange === "30d" && diffDays > 30) {
          return false;
        }
      }
    }

    return true;
  });

  return (
    <div className="w-full max-w-full min-w-0 overflow-x-hidden p-4 sm:p-6 lg:p-8 space-y-5">
      <SlackDisconnectedBanner userId={user.id} />

      {/* Timezone alignment notice: alerts user when device timezone differs from profile schedule timezone */}
      {isTzMismatch && !dismissTzNotice && (
        <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3 p-3.5 rounded-xl border border-primary/30 bg-primary/5 text-xs text-foreground shadow-xs">
          <div className="flex items-center gap-2.5">
            <Globe className="size-4 text-primary shrink-0" />
            <p className="leading-relaxed">
              <span>Your scheduled posting timezone is </span>
              <span className="font-semibold">{profileTz}</span>
              <span>, but your current browser is in </span>
              <span className="font-semibold text-primary">{deviceTz}</span>
              <span>. Sync them to ensure posts generate and publish at your exact local hours.</span>
            </p>
          </div>
          <div className="flex items-center gap-2 self-end sm:self-auto shrink-0">
            <Button
              size="sm"
              variant="default"
              disabled={isSyncingTz}
              onClick={handleSyncTimezone}
              className="h-7 text-xs px-2.5 shadow-xs font-medium"
            >
              {isSyncingTz ? "Syncing..." : `Sync to ${deviceTz}`}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setDismissTzNotice(true)}
              className="h-7 text-xs text-muted-foreground px-2"
            >
              Keep {profileTz}
            </Button>
          </div>
        </div>
      )}

      {/* 0. Sticky Note (shown only when business info is incomplete) */}
      {!isProfileLoading && <BusinessStickyNote completeness={completeness} />}

      {/* 1. Row of 3 summary cards: Business info score | Image accuracy | Alerts */}
      <div
        className={cn(
          "grid grid-cols-1 gap-4 w-full min-w-0 items-stretch",
          SHOW_IMAGE_ACCURACY
            ? "md:grid-cols-2 lg:grid-cols-3"
            : "md:grid-cols-2"
        )}
      >
        <div className="motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-2 motion-safe:duration-300">
          <BusinessScoreCard
            completeness={completeness}
            isLoading={isProfileLoading}
            isError={isProfileError}
            onRetry={() => {
              refetchProfile();
            }}
          />
        </div>

        {SHOW_IMAGE_ACCURACY && (
          <div
            style={{ animationDelay: "70ms" }}
            className="motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-2 motion-safe:duration-300 motion-safe:fill-mode-both"
          >
            <ImageAccuracyCard />
          </div>
        )}

        <div
          style={{ animationDelay: SHOW_IMAGE_ACCURACY ? "140ms" : "70ms" }}
          className={cn(
            "motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-2 motion-safe:duration-300 motion-safe:fill-mode-both",
            SHOW_IMAGE_ACCURACY && "md:col-span-2 lg:col-span-1"
          )}
        >
          <AlertsCard data={dashboardData} />
        </div>
      </div>

      {/* 2. Row: Analytics + Today (side by side, 50/50 on large screens) */}
      <div
        style={{ animationDelay: "180ms" }}
        className="grid grid-cols-1 lg:grid-cols-2 gap-4 w-full min-w-0 items-stretch motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-2 motion-safe:duration-300 motion-safe:fill-mode-both"
      >
        <section className="flex flex-col space-y-2.5 min-w-0 w-full">
          <h2 className="font-sans text-base font-semibold tracking-tight text-foreground">
            Analytics
          </h2>
          <div className="flex-1 min-h-0">
            <Last30DaysCard
              stats={dashboardData.stats}
              connections={dashboardData.connections}
            />
          </div>
        </section>

        <section className="flex flex-col space-y-2.5 min-w-0 w-full">
          <h2 className="font-sans text-base font-semibold tracking-tight text-foreground">
            Today
          </h2>
          <div className="flex-1 min-h-0">
            <TodayCard
              today={dashboardData.today}
              schedule={dashboardData.schedule}
              timezone={dashboardData.profile?.timezone}
            />
          </div>
        </section>
      </div>

      {/* 3. Posts / Drafts (full width below, with segmented tabs + tools row) */}
      <div
        style={{ animationDelay: "240ms" }}
        className="motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-2 motion-safe:duration-300 motion-safe:fill-mode-both"
      >
        <OverviewPostsSection
          posts={filteredPosts}
          viewMode={viewMode}
          brandPrimaryHex={dashboardData.profile?.brand_primary_hex}
          hasNextPage={!!postsData?.next_cursor}
          isFetchingNextPage={isFetchingPosts}
          onLoadMore={() => setLimit((prev) => prev + 20)}
          toolsSlot={
            <OverviewToolsRow
              searchQuery={searchQuery}
              onSearchChange={setSearchQuery}
              dateRange={dateRange}
              onDateRangeChange={setDateRange}
              viewMode={viewMode}
              onViewModeChange={handleViewModeChange}
              connections={dashboardData.connections}
            />
          }
        />
      </div>
    </div>
  );
}
