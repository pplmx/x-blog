<!--
  MarkdownContent.vue

  Renders raw HTML content (as returned by the backend API) into rich, styled
  output with dedicated rendering for:

    - Fenced code blocks (with line numbers + copy button)
    - Mermaid diagrams
    - KaTeX math (inline + display)
    - Images (lazy-loaded + lightbox-ready)
    - All other HTML, sanitised with DOMPurify

  Usage:
    <MarkdownContent :content="post.content" />

  This is the Vue/Nuxt equivalent of the Next.js Markdown.tsx component,
  migrated to idiomatic Vue 3 (Composition API, <script setup>, dynamic `is`
  component dispatch instead of placeholder post-processing).
-->
<script setup lang="ts">
import "katex/dist/katex.min.css";
import {
	type ComponentPublicInstance,
	computed,
	nextTick,
	onBeforeUnmount,
	onMounted,
	ref,
	watch,
} from "vue";
import { escapeHtml, highlightCode, loadHighlighter } from "~~/composables/useCodeHighlight";
import {
	type ImageMetadataMap,
	loadPurify,
	resolveResponsiveImage,
	sanitizeHtml,
	sanitizeUrl,
	useMarkdown,
} from "~~/composables/useMarkdown";

// Image-lightbox wiring: every `<img>` the post body
// renders becomes a click target for MarkdownLightbox, so readers can inspect
// tall diagrams / screenshots / photos at full resolution (a column-width
// image can't be scrutinised on mobile).
import MarkdownLightbox, { type LightboxImage } from "./MarkdownLightbox.vue";

interface MarkdownContentProps {
	/** Raw HTML content string from the backend. */
	content: string;
	/** Base URL for sanitising links (defaults to window.location.hostname on client). */
	baseUrl?: string;
	/** Responsive metadata for local uploaded images, keyed by original URL. */
	imageMetadata?: ImageMetadataMap;
}

const props = withDefaults(defineProps<MarkdownContentProps>(), {
	baseUrl: "",
	imageMetadata: () => ({}),
});

// Re-process whenever content changes.
// HTML segments are ALWAYS sanitized: the regex fallback is active from the
// first synchronous render (SSR + first client paint), and DOMPurify upgrades
// it once loaded. purifyReady forces a recompute after the upgrade so the
// stronger sanitizer applies to what is already on screen.
const rootEl = ref<HTMLElement | null>(null);
const purifyReady = ref(false);
const segments = computed(() => {
	void purifyReady.value;
	const { segments: raw } = useMarkdown(props.content);
	return raw.map((s) => {
		if (s.type === "html") return { ...s, html: sanitizeHtml(s.html) };
		if (s.type === "image") {
			const resolved = resolveResponsiveImage(
				s.src,
				{ width: s.width, height: s.height },
				props.imageMetadata,
			);
			return { ...s, width: resolved.width, height: resolved.height, sources: resolved.sources };
		}
		return s;
	});
});

onMounted(async () => {
	window.addEventListener("scroll", hideNotePreviews, { passive: true });
	window.addEventListener("resize", hideNotePreviews);
	await loadPurify();
	purifyReady.value = true;
	await nextTick();
	injectHeadingAnchors();
	decorateTables();
	void applyHighlighting();
});

// Watch content changes so newly swapped-in code blocks get highlighted too
// (loadHighlighter caches internally, so re-runs just re-tokenise).
//
// A content swap must ALSO reset the per-block mermaid/math "already rendered"
// memo and bump the async-render epoch: the same component instance survives
// SPA navigation between posts (and editor preview edits), and the memoised
// sets keyed by positional segment keys (mermaid-1, math-1, ...) would
// otherwise skip rendering the new content's blocks and leave the previous
// post's diagrams on screen.
watch(
	() => props.content,
	() => {
		contentEpoch += 1;
		hideNotePreviews();
		mermaidObserver?.disconnect();
		pendingMermaid.clear();
		codeObserver?.disconnect();
		pendingCode.clear();
		highlightPromise = null;
		highlighted.value = {};
		renderingKeys.value.clear();
		renderedMermaidKeys.value.clear();
		renderedMathKeys.value.clear();
		void applyHighlighting();
	},
);

// Lazily highlight code segments after mount. `highlightCode` escapes its
// input, so the produced HTML (and the plain-text fallback) is safe for v-html.
const highlighted = ref<Record<string, string>>({});
let highlightPromise: Promise<void> | null = null;
let codeObserver: IntersectionObserver | null = null;
const pendingCode = new Map<string, HTMLElement>();

// Skip both the import and the tokenisation for prose-only posts. Highlight.js
// is a ~400 KB client chunk; a post with no fenced code should not pay for it.
// When code is present, defer the import until a block approaches the viewport
// (the same pattern as Mermaid), so a long article with a code sample far below
// the fold keeps the first paint light.
if (typeof window !== "undefined" && typeof IntersectionObserver !== "undefined") {
	codeObserver = new IntersectionObserver(
		(entries) => {
			for (const entry of entries) {
				if (!entry.isIntersecting) continue;
				const el = entry.target as HTMLElement;
				const key = el.dataset.codeKey;
				if (!key) continue;
				codeObserver?.unobserve(el);
				if (!el.isConnected) continue;
				void ensureHighlighting();
			}
		},
		{ rootMargin: "300px 0px" },
	);
}

