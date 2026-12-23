// Test setup - any global test configuration

import sanitizeHtml from "sanitize-html";
import { beforeAll } from "vite-plus/test";

import { setHtmlSanitizer } from "~~/composables/htmlSanitizer";
import { lazyLocaleNamespaces, loadLocaleBundles } from "~~/composables/i18n";
import { SANITIZE_OPTIONS } from "~~/composables/sanitizeHtmlConfig";

// happy-dom's DOM implementation cannot emulate a real browser for DOMPurify;
// use the same parser allowlist the Nuxt server uses so sanitizer tests are
// deterministic and match SSR output.
setHtmlSanitizer((html) => sanitizeHtml(html, SANITIZE_OPTIONS));

beforeAll(async () => {
	await loadLocaleBundles(lazyLocaleNamespaces);
});

// i18n: the site defaults to zh and auto-detects from the browser language.
// Tests assert deterministic Chinese UI text, so pin the detect source to
// zh-CN (happy-dom otherwise reports en-US and pages render English).
Object.defineProperty(window.navigator, "language", {
	value: "zh-CN",
	configurable: true,
});

// happy-dom (vitest 4.x) has historically differed on localStorage: some
// versions expose the object but leave getItem/setItem/clear unimplemented,
// newer 20.x builds do not define it at all (undefined on both globalThis and
// window). Install one in-memory mock unconditionally so every
// test sees the same deterministic storage regardless of the happy-dom
// version the lockfile resolves to.
const store: Record<string, string> = {};
const storageMock: Storage = {
	getItem: (key: string) => (key in store ? store[key] : null),
	setItem: (key: string, value: string) => {
		store[key] = value;
	},
	removeItem: (key: string) => {
		delete store[key];
	},
	clear: () => {
		for (const key of Object.keys(store)) {
			delete store[key];
		}
	},
	key: (index: number) => Object.keys(store)[index] ?? null,
	get length() {
		return Object.keys(store).length;
	},
};
Object.defineProperty(globalThis, "localStorage", {
	value: storageMock,
	writable: true,
	configurable: true,
});
// Wire it onto window too (same object under happy-dom, but harmless to pin
// down for environments where they differ).
if (typeof window !== "undefined" && !("localStorage" in window)) {
	Object.defineProperty(window, "localStorage", {
		value: storageMock,
		writable: true,
		configurable: true,
	});
}
