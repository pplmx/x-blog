#!/bin/sh
# Generate the TypeScript API contract from the backend's OpenAPI schema.
#
# openapi-typescript builds TypeScript ASTs through the JS compiler API, which
# the native TypeScript 7 package does not expose. Run it in a scoped dlx
# environment with TypeScript 6 rather than downgrading the app's compiler.
set -eu
cd "$(dirname "$0")/.."
input="${1:-api/openapi.json}"
output="${2:-api/generated/schema.d.ts}"
exec pnpm --package=typescript@6.0.3 --package=openapi-typescript@7.13.0 dlx openapi-typescript "$input" -o "$output"
