# =============================================================================
# Frontend Dockerfile - Multi-stage build for Nuxt 4 (Nitro server)
# =============================================================================
# Multi-stage build for Nuxt 4 (Nitro server).

# -----------------------------------------------------------------------------
# Stage 1: Base - Node.js with pnpm
# -----------------------------------------------------------------------------
# Pinned to the node 26 line on Alpine 3.24, matching CI's `node-version: '26'`
# and the toolchain the gates run on (verified against
# docker-library/official-images). Keep the exact-version tag on a live
# official-images manifest: node:24.8.1-alpine3.20 was pruned from Docker Hub
# once and buildx failed "node:24.8.1-alpine3.20: not found" (Sept-09-2026
# deploy fix).
FROM node:26.14.0-alpine3.24 AS base

# Install pnpm. node:26 no longer ships corepack — it left the Node
# distribution in v25 — so `corepack enable` exits 127 here. Install the exact
# version frontend/aura/package.json pins in `packageManager`.
RUN npm install -g pnpm@12.26.0

# -----------------------------------------------------------------------------
# Stage 2: Dependencies - Install node_modules
# -----------------------------------------------------------------------------
FROM base AS deps
WORKDIR /app

# Copy dependency files first for better caching. pnpm-workspace.yaml carries
# the `allowBuilds` allow-list; without it pnpm treats the project as a
# non-workspace and never runs the approved esbuild postinstall, so
# `nuxt build` fails with a missing esbuild binary.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./

# Install all dependencies (build needs dev deps for nuxt build).
# --ignore-scripts: the postinstall would run `nuxt prepare`, but
# nuxt.config.ts is not copied into this stage yet; the builder stage
# runs the real `nuxt build` (which prepares itself).
RUN pnpm install --frozen-lockfile --ignore-scripts

# -----------------------------------------------------------------------------
# Stage 3: Builder - Build the application
# -----------------------------------------------------------------------------
FROM base AS builder
WORKDIR /app

# Copy dependencies from deps stage
COPY --from=deps /app/node_modules ./node_modules

# Copy source code
COPY . .

# Build the application (outputs to .output/)
ENV NUXT_TELEMETRY_DISABLED=1
RUN pnpm build

# -----------------------------------------------------------------------------
# Stage 4: Production - Minimal runtime image
# -----------------------------------------------------------------------------
# Fresh node base, not `base`: pnpm is a build-time tool only. Nitro's
# .output is self-contained (it carries server/node_modules and public/), so
# the runner installs nothing and needs neither pnpm nor a package manager.
FROM node:26.14.0-alpine3.24 AS runner
WORKDIR /app

# Set production environment
ENV NODE_ENV=production \
    NUXT_TELEMETRY_DISABLED=1

# Create non-root user for security
RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nuxtjs

# .output/public already contains every public asset (sw.js, manifest, icons,
# logo, favicon); copying /app/public separately duplicated ~8 MB.
COPY --from=builder --chown=nuxtjs:nodejs /app/.output ./

# Runtime-only font file: the OG/cover image routes read it from
# process.cwd()/assets/fonts (it is not bundled into .output).
COPY --from=builder --chown=nuxtjs:nodejs /app/assets/fonts ./assets/fonts

# Switch to non-root user
USER nuxtjs

EXPOSE 3000

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget --no-verbose --tries=1 --spider http://localhost:3000 || exit 1

# Start the Nitro server
CMD ["node", ".output/server/index.mjs"]
