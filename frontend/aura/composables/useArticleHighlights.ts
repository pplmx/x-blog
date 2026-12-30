/** Signed-in reader select-to-highlight: persist excerpts and re-render marks; failures are non-fatal. */

import { onMounted, reactive, ref, watch, type Ref } from "vue";

import {
	createReaderHighlight,
	getReaderHighlights,
	type ReaderHighlight,
} from "~~/api/reader/highlights";

const HIGHLIGHT_LIMIT = 300;

export function useArticleHighlights(
	proseEl: Ref<HTMLElement | null>,
	postId: Ref<number | null | undefined>,
	isAuthenticated: Ref<boolean>,
) {
	const selection = reactive({ active: false, x: 0, y: 0, text: "" });
	const note = ref("");
	const error = ref("");
	const saved = ref(false);
	const highlights = ref<ReaderHighlight[]>([]);

	function readSelection() {
		const root = proseEl.value;
		const sel = window.getSelection();
		if (!root || !sel || sel.isCollapsed || sel.rangeCount === 0) {
			selection.active = false;
			return;
		}
		const text = sel.toString().trim();
		const anchor = sel.anchorNode;
		if (!text || !(anchor instanceof Node) || !root.contains(anchor)) {
			selection.active = false;
			return;
		}
		const rect = sel.getRangeAt(0).getBoundingClientRect();
		selection.active = true;
		selection.text = text.slice(0, HIGHLIGHT_LIMIT);
		selection.x = rect.left + rect.width / 2;
		selection.y = rect.top - 44;
	}

	function onMouseUp() {
		if (isAuthenticated.value) readSelection();
	}

	function cancel() {
		selection.active = false;
		note.value = "";
		if (typeof window !== "undefined") window.getSelection()?.removeAllRanges();
	}

	/** Unwrap every rendered highlight mark back to its plain text nodes. */
	function clearRenderedHighlights(root: HTMLElement | null) {
		if (!root) return;
		const parents = new Set<Node>();
		for (const mark of Array.from(root.querySelectorAll("mark[data-highlight]"))) {
			const parent = mark.parentNode;
			if (!parent) continue;
			parents.add(parent);
			while (mark.firstChild) parent.insertBefore(mark.firstChild, mark);
			parent.removeChild(mark);
		}
		for (const parent of parents) parent.normalize();
	}

	/** Wrap the first occurrence of `text` inside a single text node of `root`. */
	function wrapPassage(root: HTMLElement | null, text: string, id: number) {
		if (!root || !text) return false;
		const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
		let node: Node | null;
		while ((node = walker.nextNode())) {
			if (node.parentElement?.closest("mark[data-highlight]")) continue;
			const value = node.nodeValue ?? "";
			const idx = value.indexOf(text);
			if (idx < 0) continue;
			const range = document.createRange();
			range.setStart(node, idx);
			range.setEnd(node, idx + text.length);
			const mark = document.createElement("mark");
			mark.setAttribute("data-highlight", String(id));
			mark.className = "reader-highlight";
			range.surroundContents(mark);
			return true;
		}
		return false;
	}

	function renderIntoArticle(root: HTMLElement | null, items: ReaderHighlight[]) {
		for (const hl of items) {
			// Skip ones already marked (re-render after a save re-runs this).
			if (root?.querySelector(`mark[data-highlight="${hl.id}"]`)) continue;
			wrapPassage(root, hl.text, hl.id);
		}
	}

	async function save() {
		if (!postId.value || !selection.text) return;
		error.value = "";
		saved.value = false;
		// Save is keyed to the post being read when it starts. The await can
		// span an SPA navigation to another /posts/[slug] (the [slug] component
		// is reused, so proseEl/postId now point at the NEW post). The created
		// highlight is persisted server-side under the ORIGINAL post whatever
		// happens, but the client wrap + list prepend below must not run against
		// the new post's DOM/list — re-render the original's loadExisting path
		// instead. Generation guard matches the profile/search/badge seq guards.
		const savePostId = postId.value;
		try {
			const created = await createReaderHighlight(
				savePostId,
				selection.text,
				note.value.trim() || undefined,
			);
			if (postId.value !== savePostId || !isAuthenticated.value) {
				// Navigated away / signed out mid-save: leave the current prose
				// alone; the next loadExisting fetches the active reader's truth.
				cancel();
				return;
			}
			wrapPassage(proseEl.value, selection.text, created.id);
			highlights.value = [created, ...highlights.value.filter((h) => h.id !== created.id)];
			saved.value = true;
			cancel();
		} catch {
			error.value = "failed";
		}
	}

	async function loadExisting() {
		if (!postId.value || !isAuthenticated.value) return;
		// Guard the fetch to the post this call STARTED on: the component
		// instance survives SPA navigation between posts (the prose element is
		// reused), so a slow response resolving after postId flipped would
		// overwrite the NEW post's highlight list with the OLD post's passages
		// and inject stale `<mark>`s into its prose — the same stale-response
		// class `save()` guards above (mirrors).
		const loadPostId = postId.value;
		try {
			// Server-side post_id filter: fetch only this post's passages rather
			// than the reader's whole (possibly >100) highlight list and filtering
			// client-side — the old client filter silently dropped this post's
			// passages that sat on a later page.
			const data = await getReaderHighlights(1, 100, loadPostId);
			if (postId.value !== loadPostId || !isAuthenticated.value) return; // navigated or signed out mid-fetch
			// ?? [] : a non-{items} payload must not set highlights to undefined —
			// the prose watcher reads highlights.value.length (slug.spec's $fetch
			// stub returns a bare object, exercising exactly this path).
			highlights.value = (data?.items ?? []).slice();
			renderIntoArticle(proseEl.value, highlights.value);
		} catch {
			// Non-fatal: reading must never depend on highlight availability.
		}
	}

	// Re-render saved passages when the requested post changes (SPA nav).
	const maybeLoad = () => {
		if (isAuthenticated.value && postId.value) void loadExisting();
	};
	watch(postId, maybeLoad);
	// Auth can arrive async (reader session hydrate) after the post is already
	// loaded — fire when it flips true too. Signing out must remove the
	// previous reader's private marks from the shared prose immediately.
	watch(isAuthenticated, (authed) => {
		if (authed) {
			maybeLoad();
			return;
		}
		highlights.value = [];
		cancel();
		clearRenderedHighlights(proseEl.value);
	});
	// Full page load: postId/auth are already set by the time this composable
	// runs, so neither watcher above ever fires — load once on the client.
	onMounted(maybeLoad);
	// Also re-render once the prose element is available (lazy mount).
	watch(
		[proseEl, () => highlights.value.length],
		([el]) => {
			if (el) renderIntoArticle(el, highlights.value);
		},
		{ flush: "post" },
	);

	return {
		selection,
		note,
		error,
		saved,
		highlights,
		onMouseUp,
		save,
		cancel,
		loadExisting,
	};
}
