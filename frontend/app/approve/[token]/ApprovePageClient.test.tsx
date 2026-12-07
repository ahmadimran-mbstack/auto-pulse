import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { ApprovePageClient } from "./ApprovePageClient";

vi.mock("@/lib/env", () => ({
  env: { apiUrl: "http://localhost:8000" },
}));

describe("ApprovePageClient", () => {
  it("renders initial loading shell cleanly without SSR errors", () => {
    const html = renderToStaticMarkup(<ApprovePageClient token="test-token-123" />);
    expect(html).toContain("AutoPulse");
  });
});