function handleCodeRef(el: Element | ComponentPublicInstance | null, key: string): void {
	const node = el instanceof HTMLElement ? el : null;
	if (!node) {
		pendingCode.delete(key);
		return;
	}
	// No layout box (SSR hydration edge, display:none, happy-dom) cannot
	// intersect meaningfully; fall back to eager tokenisation rather than
	// leaving the block permanently unhighlighted.
	observeCodeNode(node, key);
}

async function ensureHighlighting(): Promise<void> {
	if (highlightPromise) return highlightPromise;
	const epoch = contentEpoch;
	highlightPromise = (async () => {
		const h = await loadHighlighter();
		if (epoch !== contentEpoch) return;
		const map: Record<string, string> = {};
		for (const seg of segments.value) {
			if (seg.type === "code") {
				map[seg.key] = highlightCode(h, seg.lang, seg.code);
			}
		}
		highlighted.value = map;
	})();
	return highlightPromise;
}

function observeCodeNode(node: HTMLElement, key: string): void {
	pendingCode.set(key, node);
	if (codeObserver && node.getBoundingClientRect().height > 0) {
		codeObserver.observe(node);
	} else {
		void ensureHighlighting();
	}
}

function applyHighlighting(): void {
	if (!segments.value.some((seg) => seg.type === "code")) {
		highlighted.value = {};
		highlightPromise = null;
		return;
	}
	// With an observer, refs schedule the import on intersection. A content
	// swap can reuse the same keyed DOM node, in which case the ref callback
	// does not run again; re-observe the current nodes after the patch too.
	if (codeObserver) {
		void nextTick(() => {
			for (const node of rootEl.value?.querySelectorAll<HTMLElement>("[data-code-key]") ?? []) {
				const key = node.dataset.codeKey;
				if (key) observeCodeNode(node, key);
			}
		});
		return;
	}
	// Without an observer (old browser/test DOM), load eagerly so the fallback
	// path still works.
	void ensureHighlighting();
}
const renderingKeys = ref<Set<string>>(new Set());

// Mermaid's bundle is ~460 KB gzipped, so don't fetch it for diagrams far
// below the fold: observe containers and render when they approach the
// viewport. Environments without IntersectionObserver keep the eager path.
let mermaidObserver: IntersectionObserver | null = null;
const pendingMermaid = new Map<string, { el: HTMLElement; code: string }>();

function observeMermaid(el: HTMLElement, key: string, code: string): void {
	pendingMermaid.set(key, { el, code });
	// No layout box means this environment cannot deliver a meaningful
	// intersection (SSR hydration edge, display:none, or happy-dom's
	// unimplemented observer). Render eagerly rather than leaving a blank block.
	if (mermaidObserver && el.getBoundingClientRect().height > 0) {
		mermaidObserver.observe(el);
	} else {
		void renderMermaid(code, el, key);
	}
}

function handleMermaidIntersection(entries: IntersectionObserverEntry[]): void {
	for (const entry of entries) {
		if (!entry.isIntersecting) continue;
		const el = entry.target as HTMLElement;
		const key = el.dataset.mermaidKey;
		if (!key) continue;
		const pending = pendingMermaid.get(key);
		mermaidObserver?.unobserve(el);
		if (!pending || !el.isConnected) continue;
		pendingMermaid.delete(key);
		void renderMermaid(pending.code, pending.el, key);
	}
}

// Build the observer during setup, before template refs fire. Creating it in
// onMounted would be too late: every ref callback would already have fallen
// through to the eager render path.
if (typeof window !== "undefined" && typeof IntersectionObserver !== "undefined") {
	mermaidObserver = new IntersectionObserver(handleMermaidIntersection, {
		rootMargin: "200px 0px",
	});
}

// Track which math blocks we've already rendered to avoid double-render on re-render.
const renderedMathKeys = ref<Set<string>>(new Set());

// Track which mermaid blocks we've already rendered to avoid double-render on re-render.
const renderedMermaidKeys = ref<Set<string>>(new Set());

// --- Copy-to-clipboard state (per code block) ---
const copiedStates = ref<Set<string>>(new Set());
const copyFailedKeys = ref<Set<string>>(new Set());
// The 2s copy-flash auto-clears, tracked so unmount cancels them (sweep —
// leaked real timers also break later fake-timer tests).
const copyTimers = new Set<ReturnType<typeof setTimeout>>();
onBeforeUnmount(() => {
	for (const timer of copyTimers) clearTimeout(timer);
	copyTimers.clear();
	mermaidObserver?.disconnect();
	mermaidObserver = null;
	pendingMermaid.clear();
	codeObserver?.disconnect();
	codeObserver = null;
	pendingCode.clear();
	if (typeof window !== "undefined") {
		window.removeEventListener("scroll", hideNotePreviews);
		window.removeEventListener("resize", hideNotePreviews);
	}
});

