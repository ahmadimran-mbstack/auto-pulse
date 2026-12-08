"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { authClient } from "@/lib/auth/client";
import { getMyEntitlements } from "@/lib/api";
import { tokenCache } from "@/lib/token-cache";

const SESSION_HINT_KEY = "autopulse_session_hint";
const DEFAULT_HINT_TTL_MS = 24 * 60 * 60 * 1000;
const CACHE_TTL_MS = 10_000;

interface SessionHint {
  signedIn: boolean;
  expiresAt: number;
}

const hintListeners = new Set<() => void>();

function notifyHintListeners() {
  for (const listener of hintListeners) {
    listener();
  }
}

function subscribeHint(listener: () => void) {
  hintListeners.add(listener);
  if (typeof window !== "undefined") {
    window.addEventListener("storage", listener);
  }
  return () => {
    hintListeners.delete(listener);
    if (typeof window !== "undefined") {
      window.removeEventListener("storage", listener);
    }
  };
}

function hasValidLocalTokenOrHint(): boolean {
  if (tokenCache.getCachedToken()) {
    return true;
  }
  try {
    if (typeof window === "undefined") return false;
    const raw = window.localStorage.getItem(SESSION_HINT_KEY);
    if (!raw) return false;
    const parsed = JSON.parse(raw) as Partial<SessionHint>;
    return Boolean(
      parsed.signedIn &&
        typeof parsed.expiresAt === "number" &&
        Date.now() < parsed.expiresAt
    );
  } catch {
    return false;
  }
}

function writeSessionHint(signedIn: boolean, expiresAtMs?: number) {
  try {
    if (typeof window === "undefined") return;
    if (!signedIn) {
      window.localStorage.removeItem(SESSION_HINT_KEY);
    } else {
      const hint: SessionHint = {
        signedIn: true,
        expiresAt:
          expiresAtMs && expiresAtMs > Date.now()
            ? expiresAtMs
            : Date.now() + DEFAULT_HINT_TTL_MS,
      };
      window.localStorage.setItem(SESSION_HINT_KEY, JSON.stringify(hint));
    }
    notifyHintListeners();
  } catch {
    // ignore storage errors
  }
}

let cachedSessionPromise: Promise<boolean> | null = null;
let cachedSessionAt = 0;
let cachedEntitlementsPromise: Promise<{ plan_id?: string; status?: string } | null> | null = null;
let cachedEntitlementsAt = 0;

function getSharedSessionStatus(): Promise<boolean> {
  const now = Date.now();
  if (cachedSessionPromise && now - cachedSessionAt < CACHE_TTL_MS) {
    return cachedSessionPromise;
  }
  cachedSessionAt = now;
  cachedSessionPromise = authClient
    .getSession()
    .then((res) => {
      const data = (res as {
        data?: { user?: { id?: string }; session?: { expiresAt?: string | number | Date } };
      } | null)?.data;
      const signedIn = Boolean(data?.user?.id);
      let expiresAtMs: number | undefined;
      if (data?.session?.expiresAt) {
        const ts = new Date(data.session.expiresAt).getTime();
        if (!Number.isNaN(ts)) expiresAtMs = ts;
      }
      writeSessionHint(signedIn, expiresAtMs);
      return signedIn;
    })
    .catch(() => false);
  return cachedSessionPromise;
}

function getSharedEntitlements(): Promise<{ plan_id?: string; status?: string } | null> {
  const now = Date.now();
  if (cachedEntitlementsPromise && now - cachedEntitlementsAt < CACHE_TTL_MS) {
    return cachedEntitlementsPromise;
  }
  cachedEntitlementsAt = now;
  cachedEntitlementsPromise = getMyEntitlements().catch(() => null);
  return cachedEntitlementsPromise;
}

// Instantly resolves CTA from in-memory token / non-expired local session hint (0ms),
// then verifies session & entitlements in the background without blocking the button.
export function useSessionStatus() {
  const instantSignedIn = useSyncExternalStore(
    subscribeHint,
    hasValidLocalTokenOrHint,
    () => false
  );
  const [verifiedSignedIn, setVerifiedSignedIn] = useState<boolean | null>(null);
  const [entitlements, setEntitlements] = useState<{
    currentPlanId?: string;
    currentStatus?: string;
  }>({});

  useEffect(() => {
    let active = true;

    getSharedSessionStatus().then((signedIn) => {
      if (!active) return;
      setVerifiedSignedIn(signedIn);

      if (signedIn) {
        getSharedEntitlements().then((ent) => {
          if (!active || !ent) return;
          setEntitlements({
            currentPlanId: ent.plan_id,
            currentStatus: ent.status,
          });
        });
      }
    });

    return () => {
      active = false;
    };
  }, []);

  return {
    isLoaded: true,
    isSignedIn: verifiedSignedIn ?? instantSignedIn,
    currentPlanId: entitlements.currentPlanId,
    currentStatus: entitlements.currentStatus,
  };
}
