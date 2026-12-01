"use client";

import * as React from "react";
import Link from "next/link";
import { Bell, AlertTriangle, AlertCircle, Clock, CheckCircle2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { DashboardData } from "@/types/dashboard";

interface AlertsCardProps {
  data?: DashboardData;
}

export function AlertsCard({ data }: AlertsCardProps) {
  const [showAll, setShowAll] = React.useState(false);

  // Derive active alerts based on LinkedIn connection and post states
  const linkedin = data?.connections?.find((c) => c.provider === "linkedin");
  const alerts: {
    id: string;
    message: string;
    action: string;
    href: string;
    icon: typeof AlertCircle;
    iconColor: string;
  }[] = [];

  // LinkedIn not connected
  if (!linkedin || linkedin.status === "not_connected") {
    alerts.push({
      id: "li_not_connected",
      message: "LinkedIn is not connected.",
      action: "Connect",
      href: "/app/connections",
      icon: AlertCircle,
      iconColor: "text-status-danger-fg",
    });
  } else if (linkedin.status === "expired" || (linkedin.days_left ?? 0) <= 0) {
    alerts.push({
      id: "li_expired",
      message: "LinkedIn connection has expired.",
      action: "Reconnect",
      href: "/app/connections",
      icon: AlertCircle,
      iconColor: "text-status-danger-fg",
    });
  } else if ((linkedin.days_left ?? 0) <= 7) {
    alerts.push({
      id: "li_expiring",
      message: `LinkedIn token expires in ${linkedin.days_left} days.`,
      action: "Reconnect",
      href: "/app/connections",
      icon: AlertTriangle,
      iconColor: "text-status-warning-fg",
    });
  }

  // Post awaiting approval
  if (data?.stats?.awaiting_approval && data.stats.awaiting_approval > 0) {
    alerts.push({
      id: "awaiting_approval",
      message: `${data.stats.awaiting_approval} post waiting for your approval.`,
      action: "Review",
      href: "/app?status=needs_approval",
      icon: Clock,
      iconColor: "text-status-warning-fg",
    });
  }

  // Failed posts
  if (data?.stats?.failed_30d && data.stats.failed_30d > 0) {
    alerts.push({
      id: "post_failed",
      message: `${data.stats.failed_30d} post failed to publish to LinkedIn.`,
      action: "Open",
      href: "/app?status=problems",
      icon: AlertCircle,
      iconColor: "text-status-danger-fg",
    });
  }

  const visibleAlerts = showAll ? alerts : alerts.slice(0, 3);
  const hasMore = alerts.length > 3;

  return (
    <div
      role="region"
      aria-label="Alerts"
      data-slot="card"
      className="w-full min-w-0 h-full overflow-hidden rounded-xl border border-card-border bg-card p-4 flex flex-col justify-between gap-3 transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-sm"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-muted-foreground">Alerts</span>
          <Badge
            variant={alerts.length > 0 ? "secondary" : "outline"}
            className="h-5 px-1.5 text-[11px] font-medium tabular-nums"
          >
            {alerts.length}
          </Badge>
        </div>
        <div
          className={cn(
            "flex size-9 shrink-0 items-center justify-center rounded-lg border",
            alerts.length > 0
              ? "bg-status-warning-bg text-status-warning-fg border-status-warning-border"
              : "bg-status-success-bg text-status-success-fg border-status-success-border"
          )}
        >
          <Bell className="size-4" strokeWidth={1.75} aria-hidden="true" />
        </div>
      </div>

      {alerts.length === 0 ? (
        <div className="flex items-center gap-2.5 py-2">
          <CheckCircle2
            className="size-4 shrink-0 text-status-success-fg"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <div className="min-w-0">
            <p className="text-sm font-medium text-foreground">
              You&apos;re all caught up
            </p>
            <p className="text-xs text-muted-foreground">
              No connection or post issues right now.
            </p>
          </div>
        </div>
      ) : (
        <div className="space-y-1.5">
          {visibleAlerts.map((alert, idx) => {
            const Icon = alert.icon;
            const isZebra = idx % 2 === 1;
            return (
              <div
                key={alert.id}
                className={cn(
                  "flex min-h-8 items-center justify-between gap-2 rounded-lg px-2 py-1 text-xs transition-colors",
                  isZebra ? "bg-stripe" : "bg-card"
                )}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <Icon
                    className={cn("size-3.5 shrink-0", alert.iconColor)}
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span className="text-xs font-normal text-foreground leading-snug">
                    {alert.message}
                  </span>
                </div>
                <Link
                  href={alert.href}
                  className="text-xs font-medium text-primary hover:underline shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-xs"
                >
                  {alert.action}
                </Link>
              </div>
            );
          })}

          {hasMore && (
            <button
              type="button"
              onClick={() => setShowAll((prev) => !prev)}
              className="text-xs font-medium text-primary hover:underline pt-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-xs"
            >
              {showAll ? "Show less" : `View all (${alerts.length})`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