// Content-generation counter: bumped every time props.content changes. Async
// mermaid/math renders capture it on entry and bail early if a newer content
// swapped in while they were awaiting — otherwise a slow render could paint
// the OLD post's diagram into a DOM element the NEW post reuses (stale
// diagram across SPA navigation).
let contentEpoch = 0;

const { t, locale } = useLang();

// --- Footnote preview ---
// Footnote prose lives at the bottom of long posts; readers on hover or
// keyboard focus get an inline preview without losing their place. The tooltip
// is plain text (the sanitized definition's textContent, backref removed), so
// no second v-html surface is introduced.
interface FootnotePreview {
	label: string;
	text: string;
	top: number;
	left: number;
	width: number;
}
interface GlossaryPreview {
	term: string;
	note: string;
	top: number;
	left: number;
	width: number;
}
const footnotePreview = ref<FootnotePreview | null>(null);
const glossaryPreview = ref<GlossaryPreview | null>(null);

function hideNotePreviews(): void {
	footnotePreview.value = null;
	glossaryPreview.value = null;
}

function tooltipCoords(
	anchor: HTMLElement,
	text: string,
): Pick<FootnotePreview, "top" | "left" | "width"> {
	const rect = anchor.getBoundingClientRect();
	const viewportWidth = typeof window !== "undefined" ? window.innerWidth : 1024;
	const viewportHeight = typeof window !== "undefined" ? window.innerHeight : 768;
	const width = Math.min(320, Math.max(200, viewportWidth - 24));
	const estimatedHeight = Math.min(180, 32 + Math.ceil(text.length / 34) * 18);
	const left = Math.min(
		Math.max(12, rect.left + rect.width / 2 - width / 2),
		Math.max(12, viewportWidth - width - 12),
	);
	const above =
		rect.bottom + estimatedHeight + 12 > viewportHeight && rect.top > estimatedHeight + 12;
	const top = above ? Math.max(12, rect.top - estimatedHeight - 8) : rect.bottom + 8;
	return { top, left, width };
}

function footnoteDefinitionText(label: string): string | null {
	const root = rootEl.value;
	if (!root) return null;
	const definition = Array.from(root.querySelectorAll<HTMLElement>("li[id]")).find(
		(element) => element.id === `fn:${label}`,
	);
	if (!definition) return null;
	const clone = definition.cloneNode(true) as HTMLElement;
	for (const backref of clone.querySelectorAll(".footnote-backref")) backref.remove();
	const text = (clone.textContent ?? "").replace(/\s+/g, " ").trim();
	return text || null;
}

function showFootnotePreview(event: Event): void {
	const target = event.target;
	if (!(target instanceof Element) || !rootEl.value?.contains(target)) return;
	const anchor = target.closest<HTMLAnchorElement>("a.footnote-ref");
	if (!anchor) return;
	const href = anchor.getAttribute("href") ?? "";
	if (!href.startsWith("#fn:")) return;
	const label = anchor.textContent?.trim() || href.slice(4);
	const text = footnoteDefinitionText(label);
	if (!text) {
		hideNotePreviews();
		return;
	}
	glossaryPreview.value = null;
	footnotePreview.value = { label, text, ...tooltipCoords(anchor, text) };
}

function showGlossaryPreview(termEl: HTMLElement): void {
	const term = (termEl.dataset.glossaryTerm ?? termEl.textContent ?? "").trim();
	const note = (termEl.dataset.glossaryNote ?? "").trim();
	if (!term || !note) {
		hideNotePreviews();
		return;
	}
	footnotePreview.value = null;
	glossaryPreview.value = { term, note, ...tooltipCoords(termEl, `${term} ${note}`) };
}

function showNotePreviewFromEvent(event: Event): void {
	const target = event.target;
	if (!(target instanceof Element) || !rootEl.value?.contains(target)) return;
	const footnote = target.closest<HTMLAnchorElement>("a.footnote-ref");
	if (footnote) {
		showFootnotePreview(event);
		return;
	}
	const term = target.closest<HTMLElement>(".glossary-term");
	if (term) showGlossaryPreview(term);
}

function handleFootnoteMouseOver(event: MouseEvent): void {
	showNotePreviewFromEvent(event);
}

function handleFootnoteMouseOut(event: MouseEvent): void {
	const target = event.target;
	if (target instanceof Element && target.closest("a.footnote-ref, .glossary-term")) {
		hideNotePreviews();
	}
}

function handleFootnoteFocusIn(event: FocusEvent): void {
	showNotePreviewFromEvent(event);
}

function handleFootnoteFocusOut(event: FocusEvent): void {
	const target = event.target;
	if (target instanceof Element && target.closest("a.footnote-ref, .glossary-term")) {
		hideNotePreviews();
	}
}

