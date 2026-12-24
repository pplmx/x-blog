import { defineConfig, devices } from "@playwright/test";

// CI shares the frontend-test build artifact into e2e-test; skip rebuilding
// when that prebuilt Nitro output is already present.
const prebuilt = process.env.E2E_PREBUILT === "1";

export default defineConfig({
	testDir: "./e2e",
	fullyParallel: false,
	forbidOnly: false,
	retries: 1,
	workers: 1,
	reporter: "line",
	timeout: 30_000,
	expect: {
		timeout: 5000,
		// Theme regression baselines live beside the spec. They are generated
		// on Linux; the computed-style half runs on every platform.
		toHaveScreenshot: { animations: "disabled", caret: "hide", maxDiffPixelRatio: 0.02 },
	},
	snapshotPathTemplate: "{testDir}/{testFilePath}-snapshots/{arg}{ext}",
	// Pre-compile every page with a real browser before tests start — Nuxt dev
	// compiles on demand, and dynamic imports issued mid-compile fail with
	// "Failed to fetch dynamically imported module".
	globalSetup: "./e2e/global-setup.ts",
	use: {
		baseURL: "http://localhost:34567",
		// i18n auto-detects from the browser language; pin zh-CN so the
		// deterministic zh baseline matches the hand-written Chinese assertions.
		locale: "zh-CN",
		trace: "on-first-retry",
		// GitHub Actions runners expose a tiny /dev/shm; without this Chromium
		// (with the memory-heavy admin editor specs) OOMs and the browser process
		// dies mid-test, surfacing as "Target page, context or browser has been
		// closed" in apiRequestContext calls. --no-sandbox is standard on GH runners.
		launchOptions: {
			args: ["--disable-dev-shm-usage", "--no-sandbox"],
		},
	},
	webServer: {
		// E2E runs against a production build: dev-mode on-demand compilation
		// races browser dynamic imports (every admin test failed once per run),
		// and tests should exercise the same artifact users get. With
		// E2E_PREBUILT=1 the build artifact came from frontend-test, so only the
		// preview server starts here.
		command: prebuilt ? "pnpm preview --port 34567" : "pnpm build && pnpm preview --port 34567",
		url: "http://localhost:34567",
		reuseExistingServer: !process.env.CI,
		timeout: 300_000,
	},
	projects: [
		{
			name: "chromium",
			use: { ...devices["Desktop Chrome"] },
		},
	],
});
