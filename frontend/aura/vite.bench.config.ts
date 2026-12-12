/**
 * Bench-only Vitest config: keeps timing tests out of the normal suite.
 *
 * Run: pnpm bench:comment
 */
import { defineConfig } from "vite-plus";

import base from "./vite.config";

export default defineConfig({
	...base,
	test: {
		...base.test,
		include: ["tests/bench/**/*.bench.ts"],
		exclude: [],
		coverage: { enabled: false },
	},
});
