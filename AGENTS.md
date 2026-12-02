<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

## Git Branch & Push Rules

- **NEVER push code directly to `main`** (on any remote: `origin`, `my-origin`, `devmbstack`, etc.) from local CLI or agent tools.
- Always commit changes to a feature branch (e.g., `feature/...`) and push only to that feature branch.
- Code can only be merged into `main` when the user creates and merges a Pull Request through GitHub.