function handleFootnoteClick(event: MouseEvent): void {
	const target = event.target;
	if (!(target instanceof Element)) return;
	if (target.closest("a.footnote-ref")) {
		hideNotePreviews();
		return;
	}
	const term = target.closest<HTMLElement>(".glossary-term");
	if (term) showGlossaryPreview(term);
}

// --- Heading permalinks ---
// Headings carry ids from the markdown pipeline but no visible way to copy a
// section link. The anchors are injected into the rendered DOM (rather than
// produced by the renderer) so the heading's text content — and therefore
// useToc's id derivation from that text — stays exactly as before.
function injectHeadingAnchors(): void {
	const root = rootEl.value;
	if (!root) return;
	const label = t("components.markdown.permalink");
	const headings = root.querySelectorAll<HTMLElement>(
		"h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]",
	);
	for (const heading of headings) {
		if (!heading.id) continue;
		// A heading is not focusable by default, so following a permalink (or a
		// TOC link) scrolls the viewport while leaving focus on the link that was
		// clicked. tabindex="-1" makes the native fragment navigation hand focus
		// to the section without adding every heading to the tab order.
		if (!heading.hasAttribute("tabindex")) heading.setAttribute("tabindex", "-1");
		const existing = heading.querySelector<HTMLAnchorElement>(":scope > .heading-anchor");
		if (existing) {
			// Locale switches re-run this without replacing the v-html DOM.
			existing.setAttribute("aria-label", label);
			continue;
		}
		const link = document.createElement("a");
		link.className = "heading-anchor";
		link.href = `#${heading.id}`;
		link.setAttribute("aria-label", label);
		heading.appendChild(link);
	}
}

// A wide table scrolls inside `.md-table-scroll`, and a scroll container that
// cannot take focus is unreachable for keyboard users: expose it as a labelled
// region so tab moves into it and arrow keys scroll the columns.
function decorateTables(): void {
	const root = rootEl.value;
	if (!root) return;
	const label = t("components.markdown.tableRegion");
	for (const region of root.querySelectorAll<HTMLElement>(".md-table-scroll")) {
		region.setAttribute("tabindex", "0");
		region.setAttribute("role", "region");
		region.setAttribute("aria-label", label);
	}
}

// Re-inject after any render that replaces the v-html segments (content swap,
// sanitizer upgrade) and refresh the labels when the locale changes.
// `flush: "post"` runs after Vue has patched the DOM.
watch(
	[segments, locale],
	() => {
		injectHeadingAnchors();
		decorateTables();
	},
	{ flush: "post" },
);

// --- Image lightbox ---
// All image segments become the lightbox's image set (order = in-post order),
// keyed so a click on a specific <img> opens the viewer at that index. Srcs
// reuse the same sanitizeUrl the inline <img> uses — a dangerous src opens
// nowhere, matching the inline rendering.
const images = computed<Array<LightboxImage & { key: string }>>(() =>
	segments.value
		.filter((s) => s.type === "image")
		.map((s) => ({ key: s.key, src: sanitizeUrl(s.src), alt: s.alt ?? "" }))
		// A src sanitizeUrl kills (javascript:/data:/empty → "#") can never
		// load, so it must not occupy a viewer slot or open anything — the
		// inline <img> keeps the existing broken-image rendering, but clicks on
		// it are no-ops. mailto:/tel: pass sanitizeUrl but are no more loadable
		// as images; only http(s) or relative srcs are valid image targets.
		.filter((im) => im.src !== "#" && !/^(?!https?:)[a-z][a-z0-9+.-]*:/i.test(im.src)),
);
const lightboxIndex = ref<number | null>(null);
function openLightbox(segKey: string): void {
	const i = images.value.findIndex((im) => im.key === segKey);
	if (i >= 0) lightboxIndex.value = i;
}

// A rejected navigator.clipboard (insecure context, permission denied) used to
// be silently swallowed — the Copy button just did nothing. Fall back to a
// hidden textarea + execCommand (same pattern as ShareButtons), and only if
// THAT fails surface a transient "Copy failed" on the button + an alert.
function fallbackCopy(code: string, trigger: HTMLButtonElement | null): boolean {
	const ta = document.createElement("textarea");
	try {
		ta.value = code;
		ta.style.position = "fixed";
		ta.style.opacity = "0";
		document.body.appendChild(ta);
		ta.focus();
		ta.select();
		return document.execCommand("copy");
	} finally {
		// Never leak the hidden (tabbable!) textarea into the DOM, and never
		// strand the keyboard user's focus in limbo — return it to the button.
		if (ta.parentNode === document.body) document.body.removeChild(ta);
		trigger?.focus({ preventScroll: true });
	}
}

async function copyCode(code: string, key: string, trigger: HTMLButtonElement | null) {
	let ok = false;
	try {
		await navigator.clipboard.writeText(code);
		ok = true;
	} catch {
		ok = fallbackCopy(code, trigger);
	}
	if (!ok) {
		copyFailedKeys.value.add(key);
		const t1 = setTimeout(() => {
			copyTimers.delete(t1);
			copyFailedKeys.value.delete(key);
		}, 2000);
		copyTimers.add(t1);
		return;
	}
	copyFailedKeys.value.delete(key);
	copiedStates.value.add(key);
	const t2 = setTimeout(() => {
		copyTimers.delete(t2);
		copiedStates.value.delete(key);
	}, 2000);
	copyTimers.add(t2);
}

