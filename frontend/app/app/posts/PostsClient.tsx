"use client";

import * as React from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  createColumnHelper,
  useTable,
  FlexRender,
  tableFeatures,
  columnVisibilityFeature,
} from "@tanstack/react-table";

const features = tableFeatures({
  columnVisibilityFeature,
});

import {
  MoreHorizontalIcon,
  EyeIcon,
  ExternalLinkIcon,
  Loader2Icon,
  CopyIcon,
  ArrowUpDownIcon,
  SendIcon,
  Trash2Icon,
  ImageIcon,
} from "lucide-react";
import { PublishDraftDialog } from "@/components/app/PublishDraftDialog";
import { DeletePostDialog } from "@/components/app/DeletePostDialog";
import { PageHeader } from "@/components/app/PageHeader";
import { EmptyState } from "@/components/app/EmptyState";
import { ErrorState } from "@/components/app/ErrorState";
import { StatusBadge } from "@/components/app/StatusBadge";
import { PlatformLabel } from "@/components/app/PlatformLabel";
import { PostsSkeleton } from "@/components/app/PostsSkeleton";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { usePostsQuery, useDeletePostMutation, prefetchPostDetail } from "@/lib/queries";
import { getPosts } from "@/lib/api";
import { formatDecisionTime, formatRunDate, mapTabToStatusFilter, type PostsTabFilter } from "@/lib/posts";
import type { PostListItem } from "@/types/posts";
import { toast } from "sonner";

// Dynamic import for slide-over quick view component
const PostQuickView = dynamic(
  () => import("@/components/app/PostQuickView").then((m) => m.PostQuickView),
  { ssr: false }
);

interface PostsClientProps {
  user: {
    id: string;
    name?: string | null;
    email: string;
  };
}

// Pastel tag color palettes matching the inspiration design
const TAG_COLOR_PALETTES = [
  "bg-violet-50 text-violet-700 dark:bg-violet-950/40 dark:text-violet-300 border border-violet-200/60 dark:border-violet-800/40",
  "bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300 border border-amber-200/60 dark:border-amber-800/40",
  "bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300 border border-rose-200/60 dark:border-rose-800/40",
  "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300 border border-emerald-200/60 dark:border-emerald-800/40",
  "bg-sky-50 text-sky-700 dark:bg-sky-950/40 dark:text-sky-300 border border-sky-200/60 dark:border-sky-800/40",
];

function hashString(str: string): number {
  let hash = 0;
  for (let i = 0; i < str.length; i++) {
    hash = (hash << 5) - hash + str.charCodeAt(i);
    hash |= 0;
  }
  return hash;
}

function getCategoryTags(post: PostListItem): { label: string; colorClass: string }[] {
  const tags: string[] = [];
  const normalizedTitle = (post.topic_title || "").trim().toLowerCase();

  if (post.post_format) {
    tags.push(post.post_format.replace(/_/g, " "));
  }
  if (post.topic && post.topic.trim().toLowerCase() !== normalizedTitle) {
    tags.push(post.topic.trim());
  }
  if (tags.length === 0) {
    tags.push("text");
  }

  return tags.map((tag) => ({
    label: tag,
    colorClass:
      TAG_COLOR_PALETTES[Math.abs(hashString(tag)) % TAG_COLOR_PALETTES.length],
  }));
}

function formatShortTitle(title: string, maxWords = 4): string {
  const words = title.trim().split(/\s+/).filter(Boolean);
  if (words.length <= maxWords) return title.trim();
  return `${words.slice(0, maxWords).join(" ")}...`;
}

function getDecisionTooltipText(post: PostListItem): string | null {
  const decision =
    post.approval?.decision ??
    (post.status === "approved"
      ? "approved"
      : post.status === "rejected"
        ? "rejected"
        : null);
  if (!decision || post.status === "awaiting_approval" || post.status === "draft") {
    return null;
  }
  const channel = post.approval?.channel === "slack" ? "Slack" : "Email";
  const label = decision === "approved" ? `Approved via ${channel}` : `Rejected via ${channel}`;
  const time = post.approval?.decided_at ? formatDecisionTime(post.approval.decided_at) : "";
  return time ? `${label} · ${time}` : label;
}

