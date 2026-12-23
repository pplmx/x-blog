import { getCurrentScope, nextTick, onScopeDispose, ref } from "vue";

/**
 * Article TOC chrome: reading progress, desktop/mobile scroll-spy state, the
 * mobile sheet's focus trap + body-scroll lock, and heading anchor scrolling.
 *
 * Kept out of the post page so the page only wires its scroll listener and
 * per-post lifecycle; every timer/observer/body lock is released on scope
 * dispose.
 */
export function usePostTocChrome() {
	const scrollProgress = ref(0);
	const activeTocId = ref("");
	// Mobile/tablet TOC: the sticky sidebar is xl+ only, so below that width a
	// floating trigger opens a slide-up sheet with the same outline.
	const tocOpen = ref(false);
	const tocFabVisible = ref(false);
	const tocFabEl = ref<HTMLButtonElement | null>(null);
	const tocSheetEl = ref<HTMLElement | null>(null);
	const TOC_FAB_SCROLL_PX = 160;

	let tocObserver: IntersectionObserver | null = null;
	let tocSettleTimer: ReturnType<typeof setTimeout> | null = null;

	function updateScroll(scrolled: number, maxScroll: number) {
		scrollProgress.value = maxScroll > 0 ? (scrolled / maxScroll) * 100 : 0;
		// Reveal the mobile TOC trigger once the reader scrolls past the header.
		tocFabVisible.value = scrolled > TOC_FAB_SCROLL_PX;
	}

	function openToc() {
		tocOpen.value = true;
		// Lock the article behind the sheet so it neither scrolls nor jumps while
		// the reader picks a section (restored in closeToc / on scope dispose).
		document.body.style.overflow = "hidden";
		nextTick(() => tocSheetEl.value?.focus());
	}

	function closeToc(restoreFocus = true) {
		if (!tocOpen.value) return;
		tocOpen.value = false;
		document.body.style.overflow = "";
		// Return focus to the trigger so keyboard users resume where they left off.
		if (restoreFocus) tocFabEl.value?.focus();
	}

	// Keep Tab inside the sheet (aria-modal dialog): wrap between the first and
	// last focusable inside the panel.
	function onSheetKeydown(event: KeyboardEvent) {
		if (event.key !== "Tab") return;
		const panel = tocSheetEl.value;
		if (!panel) return;
		const focusables = panel.querySelectorAll<HTMLElement>(
			'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
		);
		const first = focusables[0];
		const last = focusables[focusables.length - 1];
		if (!first || !last) return;
		const active = document.activeElement;
		const atRoot = active === panel;
		if (event.shiftKey && (atRoot || active === first)) {
			event.preventDefault();
			last.focus();
		} else if (!event.shiftKey && (atRoot || active === last)) {
			event.preventDefault();
			first.focus();
		}
	}

	function setupTocObserver() {
		tocObserver?.disconnect();
		if (tocSettleTimer) {
			clearTimeout(tocSettleTimer);
			tocSettleTimer = null;
		}
		activeTocId.value = "";
		tocObserver = new IntersectionObserver(
			(entries) => {
				for (const entry of entries) {
					if (entry.isIntersecting) {
						activeTocId.value = entry.target.id;
						break;
					}
				}
			},
			{ rootMargin: "-80px 0px -60% 0px" },
		);
		// Headings render with the content; a short settle lets the new post's
		// article fully replace the previous one before we query for them.
		tocSettleTimer = setTimeout(() => {
			tocSettleTimer = null;
			if (!tocObserver) return;
			document.querySelectorAll("h1[id], h2[id], h3[id]").forEach((el) => {
				tocObserver?.observe(el);
			});
		}, 500);
	}

	// Mount-time heading deep link: #section-id must scroll to that section
	// instead of leaving the reader at the top with a dead hash.
	function scrollToHeadingHash(): void {
		if (typeof window === "undefined") return;
		const id = window.location.hash.slice(1);
		if (!id || id.startsWith("comment-")) return;
		requestAnimationFrame(() => {
			const el = document.getElementById(id);
			if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
		});
	}

	function focusHeading(id: string): void {
		const el = document.getElementById(id);
		if (!el) return;
		if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
		el.focus({ preventScroll: true });
	}

	function scrollToHeading(event: MouseEvent): boolean {
		if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
			return false;
		}
		event.preventDefault();
		const href = (event.currentTarget as HTMLAnchorElement)?.getAttribute("href");
		if (!href?.startsWith("#")) return false;
		const id = href.slice(1);
		const el = document.getElementById(id);
		if (!el) return false;
		el.scrollIntoView({ behavior: "smooth", block: "start" });
		history.replaceState(null, "", `#${id}`);
		focusHeading(id);
		return true;
	}

	// Tapping a section in the mobile sheet scrolls to it then dismisses the
	// sheet. Focus moves to the chosen heading rather than back to the trigger.
	function handleSheetTocSelect(event: MouseEvent) {
		const focused = scrollToHeading(event);
		closeToc(!focused);
	}

	if (getCurrentScope()) {
		onScopeDispose(() => {
			tocObserver?.disconnect();
			tocObserver = null;
			if (tocSettleTimer) {
				clearTimeout(tocSettleTimer);
				tocSettleTimer = null;
			}
			if (typeof document !== "undefined") document.body.style.overflow = "";
		});
	}

	return {
		scrollProgress,
		activeTocId,
		tocOpen,
		tocFabVisible,
		tocFabEl,
		tocSheetEl,
		updateScroll,
		openToc,
		closeToc,
		onSheetKeydown,
		setupTocObserver,
		scrollToHeadingHash,
		scrollToHeading,
		handleSheetTocSelect,
	};
}
