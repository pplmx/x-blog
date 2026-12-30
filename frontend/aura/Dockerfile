# Build stage
FROM node:26-alpine AS base
WORKDIR /app

# Floating major tag: rebuilds pick up Node 26 patch/minor releases without a
# manifest bump. Node 26 no longer ships corepack, so install the pnpm version
# declared in package.json instead of duplicating it here.
COPY package.json ./
RUN PNPM_VERSION="$(node -p 'require("./package.json").packageManager.split("@").pop()')" \
    && npm install -g "pnpm@${PNPM_VERSION}"

FROM base AS deps
WORKDIR /app

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY api-gen/package.json ./api-gen/

# pnpm-workspace.yaml carries the catalog/overrides that the frozen lockfile
# validates. --ignore-scripts skips dependency postinstall scripts (esbuild's
# platform binary still resolves through its optional-dependency package) and
# defers nuxt prepare until the builder stage has the full source tree.
RUN pnpm install --frozen-lockfile --ignore-scripts

FROM base AS builder
WORKDIR /app

COPY --from=deps /app/node_modules ./node_modules
COPY --from=deps /app/api-gen/node_modules ./api-gen/node_modules
COPY . .

ENV NUXT_TELEMETRY_DISABLED=1
RUN pnpm build

# Runtime OS/user layer shared by application builds. CI rebuilds this stage
# with no-cache-filters so Alpine security updates stay fresh; the runner stage
# below only copies the Nitro output and font assets.
FROM node:26-alpine AS runner-base
WORKDIR /app

ENV NODE_ENV=production \
    NUXT_TELEMETRY_DISABLED=1

# Refresh the base image's Alpine packages within the pinned minor release and
# drop npm/npx: the Nitro output runs on node alone, and the bundled npm tar
# carries HIGH advisories that are not part of the runtime surface.
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules/npm /usr/local/bin/npm /usr/local/bin/npx

RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nuxtjs

EXPOSE 3000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD wget --no-verbose --tries=1 --spider http://localhost:3000/healthz || exit 1

# Nitro's .output is self-contained; pnpm is not needed at runtime.
FROM runner-base AS runner

# Keep Nitro's directory name: the CMD below points at .output/server/index.mjs.
# Copying the directory's contents into /app instead would leave the entrypoint
# at /app/server/index.mjs and crash the container at startup.
COPY --from=builder --chown=nuxtjs:nodejs /app/.output /app/.output
# OG/cover routes read this runtime-only font path.
COPY --from=builder --chown=nuxtjs:nodejs /app/assets/fonts ./assets/fonts

USER nuxtjs

CMD ["node", ".output/server/index.mjs"]