// --- Mermaid rendering ---
let mermaidInstance: any = null;

async function initMermaid() {
	if (mermaidInstance) return mermaidInstance;
	try {
		const { default: mermaid } = await import("mermaid");
		mermaidInstance = mermaid;
		mermaidInstance.initialize({
			startOnLoad: false,
			theme: document?.documentElement?.classList?.contains("dark") ? "dark" : "default",
			// "strict" disables HTML labels and click handlers in diagrams —
			// "loose" would let attacker-controlled diagram labels execute
			// script via innerHTML.
			securityLevel: "strict",
		});
	} catch {
		mermaidInstance = null;
	}
	return mermaidInstance;
}

function mermaidErrorHtml(code: string): string {
	return `<pre class="p-4 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded text-red-600 dark:text-red-400 text-sm">${escapeHtml(code)}</pre>`;
}

async function renderMermaid(code: string, el: HTMLElement | null, segKey: string) {
	if (!el || renderingKeys.value.has(segKey) || renderedMermaidKeys.value.has(segKey)) return;
	renderingKeys.value.add(segKey);
	const epoch = contentEpoch;
	const m = await initMermaid();
	// The awaited init can outlive a content swap (SPA navigation or an edit
	// in the editor preview): don't paint a block that no longer belongs to
	// the current content into a reused element.
	if (epoch !== contentEpoch) {
		renderingKeys.value.delete(segKey);
		return;
	}
	if (!m) {
		el.innerHTML = mermaidErrorHtml(code);
		return;
	}
	try {
		const id = `mermaid-${Math.random().toString(36).slice(2)}`;
		const { svg } = await m.render(id, code, el);
		if (epoch !== contentEpoch) return;
		el.innerHTML = svg || "";
		renderedMermaidKeys.value.add(segKey);
	} catch {
		if (epoch !== contentEpoch) return;
		el.innerHTML = mermaidErrorHtml(code);
	} finally {
		// Only a current-epoch render may release the in-flight guard: a stale
		// render's epoch always differs, and deleting the marker here would
		// unblock a NEWER render of the same segment key that is mid-flight
		// (it owns the guard now).
		if (epoch === contentEpoch) renderingKeys.value.delete(segKey);
	}
}

/**
 * Template ref callback for mermaid containers. The inline `(el) => ...` form
 * in the template cannot name the DOM global `HTMLElement` (template expressions
 * resolve against the component instance scope), so narrow here in script
 * context where the DOM lib types are in scope.
 */
function handleMermaidRef(el: Element | ComponentPublicInstance | null, code: string, key: string) {
	if (el instanceof HTMLElement) observeMermaid(el, key, code);
}

// --- KaTeX rendering ---
function renderKatex(
	formula: string,
	el: HTMLElement | null,
	displayMode: boolean,
	segKey: string,
) {
	if (!el || renderedMathKeys.value.has(segKey)) return;
	renderedMathKeys.value.add(segKey);
	const epoch = contentEpoch;
	// Lazy-load KaTeX
	import("katex")
		.then(({ default: katex }) => {
			// Same stale-swap guard as mermaid: a content change mid-import must
			// not paint the old post's formula into a reused element.
			if (!el.isConnected || epoch !== contentEpoch) return;
			try {
				const html = katex.renderToString(formula, {
					displayMode,
					throwOnError: false,
					// trust:false blocks dangerous URL protocols in \href/\url
					// (e.g. javascript:), preventing XSS via math formulas.
					trust: false,
				});
				el.innerHTML = html;
			} catch {
				el.innerHTML = `<span class="text-red-500">${t("components.markdown.katexError")}</span>`;
			}
		})
		.catch(() => {
			if (epoch !== contentEpoch) return;
			// KaTeX not available — render formula as plain text so content isn't lost.
			el.textContent = formula;
		});
}

// --- Line numbers for code blocks --
function lineNumbers(code: string): number[] {
	return Array.from({ length: code.split("\n").length }, (_, i) => i + 1);
}
</script>

