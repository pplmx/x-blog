import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";

import { nextFocusable } from "~~/utils/focusRing";

const ROVING_KEYS = ["ArrowDown", "ArrowUp", "Home", "End"];

export interface DropdownMenuOptions {
	/** Index of the menuitem to focus on open (default 0; negative → first). */
	initialFocusIndex?: () => number;
}

/**
 * Shared ARIA menu dropdown behavior (LanguageSwitcher / ReaderMenu):
 * open/close state, outside-click and Escape dismissal, focus returned to the
 * trigger on close, Tab hand-off past the leave-transition subtree, and
 * ArrowUp/Down/Home/End roving between `[role="menuitem"]` children.
 */
export function useDropdownMenu(options: DropdownMenuOptions = {}) {
	const open = ref(false);
	const root = ref<HTMLElement | null>(null);
	const trigger = ref<HTMLButtonElement | null>(null);

	const menuItems = () =>
		Array.from(root.value?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []);

	// Closing removes the focused menuitem from the DOM — return focus to the
	// trigger so a keyboard/SR user keeps their place in the nav instead of
	// landing on <body>.
	function closeMenu() {
		open.value = false;
		trigger.value?.focus({ preventScroll: true });
	}

	function toggle() {
		if (open.value) {
			closeMenu();
			return;
		}
		open.value = true;
		nextTick(() => {
			const items = menuItems();
			const index = Math.max(0, options.initialFocusIndex?.() ?? 0);
			(items[index] ?? items[0])?.focus({ preventScroll: true });
		});
	}

	function onDocPointer(e: Event) {
		if (root.value && !root.value.contains(e.target as Node)) open.value = false;
	}

	function onKeydown(e: KeyboardEvent) {
		if (e.key === "Escape") {
			if (open.value) closeMenu();
			return;
		}
		if (!open.value) return;
		// Tab leaves the menu and closes it, but hand focus off explicitly to
		// the next control after the trigger: while the popover is still in the
		// DOM for its leave transition, native Tab would re-target one of its
		// menuitems and drop focus to <body> when it unmounts.
		if (e.key === "Tab") {
			e.preventDefault();
			open.value = false;
			const popover = root.value?.querySelector<HTMLElement>('[role="menu"]') ?? null;
			nextTick(() => {
				nextFocusable(trigger.value, { exclude: popover, shift: e.shiftKey })?.focus({
					preventScroll: true,
				});
			});
			return;
		}
		if (!ROVING_KEYS.includes(e.key)) return;
		const items = menuItems();
		if (items.length === 0) return;
		e.preventDefault();
		const active = document.activeElement as HTMLElement | null;
		const idx = active ? items.indexOf(active) : -1;
		let next: number;
		if (e.key === "Home") next = 0;
		else if (e.key === "End") next = items.length - 1;
		else if (e.key === "ArrowDown") next = idx < 0 ? 0 : (idx + 1) % items.length;
		else next = idx <= 0 ? items.length - 1 : idx - 1;
		items[next]?.focus();
	}

	onMounted(() => {
		document.addEventListener("click", onDocPointer);
		document.addEventListener("keydown", onKeydown);
	});
	onBeforeUnmount(() => {
		document.removeEventListener("click", onDocPointer);
		document.removeEventListener("keydown", onKeydown);
	});

	return { open, root, trigger, toggle, closeMenu };
}
