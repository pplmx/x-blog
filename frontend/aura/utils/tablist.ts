/**
 * Roving ARIA tablist keyboard navigation.
 *
 * Scoped to the tablist that received the event via `currentTarget` (never a
 * document-wide query, which would capture other mounted tablists and
 * teleport focus). ArrowLeft/Right wrap; Home/End jump to the ends. Focus and
 * activation both follow the roving selection.
 */
export function onTablistKeydown(event: KeyboardEvent): void {
	const tablist = event.currentTarget instanceof Element ? event.currentTarget : null;
	const tabs = tablist
		? Array.from(tablist.querySelectorAll<HTMLButtonElement>('[role="tab"]'))
		: [];
	if (tabs.length === 0) return;
	const current = tabs.findIndex((tab) => tab.getAttribute("aria-selected") === "true");
	const next =
		event.key === "Home"
			? 0
			: event.key === "End"
				? tabs.length - 1
				: event.key === "ArrowRight"
					? (current + 1) % tabs.length
					: event.key === "ArrowLeft"
						? (current - 1 + tabs.length) % tabs.length
						: null;
	if (next === null) return;
	event.preventDefault();
	tabs[next]?.click();
	tabs[next]?.focus();
}