<template>
	<div
		ref="rootEl"
		class="prose dark:prose-invert max-w-none markdown-content"
		@mouseover="handleFootnoteMouseOver"
		@mouseout="handleFootnoteMouseOut"
		@focusin="handleFootnoteFocusIn"
		@focusout="handleFootnoteFocusOut"
		@click="handleFootnoteClick"
		@keydown.escape="hideNotePreviews"
	>
		<template v-for="seg in segments" :key="seg.key">
			<!-- Plain HTML (sanitised) -->
			<div v-if="seg.type === 'html'" v-html="seg.html" class="contents" />

			<!-- Code block with line numbers + copy button -->
			<div
				v-else-if="seg.type === 'code'"
				class="relative group my-4 rounded-lg overflow-hidden border border-gray-200 dark:border-gray-800"
				:data-code-key="seg.key"
				:ref="(el) => handleCodeRef(el, seg.key)"
			>
				<!-- The header bar (language + Copy button) and the line-number gutter
             are editor chrome, not article content: no-print so the print/PDF
             route emits only the code itself (main.css @media print hides
             header/footer/nav/.no-print). -->
				<div
					class="no-print flex items-center justify-between px-4 py-2.5 bg-gray-800 dark:bg-gray-950 text-gray-300 text-sm border-b border-gray-700"
				>
					<div class="flex items-center gap-2">
						<Icon icon="lucide:file-code" class="w-4 h-4 opacity-60" />
						<span class="font-mono font-medium">{{ seg.lang }}</span>
					</div>
					<button
						@click="copyCode(seg.code, seg.key, $event.currentTarget as HTMLButtonElement)"
						:data-copied="copiedStates.has(seg.key)"
						:data-copied-error="copyFailedKeys.has(seg.key)"
						:title="
							copyFailedKeys.has(seg.key)
								? t('components.markdown.copyFailed')
								: t('components.markdown.copyCode')
						"
						class="flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs transition-all duration-200"
						:class="
							copyFailedKeys.has(seg.key)
								? 'text-red-400 hover:bg-gray-700 hover:text-red-300'
								: 'text-gray-300 hover:bg-gray-700 hover:text-white'
						"
					>
						<span v-if="copyFailedKeys.has(seg.key)" role="alert" class="sr-only">{{
							t("components.markdown.copyFailed")
						}}</span>
						<Icon icon="lucide:copy" class="w-3.5 h-3.5" v-if="!copiedStates.has(seg.key)" />
						<Icon icon="lucide:check" class="w-3.5 h-3.5" v-else />
						<span>{{
							copiedStates.has(seg.key)
								? t("components.markdown.copied")
								: copyFailedKeys.has(seg.key)
									? t("components.markdown.copyFailed")
									: t("components.markdown.copy")
						}}</span>
					</button>
				</div>
				<div class="flex bg-[#1a1b26]">
					<!-- Line numbers -->
					<div
						class="no-print py-4 pr-4 pl-4 text-right select-none text-gray-500 text-xs font-mono leading-6 border-r border-gray-700/50"
						aria-hidden="true"
					>
						<div v-for="n in lineNumbers(seg.code)" :key="`ln-${n}`">{{ n }}</div>
					</div>
					<!-- Code -->
					<div class="flex-1 overflow-x-auto">
						<pre
							class="m-0 p-4 pl-6 text-sm leading-6 font-mono text-gray-200 whitespace-pre-wrap break-words"
						><code :data-lang="seg.lang" v-html="highlighted[seg.key] ?? escapeHtml(seg.code)"></code></pre>
					</div>
				</div>
			</div>

			<!-- Mermaid diagram. [&>svg]:ml-auto, NOT justify-center: a diagram wider
           than the viewport must leave its left edge reachable. With
           justify-center + overflow-x-auto the overhang splits to both sides
           and scrollLeft can't go negative, so the start of a wide diagram is
           permanently cut off on mobile (flex-overflow clip trap); the ml-auto
           margin centers fitting diagrams yet collapses to a reachable left
           edge once the child overflows. The SVG is injected via innerHTML,
           hence the arbitrary variant targeting the child. -->
			<div
				v-else-if="seg.type === 'mermaid'"
				class="my-4 p-4 bg-gray-50 dark:bg-gray-800/50 rounded-lg overflow-x-auto flex [&>svg]:ml-auto"
				:data-mermaid-key="seg.key"
				:ref="(el) => handleMermaidRef(el, seg.code, seg.key)"
			/>

			<!-- Math (inline or display) -->
			<component
				v-else-if="seg.type === 'math'"
				:is="'span'"
				:class="seg.displayMode ? 'block my-4 text-center' : 'inline'"
				:data-math-key="seg.key"
				:ref="
					(el: HTMLElement | null) => {
						if (el) renderKatex(seg.formula, el, seg.displayMode, seg.key);
					}
				"
			/>

			<!-- Image: preserve the natural aspect ratio (no fixed h-64 crop frame).
           The img now wraps in a lightbox trigger: clicking
           opens MarkdownLightbox at full resolution; cursor-zoom-in is
           truthful again because the viewer actually exists. :deep(img) styles
           supply sizing/margins; a missing alt is decorative (alt="") per
           WCAG. The bg class masks the brief unpainted flash; markdown
           segments carry no width/height, so the image cannot reserve its box
           in advance — a small scroll-position shift on lazy load is the
           accepted cost of showing tall images whole rather than cropping
           them. -->
			<button
				v-else-if="seg.type === 'image'"
				type="button"
				class="block w-full cursor-zoom-in rounded-xl bg-transparent p-0 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2"
				:aria-label="
					seg.alt
						? `${seg.alt} · ${t('components.markdown.lightboxOpen')}`
						: t('components.markdown.lightboxOpen')
				"
				data-testid="markdown-image-trigger"
				@click="openLightbox(seg.key)"
			>
				<picture v-if="seg.sources.length" class="block">
					<source
						v-for="source in seg.sources"
						:key="source.type"
						:type="source.type"
						:srcset="source.srcset"
						:sizes="source.sizes"
					/>
					<img
						:src="sanitizeUrl(seg.src)"
						:alt="seg.alt ?? ''"
						:width="seg.width"
						:height="seg.height"
						class="bg-gray-100 dark:bg-gray-800"
						loading="lazy"
						decoding="async"
						referrerpolicy="no-referrer"
					/>
				</picture>
				<img
					v-else
					:src="sanitizeUrl(seg.src)"
					:alt="seg.alt ?? ''"
					:width="seg.width"
					:height="seg.height"
					class="bg-gray-100 dark:bg-gray-800"
					loading="lazy"
					decoding="async"
					referrerpolicy="no-referrer"
				/>
			</button>

			<!-- Unknown segment type — render nothing -->
			<template v-else />
		</template>
	</div>

	<MarkdownLightbox :images="images" v-model:index="lightboxIndex" />

	<div
		v-if="footnotePreview"
		data-testid="footnote-preview"
		role="tooltip"
		:aria-label="t('components.markdown.footnotePreview')"
		class="no-print pointer-events-none fixed z-50 rounded-xl border border-gray-200 bg-white px-3 py-2 text-xs leading-relaxed text-gray-700 shadow-lg dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
		:style="{
			top: `${footnotePreview.top}px`,
			left: `${footnotePreview.left}px`,
			width: `${footnotePreview.width}px`,
		}"
	>
		<span class="mr-1 font-semibold text-gray-900 dark:text-gray-100"
			>[{{ footnotePreview.label }}]</span
		>{{ footnotePreview.text }}
	</div>

	<div
		v-if="glossaryPreview"
		data-testid="glossary-preview"
		role="tooltip"
		:aria-label="t('components.markdown.glossaryPreview')"
		class="no-print pointer-events-none fixed z-50 rounded-xl border border-gray-200 bg-white px-3 py-2 text-xs leading-relaxed text-gray-700 shadow-lg dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
		:style="{
			top: `${glossaryPreview.top}px`,
			left: `${glossaryPreview.left}px`,
			width: `${glossaryPreview.width}px`,
		}"
	>
		<span class="block font-semibold text-gray-900 dark:text-gray-100">{{
			glossaryPreview.term
		}}</span>
		<span class="mt-1 block">{{ glossaryPreview.note }}</span>
	</div>
