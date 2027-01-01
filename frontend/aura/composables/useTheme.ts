/**
 * Dark/light theme (module singleton shared by the public AND admin layouts).
 *
 * The admin layout previously had no theme control and never applied the saved
 * preference, so a dark-mode admin (whose public-layout toggle persisted
 * "theme":"dark") was stranded in light mode on every /admin/* page. Both
 * layouts now init from useTheme(): the persisted preference / system
 * preference is applied in both, `dark` class toggles are shared on
 * <html>, and the public toggle flips the admin UI too.
 */
import { ref, watch } from "vue";

import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";

const isDark = ref(false);

function updateDarkClass(): void {
	if (typeof document === "undefined") return;
	document.documentElement.classList.toggle("dark", isDark.value);
}

// Module-level watcher: survives layout transitions (default -> admin). Vue
// scopes watchers created in initTheme (called from onMounted) to that layout,
// stopping them when the layout unmounts while the singleton stays alive.
if (typeof window !== "undefined") {
	watch(
		isDark,
		() => {
			updateDarkClass();
		},
		{ flush: "sync" },
	);
}

/**
 * Apply the persisted / system theme on mount (SSR-safe), then keep
 * localStorage in sync with every toggle. idempotent-per-call.
 */
function initTheme(): void {
	if (typeof window === "undefined") return;
	try {
		const saved = readStoredValue("theme");
		if (saved === "dark") isDark.value = true;
		else if (saved === "light") isDark.value = false;
		else if (window.matchMedia?.("(prefers-color-scheme: dark)").matches) isDark.value = true;
	} catch {
		isDark.value = false;
	}
	updateDarkClass();
}

function toggleTheme(): void {
	isDark.value = !isDark.value;
	// Only an explicit user toggle is persisted; system-derived dark mode must
	// not lock the visitor out of future OS preference changes.
	writeStoredValue("theme", isDark.value ? "dark" : "light");
}

export function useTheme() {
	return { isDark, initTheme, toggleTheme };
}
