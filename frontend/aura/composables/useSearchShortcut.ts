/** Global "/" / ⌘K shortcut to focus the visible header search input; ignores editable targets. */

import { onMounted, onUnmounted } from "vue";

const SEARCH_SELECTOR = "[data-header-search]";

/** True while the event's target is somewhere the reader is typing. */
function isEditableTarget(target: EventTarget | null): boolean {
	if (!(target instanceof HTMLElement)) return false;
	const tag = target.tagName;
	return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

/** Header-search inputs that are actually rendered (not display:none). */
function visibleSearchInputs(): HTMLInputElement[] {
	if (typeof document === "undefined") return [];
	return Array.from(document.querySelectorAll<HTMLInputElement>(SEARCH_SELECTOR)).filter(
		(el) => el.getClientRects().length > 0,
	);
}

/**
 * Handle a "/" shortcut press. Returns true when the event was consumed (a
 * visible header search was focused and the default action swallowed so "/"
 * doesn't leak into the page); false leaves the event untouched.
 */
export function handleGlobalSearchShortcut(event: KeyboardEvent): boolean {
	const slash =
		event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey;
	const commandK =
		event.key.toLowerCase() === "k" &&
		(event.metaKey || event.ctrlKey) &&
		!event.altKey &&
		!event.shiftKey;
	if (!slash && !commandK) return false;
	if (isEditableTarget(event.target)) return false;
	const input = visibleSearchInputs()[0];
	if (!input) return false;
	input.focus();
	event.preventDefault();
	return true;
}

/**
 * Install the window keydown listener for the "/" shortcut. Idempotent: the
 * reader layout remounts (route changes keep it alive, but SPA edge paths can
 * mount twice), and a second install must not double-fire the handler.
 */
export function useSearchShortcut(): void {
	let installed = false;
	onMounted(() => {
		if (installed) return;
		installed = true;
		window.addEventListener("keydown", handleGlobalSearchShortcut);
	});
	onUnmounted(() => {
		installed = false;
		window.removeEventListener("keydown", handleGlobalSearchShortcut);
	});
}
