#!/bin/sh
# Generate the TypeScript API contract from the backend's OpenAPI schema.
#
# openapi-typescript builds TypeScript ASTs through the JS compiler API, which
# the native TypeScript 7 package does not expose. The locked api-gen workspace
# package pins TypeScript 6 separately so generation needs no network or dlx
# resolution and stays isolated from the app's compiler.
set -eu
cd "$(dirname "$0")/.."
input="${1:-api/openapi.json}"
output="${2:-api/generated/schema.d.ts}"
generator="api-gen/node_modules/.bin/openapi-typescript"
if [ ! -x "$generator" ]; then
	echo "missing OpenAPI generator; run 'pnpm install' in frontend/aura first" >&2
	exit 1
fi
exec "$generator" "$input" -o "$output"