</template>

<style scoped>
@reference "../assets/css/main.css";
.markdown-content {
	@apply text-gray-800 dark:text-gray-200;
	/* Reading density: the body font/leading are em-based so
     the post page can scale them with a `--reader-density` factor (a control
     the reader persists locally). Defaults to the long-standing 1.0625rem/1.75
     line-height unless the wrapper sets the variable — a no-op everywhere else
     (print, preview, search snippets). Headings stay rem-based so hierarchy
     survives scaling. */
	font-size: calc(1.0625rem * var(--reader-density, 1));
	line-height: calc(1.75 * var(--reader-density, 1) * var(--reader-leading, 1));
}

.markdown-content :deep(p) {
	@apply my-5 leading-7;
}

.markdown-content :deep(h1) {
	@apply text-3xl sm:text-4xl font-bold mt-10 mb-5 text-gray-900 dark:text-gray-100 leading-tight;
}

.markdown-content :deep(h2) {
	@apply text-2xl font-bold mt-10 mb-4 text-gray-900 dark:text-gray-100 leading-tight pb-2 border-b border-gray-100 dark:border-gray-800;
}

.markdown-content :deep(h3) {
	@apply text-xl font-bold mt-8 mb-3 text-gray-900 dark:text-gray-100 leading-tight;
}

.markdown-content :deep(h4) {
	@apply text-lg font-semibold mt-6 mb-2 text-gray-900 dark:text-gray-100;
}

.markdown-content :deep(h1[id]),
.markdown-content :deep(h2[id]),
.markdown-content :deep(h3[id]) {
	@apply scroll-mt-24;
}

/* Permalink anchor appended to each heading: invisible until the heading is
   hovered or the anchor itself is keyboard-focused, so headings still read
   cleanly while deep links stay one click away. */
.markdown-content :deep(.heading-anchor) {
	@apply ml-2 align-middle text-[0.6em] font-normal text-gray-300 no-underline opacity-0 transition-opacity dark:text-gray-600;
}

/* The glyph is CSS-generated so the heading's own text (and anything copied
   from it, including the TOC) stays free of the "#" suffix. */
.markdown-content :deep(.heading-anchor)::before {
	content: "#";
}

.markdown-content :deep(h1:hover .heading-anchor),
.markdown-content :deep(h2:hover .heading-anchor),
.markdown-content :deep(h3:hover .heading-anchor),
.markdown-content :deep(h4:hover .heading-anchor),
.markdown-content :deep(h5:hover .heading-anchor),
.markdown-content :deep(h6:hover .heading-anchor),
.markdown-content :deep(.heading-anchor:focus-visible) {
	@apply text-blue-500 opacity-100 dark:text-blue-400;
}