function getAuthenticityPercentage(score: number | null | undefined): number {
  if (score === null || score === undefined) return 93;
  if (score <= 50) return Math.max(70, 100 - score);
  return Math.min(100, score);
}

const VALID_POST_TABS: PostsTabFilter[] = [
  "all",
  "needs_approval",
  "scheduled",
  "published",
  "problems",
];

export function PostsClient({ user }: PostsClientProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const urlStatus = searchParams.get("status") as PostsTabFilter | null;

  const activeTab: PostsTabFilter =
    urlStatus && VALID_POST_TABS.includes(urlStatus) ? urlStatus : "all";

  // Cursor pagination state scoped by activeTab + base cursor
  const [paginationState, setPaginationState] = React.useState<{
    tab: PostsTabFilter;
    extraItems: PostListItem[];
    cursor: string | null | undefined;
  }>({ tab: activeTab, extraItems: [], cursor: undefined });
  const [loadingMore, setLoadingMore] = React.useState(false);

  const handleTabChange = (nextTab: PostsTabFilter) => {
    setPaginationState({ tab: nextTab, extraItems: [], cursor: undefined });
    const params = new URLSearchParams(searchParams.toString());
    if (nextTab === "all") {
      params.delete("status");
    } else {
      params.set("status", nextTab);
    }
    router.push(`/app/posts?${params.toString()}`);
  };

  // Quick view sheet state & publish draft dialog state
  const [quickViewPost, setQuickViewPost] = React.useState<PostListItem | null>(null);
  const [quickViewOpen, setQuickViewOpen] = React.useState(false);
  const [publishPostTarget, setPublishPostTarget] = React.useState<PostListItem | null>(null);

  // Query server posts for currently selected status filter
  const statusParam = mapTabToStatusFilter(activeTab);
  const { data, isLoading, isError, error, refetch } = usePostsQuery(user.id, {
    status: statusParam,
    limit: 20,
  });

  const extraItems = React.useMemo(
    () => (paginationState.tab === activeTab ? paginationState.extraItems : []),
    [paginationState.tab, paginationState.extraItems, activeTab]
  );
  const nextCursor =
    paginationState.tab === activeTab && paginationState.cursor !== undefined
      ? paginationState.cursor
      : (data?.next_cursor ?? null);

  // Combined post list: base items from query + extra items loaded via cursor
  const deleteMutation = useDeletePostMutation(user.id);
  const [deleteTarget, setDeleteTarget] = React.useState<PostListItem | null>(null);

  const postsList: PostListItem[] = React.useMemo(() => {
    const base = data?.items || [];
    if (extraItems.length === 0) return base;
    return [...base, ...extraItems];
  }, [data?.items, extraItems]);

  // Load more posts using server-side cursor pagination
  const handleLoadMore = async () => {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    try {
      const res = await getPosts({
        status: statusParam,
        cursor: nextCursor,
        limit: 20,
      });
      setPaginationState((prev) => ({
        tab: activeTab,
        extraItems: [...(prev.tab === activeTab ? prev.extraItems : []), ...res.items],
        cursor: res.next_cursor,
      }));
    } catch {
      toast.error("Failed to load more posts");
    } finally {
      setLoadingMore(false);
    }
  };

  const handleOpenQuickView = (post: PostListItem, e?: React.MouseEvent) => {
    e?.stopPropagation();
    setQuickViewPost(post);
    setQuickViewOpen(true);
  };

  const handleCopyText = async (text: string, e?: React.MouseEvent) => {
    e?.stopPropagation();
    try {
      await navigator.clipboard.writeText(text);
      toast.success("Caption copied to clipboard");
    } catch {
      toast.error("Failed to copy caption");
    }
  };

  // Table columns definition with TanStack Table helper
  const columnHelper = React.useMemo(
    () => createColumnHelper<typeof features, PostListItem>(),
    []
  );

  const columns = React.useMemo(
    () =>
      columnHelper.columns([
        // 1. Full Name / Post Topic
        columnHelper.accessor("topic_title", {
          header: () => (
            <div className="flex items-center gap-1.5 font-semibold text-xs text-foreground uppercase tracking-wider">
              <span>Topic / Title</span>
              <ArrowUpDownIcon className="size-3 text-muted-foreground" />
            </div>
          ),
          cell: ({ row }) => {
            const post = row.original;
            return (
              <div
                className="flex items-center gap-3 min-w-0 w-full cursor-pointer group"
                onClick={() => handleOpenQuickView(post)}
              >
                {/* Fixed 40x40 square thumbnail or neutral placeholder so every row aligns */}
                <div className="size-10 rounded-lg border border-border bg-muted overflow-hidden shrink-0 flex items-center justify-center">
                  {post.thumb_url ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={post.thumb_url}
                      alt={post.image_alt_text || post.topic_title}
                      loading="lazy"
                      className="size-10 object-cover group-hover:scale-105 transition-transform duration-200 motion-reduce:transition-none"
                    />
                  ) : (
                    <ImageIcon className="size-4 text-muted-foreground opacity-60" aria-hidden="true" />
                  )}
                </div>

                <div className="min-w-0 flex-1 space-y-0.5">
                  <p
                    title={post.topic_title}
                    className="text-sm font-semibold text-foreground truncate group-hover:underline"
                  >
                    {formatShortTitle(post.topic_title, 4)}
                  </p>
                  <p className="text-xs text-muted-foreground truncate">
                    <span className="font-medium text-foreground/75">
                      {formatRunDate(post.run_date)}
                    </span>
                    {post.caption_preview ? ` · ${post.caption_preview}` : ""}
                  </p>
                </div>
              </div>
            );
          },
        }),

        // 2. Channel & Status (fixed row height; decision provenance shown in tooltip & drawer)
        columnHelper.accessor("status", {
          header: () => (
            <span className="font-semibold text-xs text-foreground uppercase tracking-wider">
              Channel & Status
            </span>
          ),
          cell: ({ row }) => {
            const post = row.original;
            const decisionTip = getDecisionTooltipText(post);
            const statusNode = (
              <StatusBadge
                status={post.status}
                className="px-2 py-0.5 text-[11px]"
                label={
                  post.status === "draft"
                    ? "Draft"
                    : post.status === "awaiting_approval"
                      ? "Approval"
                      : post.status === "expired"
                        ? "Skipped"
                        : undefined
                }
              />
            );
            return (
              <div className="flex items-center gap-1.5 min-w-0">
                <PlatformLabel platform="linkedin" size="xs" />
                {decisionTip ? (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span className="inline-flex">{statusNode}</span>
                    </TooltipTrigger>
                    <TooltipContent side="top">{decisionTip}</TooltipContent>
                  </Tooltip>
                ) : (
                  statusNode
                )}
              </div>
            );
          },
        }),

        // 3. Category / Content Type Tags (max 2 tags + '+N' chip, hidden on smaller screens)
        columnHelper.display({
          id: "category",
          header: () => (
            <span className="font-semibold text-xs text-foreground uppercase tracking-wider">
              Category
            </span>
          ),
          cell: ({ row }) => {
            const tags = getCategoryTags(row.original);
            const visibleTags = tags.slice(0, 2);
            const extraCount = tags.length - visibleTags.length;
            return (
              <div className="flex items-center gap-1.5 min-w-0 overflow-hidden">
                {visibleTags.map((t, idx) => (
                  <span
                    key={idx}
                    className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium select-none max-w-[140px] truncate ${t.colorClass}`}
                  >
                    {t.label}
                  </span>
                ))}
                {extraCount > 0 && (
                  <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-muted text-muted-foreground border border-border shrink-0">
                    +{extraCount}
                  </span>
                )}
              </div>
            );
          },
        }),

        // 4. Authenticity Score (Horizontal bar + percentage like inspiration)
        columnHelper.accessor("ai_score", {
          header: () => (
            <div className="flex items-center gap-1.5 font-semibold text-xs text-foreground uppercase tracking-wider">
              <span>Authenticity Score</span>
              <ArrowUpDownIcon className="size-3 text-muted-foreground" />
            </div>
          ),
          cell: ({ row }) => {
            const authenticity = getAuthenticityPercentage(row.original.ai_score);
            return (
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="w-20 xl:w-24 bg-muted rounded-full h-2 overflow-hidden shrink-0">
                  <div
                    className="bg-primary h-full rounded-full transition-all duration-300"
                    style={{ width: `${authenticity}%` }}
                  />
                </div>
                <span className="text-xs font-semibold tabular-nums text-foreground shrink-0">
                  {authenticity}%
                </span>
              </div>
            );
          },
        }),

        // 5. Actions (Quick view, Copy, Detail, 3-dots)
        columnHelper.display({
          id: "actions",
          header: () => <span className="sr-only">Actions</span>,
          cell: ({ row }) => {
            const post = row.original;
            return (
              <div
                className="flex items-center justify-end gap-1 whitespace-nowrap"
                onClick={(e) => e.stopPropagation()}
              >
                {post.status === "draft" && (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-8 text-primary hover:text-primary hover:bg-primary/10"
                        onClick={() => setPublishPostTarget(post)}
                        aria-label="Post now"
                      >
                        <SendIcon className="size-4" />
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="top">Post now</TooltipContent>
                  </Tooltip>
                )}
                <Button
                  variant="ghost"
                  size="icon"
                  className="size-8 text-muted-foreground hover:text-foreground"
                  onClick={() => handleOpenQuickView(post)}
                  title="Quick view"
                >
                  <EyeIcon className="size-4" />
                </Button>

                <Button
                  variant="ghost"
                  size="icon"
                  className="size-8 text-muted-foreground hover:text-foreground"
                  onClick={(e) => handleCopyText(post.caption_preview, e)}
                  title="Copy caption"
                >
                  <CopyIcon className="size-4" />
                </Button>

                <Button
                  asChild
                  variant="ghost"
                  size="icon"
                  className="size-8 text-muted-foreground hover:text-foreground"
                  title="Open full page"
                >
                  <Link href={`/app/posts/${post.id}`}>
                    <ExternalLinkIcon className="size-4" />
                  </Link>
                </Button>

                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-8 text-muted-foreground hover:text-foreground"
                      aria-label="More actions"
                    >
                      <MoreHorizontalIcon className="size-4" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-44">
                    {post.status === "draft" && (
                      <DropdownMenuItem
                        onClick={() => setPublishPostTarget(post)}
                        className="cursor-pointer font-medium"
                      >
                        <SendIcon className="size-4 mr-2" />
                        <span>Post now</span>
                      </DropdownMenuItem>
                    )}
                    <DropdownMenuItem
                      onClick={() => handleOpenQuickView(post)}
                      className="cursor-pointer"
                    >
                      <EyeIcon className="size-4 mr-2" />
                      <span>Quick view</span>
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onClick={(e) => handleCopyText(post.caption_preview, e)}
                      className="cursor-pointer"
                    >
                      <CopyIcon className="size-4 mr-2" />
                      <span>Copy caption</span>
                    </DropdownMenuItem>
                    <DropdownMenuItem asChild>
                      <Link
                        href={`/app/posts/${post.id}`}
                        className="flex items-center cursor-pointer"
                      >
                        <ExternalLinkIcon className="size-4 mr-2" />
                        <span>Open full page</span>
                      </Link>
                    </DropdownMenuItem>
                    <DropdownMenuSeparator />
                    {post.status === "publishing" ? (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <div>
                            <DropdownMenuItem
                              disabled
                              className="text-destructive focus:text-destructive opacity-50 cursor-not-allowed"
                            >
                              <Trash2Icon className="size-4 mr-2" />
                              <span>Delete</span>
                            </DropdownMenuItem>
                          </div>
                        </TooltipTrigger>
                        <TooltipContent>Being published right now</TooltipContent>
                      </Tooltip>
                    ) : (
                      <DropdownMenuItem
                        onClick={() => setDeleteTarget(post)}
                        className="cursor-pointer text-destructive focus:text-destructive focus:bg-destructive/10"
                      >
                        <Trash2Icon className="size-4 mr-2" />
                        <span>Delete</span>
                      </DropdownMenuItem>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            );
          },
        }),
      ]),
    [columnHelper]
  );

  const table = useTable({
    features,
    data: postsList,
    columns,
    getRowId: (row) => row.id,
  });

  return (
    <div className="p-4 sm:p-6 lg:p-8 space-y-6 max-w-7xl mx-auto w-full min-w-0">
      <PageHeader
        title="Posts"
        description="Review, inspect, and track all daily generated LinkedIn drafts."
      />

      {/* Tabs Filter */}
      <Tabs
        value={activeTab}
        onValueChange={(val) => handleTabChange(val as PostsTabFilter)}
      >
        <TabsList className="bg-muted p-1">
          <TabsTrigger value="all">All</TabsTrigger>
          <TabsTrigger value="needs_approval">Needs approval</TabsTrigger>
          <TabsTrigger value="scheduled">Scheduled</TabsTrigger>
          <TabsTrigger value="published">Published</TabsTrigger>
          <TabsTrigger value="problems">Problems</TabsTrigger>
        </TabsList>
      </Tabs>

      {/* Loading state */}
      {isLoading && postsList.length === 0 ? (
        <PostsSkeleton showHeader={false} />
      ) : isError ? (
        <div className="py-12">
          <ErrorState
            message={
              error instanceof Error
                ? error.message
                : "Unable to load posts for this filter."
            }
            error={error}
            onRetry={() => refetch()}
          />
        </div>
      ) : postsList.length === 0 ? (
        <EmptyState
          message={
            activeTab === "all"
              ? "No posts found in your publishing pipeline."
              : `No posts currently found under ${activeTab.replace("_", " ")}.`
          }
          action={
            <Button asChild variant="outline" size="sm">
              <Link href="/app">Return to Overview</Link>
            </Button>
          }
        />
      ) : (
        <div className="space-y-4">
          {/* Desktop & Tablet Table (>= 768px) */}
          <div className="overflow-hidden rounded-xl border border-border bg-card shadow-xs hidden md:block">
            <Table className="table-fixed w-full">
              <colgroup>
                <col className="w-auto" />
                <col className="w-[185px]" />
                <col className="hidden lg:table-column w-[145px]" />
                <col className="w-[165px]" />
                <col className="w-[205px]" />
              </colgroup>
              <TableHeader className="bg-muted/30">
                {table.getHeaderGroups().map((headerGroup) => (
                  <TableRow key={headerGroup.id} className="hover:bg-transparent">
                    {headerGroup.headers.map((header) => (
                      <TableHead
                        key={header.id}
                        colSpan={header.colSpan}
                        className={`h-12 px-4 ${
                          header.column.id === "category" ? "hidden lg:table-cell" : ""
                        }`}
                      >
                        {header.isPlaceholder ? null : (
                          <FlexRender header={header} />
                        )}
                      </TableHead>
                    ))}
                  </TableRow>
                ))}
              </TableHeader>
              <TableBody>
                {table.getRowModel().rows.map((row) => (
                  <TableRow
                    key={row.id}
                    onClick={() => handleOpenQuickView(row.original)}
                    onMouseEnter={() => prefetchPostDetail(user.id, row.original.id)}
                    className="cursor-pointer hover:bg-muted/30 transition-colors h-16 border-b border-border/60"
                  >
                    {row.getVisibleCells().map((cell) => (
                      <TableCell
                        key={cell.id}
                        className={`px-4 py-3 align-middle overflow-hidden ${
                          cell.column.id === "category" ? "hidden lg:table-cell" : ""
                        }`}
                      >
                        <FlexRender cell={cell} />
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>

          {/* Mobile & Small Tablet Card View (< 768px) */}
          <div className="space-y-3 md:hidden">
            {postsList.map((post) => {
              const tags = getCategoryTags(post);
              const authenticity = getAuthenticityPercentage(post.ai_score);

              return (
                <div
                  key={post.id}
                  onClick={() => handleOpenQuickView(post)}
                  className="p-4 rounded-xl border border-border bg-card hover:border-primary/40 transition-colors space-y-3 cursor-pointer shadow-xs"
                >
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <span className="text-xs font-medium text-muted-foreground tabular-nums">
                      {formatRunDate(post.run_date)}
                    </span>
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <PlatformLabel platform="linkedin" size="xs" />
                      <StatusBadge status={post.status} />
                    </div>
                  </div>

                  <div className="flex items-center gap-3">
                    <div className="size-10 rounded-lg border border-border bg-muted overflow-hidden shrink-0 flex items-center justify-center">
                      {post.thumb_url ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          src={post.thumb_url}
                          alt={post.image_alt_text || post.topic_title}
                          loading="lazy"
                          className="size-10 object-cover"
                        />
                      ) : (
                        <ImageIcon className="size-4 text-muted-foreground opacity-60" aria-hidden="true" />
                      )}
                    </div>
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <p className="text-sm font-semibold text-foreground truncate">
                        {post.topic_title}
                      </p>
                      <p className="text-xs text-muted-foreground line-clamp-1">
                        {post.caption_preview || "No caption text"}
                      </p>
                    </div>
                  </div>

                  {/* Pastel Tags and Authenticity Score */}
                  <div className="flex items-center justify-between gap-2 pt-1 border-t border-border/40">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      {tags.slice(0, 2).map((t, idx) => (
                        <span
                          key={idx}
                          className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium ${t.colorClass}`}
                        >
                          {t.label}
                        </span>
                      ))}
                    </div>

                    <div className="flex items-center gap-2">
                      <div className="w-16 bg-muted rounded-full h-1.5 overflow-hidden">
                        <div
                          className="bg-primary h-full rounded-full"
                          style={{ width: `${authenticity}%` }}
                        />
                      </div>
                      <span className="text-xs font-semibold tabular-nums text-foreground">
                        {authenticity}%
                      </span>
                    </div>
                  </div>

                  {post.status === "draft" && (
                    <div
                      className="pt-2 border-t border-border/40 flex justify-end"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-8 text-xs gap-1.5"
                        onClick={() => setPublishPostTarget(post)}
                      >
                        <SendIcon className="size-3.5" />
                        <span>Post now</span>
                      </Button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Load more cursor pagination */}
          {nextCursor && (
            <div className="flex justify-center pt-4">
              <Button
                variant="outline"
                size="sm"
                onClick={handleLoadMore}
                disabled={loadingMore}
                className="h-9 px-4 gap-2"
              >
                {loadingMore ? (
                  <>
                    <Loader2Icon className="size-4 animate-spin" />
                    <span>Loading more posts...</span>
                  </>
                ) : (
                  <span>Load more</span>
                )}
              </Button>
            </div>
          )}
        </div>
      )}

      {/* Slide-over quick view right sidebar */}
      <PostQuickView
        post={quickViewPost}
        open={quickViewOpen}
        onOpenChange={setQuickViewOpen}
      />

      {/* Publish draft-ready post dialog */}
      <PublishDraftDialog
        open={Boolean(publishPostTarget)}
        onOpenChange={(open) => {
          if (!open) setPublishPostTarget(null);
        }}
        userId={user.id}
        post={publishPostTarget}
        onPublished={() => refetch()}
      />

      {/* Delete post confirmation dialog */}
      <DeletePostDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        postTitle={
          deleteTarget
            ? deleteTarget.topic_title || deleteTarget.caption_preview.split("\n")[0] || ""
            : ""
        }
        isDeleting={deleteMutation.isPending}
        onConfirm={async () => {
          if (!deleteTarget) return;
          const targetId = deleteTarget.id;
          try {
            await deleteMutation.mutateAsync(targetId);
            setPaginationState((prev) => ({
              ...prev,
              extraItems: prev.extraItems.filter((item) => item.id !== targetId),
            }));
            setDeleteTarget(null);
            toast.success("Post deleted");
          } catch (err) {
            setDeleteTarget(null);
            toast.error(err instanceof Error ? err.message : "Could not delete post.");
          }
        }}
      />
    </div>
  );
}