/* Touch devices have no hover, so the anchor would be permanently invisible
   and unusable there — show it faintly instead. */
@media (hover: none) {
	.markdown-content :deep(.heading-anchor) {
		@apply opacity-40;
	}
}

@media print {
	.markdown-content :deep(.heading-anchor) {
		display: none;
	}
}

.markdown-content :deep(a) {
	@apply text-blue-600 dark:text-blue-400 hover:text-blue-700 dark:hover:text-blue-300 underline underline-offset-2 decoration-blue-300 dark:decoration-blue-700 decoration-1 hover:decoration-2 transition-all;
}

.markdown-content :deep(strong) {
	@apply font-semibold text-gray-900 dark:text-gray-100;
}

.markdown-content :deep(blockquote) {
	@apply border-l-[3px] border-blue-400 dark:border-blue-600 pl-5 pr-2 py-2 my-6 text-gray-600 dark:text-gray-400 italic leading-relaxed bg-blue-50/50 dark:bg-blue-950/30 rounded-r-xl;
}

.markdown-content :deep(ul) {
	@apply my-5 pl-6 space-y-1.5;
}

.markdown-content :deep(ol) {
	@apply my-5 pl-6 space-y-1.5;
}

.markdown-content :deep(li) {
	@apply leading-relaxed;
}

.markdown-content :deep(li::marker) {
	@apply text-blue-500;
}

/* Inline footnotes: the reference sup stays small and
   unobtrusive in the prose, and the definition list renders as a compact
   citation block separated from the body by the leading rule. The backref
   ("↩") is subtle and keeps the default link color for discoverability. */
.markdown-content :deep(.footnote-ref) {
	@apply font-medium no-underline scroll-mt-24;
}

/* Glossary/translation notes: dotted cue signals an inline explanation without
   turning the term into a link; focus-visible matches the reader's keyboard. */
.markdown-content :deep(.glossary-term) {
	@apply underline decoration-dotted decoration-1 underline-offset-4 decoration-blue-400 dark:decoration-blue-500 cursor-help rounded-sm;
}

.markdown-content :deep(.glossary-term:focus-visible) {
	@apply outline-none ring-2 ring-blue-500/50 ring-offset-1 dark:ring-offset-gray-900;
}

.markdown-content :deep(.footnotes) {
	@apply mt-4 text-sm text-gray-600 dark:text-gray-400;
}

.markdown-content :deep(.footnotes hr) {
	@apply my-4 border-gray-200 dark:border-gray-800 w-24 border-t-2;
}

.markdown-content :deep(.footnotes ol) {
	@apply my-0 pl-6 space-y-1.5 list-decimal;
}

.markdown-content :deep(.footnotes li) {
	@apply leading-relaxed;
}

.markdown-content :deep(.footnotes .footnote-backref) {
	@apply no-underline ml-1;
}

.markdown-content :deep(pre) {
	@apply text-sm leading-6 font-mono text-gray-200 bg-gray-900 dark:bg-gray-950 rounded-xl overflow-x-auto;
}

.markdown-content :deep(code):not(pre code) {
	@apply px-1.5 py-0.5 rounded-md bg-gray-100 dark:bg-gray-800 text-gray-800 dark:text-gray-200 text-sm font-mono;
}

.markdown-content :deep(pre code) {
	@apply text-sm leading-6;
}

/* The highlight.js token theme (Tokyo Night) now lives in the shared global
   assets/css/code-theme.pcss so post and comment code surfaces render alike
   . Only the code-surface base styles stay here. */

.markdown-content :deep(img) {
	@apply rounded-xl my-8 mx-auto max-w-full h-auto shadow-md;
}

.markdown-content :deep(picture) {
	@apply block;
}

.markdown-content :deep(hr) {
	@apply my-10 border-gray-200 dark:border-gray-800;
}

.markdown-content :deep(table) {
	@apply w-full my-0 border-collapse;
}

.markdown-content :deep(th) {
	@apply px-4 py-3 bg-gray-50 dark:bg-gray-800 text-left text-sm font-semibold text-gray-700 dark:text-gray-300 border-b border-gray-200 dark:border-gray-700;
}

.markdown-content :deep(td) {
	@apply px-4 py-3 text-sm border-b border-gray-100 dark:border-gray-800;
}

.markdown-content :deep(tr:last-child td) {
	@apply border-b-0;
}

.markdown-content :deep(tr:hover td) {
	@apply bg-gray-50 dark:bg-gray-800/50;
}

.markdown-content :deep(kbd) {
	@apply px-1.5 py-0.5 rounded bg-gray-100 dark:bg-gray-800 text-xs font-mono border border-gray-200 dark:border-gray-700;
}

.markdown-content :deep(.math) {
	@apply my-6 overflow-x-auto;
}
</style>

<style src="../assets/css/code-theme.pcss" global></style>
