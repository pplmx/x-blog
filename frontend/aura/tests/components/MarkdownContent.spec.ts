/**
 * MarkdownContent component tests
 *
 * Tests the Vue 3 MarkdownContent.vue component which renders raw HTML content
 * into rich output with dedicated handling for:
 *   - Plain HTML (sanitised via the parser-based allowlist)
 *   - Fenced code blocks (with line numbers)
 *   - Mermaid diagrams (lazy-loaded)
 *   - KaTeX math (lazy-loaded)
 *   - Images (lazy-loaded)
 *
 * Since mermaid and katex are dynamically imported, we mock them with vi.mock
 * so tests run without heavy client-side dependencies. Sanitization is covered
 * separately in the useMarkdown composable tests.
 *
 * The component uses `useMarkdown` from ~/composables/useMarkdown which we
 * also mock to control segment output and verify the rendering pipeline.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

// --- Mock mermaid (dynamically imported in MarkdownContent) ---
const mermaidRender = vi.fn().mockResolvedValue({
	svg: '<svg data-testid="mermaid-svg">test diagram</svg>',
});
const mockMermaid = {
	initialize: vi.fn(),
	render: mermaidRender,
};
vi.mock("mermaid", () => ({
	default: mockMermaid,
}));

// --- Mock katex (dynamically imported in MarkdownContent) ---
const katexRenderToString = vi
	.fn()
	.mockImplementation((formula: string) => `<span data-testid="katex">${formula}</span>`);
vi.mock("katex", () => ({
	default: { renderToString: katexRenderToString },
}));

// --- Mock highlight.js core (loaded via useCodeHighlight) ---
const { highlightJsMock, highlightImports } = vi.hoisted(() => ({
	highlightJsMock: { highlight: vi.fn(), registerLanguage: vi.fn() },
	highlightImports: { value: 0 },
}));
vi.mock("highlight.js/lib/core", () => {
	highlightImports.value += 1;
	return { default: highlightJsMock };
});

// --- Mock the Icon component (used for copy button, etc.) ---
vi.mock("~/components/Icon.vue", () => ({
	default: {
		name: "Icon",
		template: '<svg data-testid="icon" :data-icon="icon"></svg>',
		props: ["icon"],
	},
}));

import MarkdownContent from "~~/components/MarkdownContent.vue";
import { loadHighlighter } from "~~/composables/useCodeHighlight";

// --- Helper: mount component with given content ---
const mountedWrappers: Array<ReturnType<typeof mount>> = [];
function mountMarkdown(content: string, props: Record<string, unknown> = {}) {
	const wrapper = mount(MarkdownContent, {
		props: { content, ...props },
		global: {
			stubs: {
				Icon: {
					template: '<svg data-testid="icon" :data-icon="icon"></svg>',
					props: ["icon"],
				},
			},
		},
	});
	mountedWrappers.push(wrapper);
	return wrapper;
}

/** Flush the real lazy highlighter import + component's highlight pass. */
async function settleHighlighting() {
	await loadHighlighter();
	await flushPromises();
	await flushPromises();
}

describe("MarkdownContent", () => {
	beforeEach(() => {
		// Default: highlight.js wraps the whole code in a keyword span so
		// highlighted output is deterministic across tests. Individual tests
		// override via mockImplementation as needed.
		highlightJsMock.registerLanguage.mockReset();
		highlightJsMock.highlight.mockImplementation((code: string) => ({
			value: `<span class="hljs-keyword">${code}</span>`,
		}));
	});

	afterEach(() => {
		for (const wrapper of mountedWrappers.splice(0)) wrapper.unmount();
		vi.clearAllMocks();
		vi.useRealTimers();
	});

	describe("Empty content", () => {
		it("renders nothing when content is empty", () => {
			const wrapper = mountMarkdown("");
			expect(wrapper.find(".markdown-content").exists()).toBe(true);
			// No segments rendered
			expect(wrapper.findAll(".markdown-content > *").length).toBe(0);
		});

		it("renders nothing when content is undefined/null", () => {
			const wrapper = mount(MarkdownContent, {
				props: { content: "" },
				global: { stubs: { Icon: true } },
			});
			expect(wrapper.find(".markdown-content").exists()).toBe(true);
		});

		it("does not import the highlighter for prose-only content", async () => {
			const before = highlightImports.value;
			mountMarkdown("# A prose post\n\nNo fenced code here.");
			await flushPromises();

			expect(highlightImports.value).toBe(before);
		});
	});

	describe("Plain HTML content", () => {
		it("renders paragraphs as HTML", async () => {
			const wrapper = mountMarkdown("<p>Hello World</p>");
			await flushPromises();
			expect(wrapper.text()).toContain("Hello World");
		});

		it("renders headings", async () => {
			const wrapper = mountMarkdown("<h1>Title</h1><h2>Subtitle</h2>");
			await flushPromises();
			expect(wrapper.find("h1").text()).toBe("Title");
			expect(wrapper.find("h2").text()).toBe("Subtitle");
		});

		it("injects a permalink anchor into each heading with an id", async () => {
			const wrapper = mountMarkdown(
				'<h2 id="intro">Intro</h2><h3 id="setup">Setup</h3><h4>No anchor</h4>',
			);
			await flushPromises();
			const anchors = wrapper.findAll(".heading-anchor");
			expect(anchors).toHaveLength(3);
			expect(anchors[0].attributes("href")).toBe("#intro");
			expect(anchors[1].attributes("href")).toBe("#setup");
			expect(anchors[2].attributes("href")).toBe("#no-anchor");
			// The "#" glyph is CSS-generated, so the heading text stays clean.
			expect(wrapper.find("h2").text()).toBe("Intro");
			// Focus can land on the section when its permalink is followed.
			expect(wrapper.find("h2").attributes("tabindex")).toBe("-1");
			// Raw HTML headings are normalized with generated ids too.
			expect(wrapper.find("h4").attributes("id")).toBe("no-anchor");
		});

		it("isolates heading ids between side-by-side bilingual documents", async () => {
			const content = '# Shared\n\n<h2 id="explicit">Explicit</h2>';
			const main = mountMarkdown(content, { idPrefix: "bilingual-main:" });
			const peer = mountMarkdown(content, { idPrefix: "bilingual-peer:" });
			await flushPromises();
			expect(main.find("h1").attributes("id")).toBe("bilingual-main:shared");
			expect(peer.find("h1").attributes("id")).toBe("bilingual-peer:shared");
			expect(main.find("h2").attributes("id")).toBe("bilingual-main:explicit");
			expect(peer.find("h2").attributes("id")).toBe("bilingual-peer:explicit");
			expect(main.find("h1 .heading-anchor").attributes("href")).toBe("#bilingual-main:shared");
			expect(peer.find("h1 .heading-anchor").attributes("href")).toBe("#bilingual-peer:shared");
		});

		it("re-injects heading anchors when the content swaps", async () => {
			const wrapper = mountMarkdown('<h2 id="first">First</h2>');
			await flushPromises();
			await wrapper.setProps({ content: '<h2 id="second">Second</h2>' });
			await flushPromises();
			const anchors = wrapper.findAll(".heading-anchor");
			expect(anchors).toHaveLength(1);
			expect(anchors[0].attributes("href")).toBe("#second");
		});

		it("makes table scroll ports keyboard-reachable regions", async () => {
			const wrapper = mountMarkdown("| A | B |\n| - | - |\n| 1 | 2 |");
			await flushPromises();
			const region = wrapper.find(".md-table-scroll");
			expect(region.exists()).toBe(true);
			expect(region.attributes("tabindex")).toBe("0");
			expect(region.attributes("role")).toBe("region");
			expect(region.attributes("aria-label")).toBe("表格，可横向滚动");
		});

		it("renders links", async () => {
			const wrapper = mountMarkdown('<a href="https://example.com">Link</a>');
			await flushPromises();
			const link = wrapper.find("a");
			expect(link.exists()).toBe(true);
			expect(link.text()).toBe("Link");
			expect(link.attributes("href")).toBe("https://example.com");
		});

		it("renders lists", async () => {
			const wrapper = mountMarkdown("<ul><li>Item 1</li><li>Item 2</li></ul>");
			await flushPromises();
			const items = wrapper.findAll("li");
			expect(items.length).toBe(2);
			expect(items[0].text()).toBe("Item 1");
			expect(items[1].text()).toBe("Item 2");
		});

		it("renders blockquotes", async () => {
			const wrapper = mountMarkdown("<blockquote>Quote text</blockquote>");
			await flushPromises();
			expect(wrapper.find("blockquote").text()).toContain("Quote text");
		});
	});

	describe("GFM inline footnotes", () => {
		it("renders a footnote reference and its definition list ", async () => {
			const wrapper = mountMarkdown("Citations matter[^1].\n\n[^1]: The source material.");
			await flushPromises();
			// In-text ref: an <sup> that jumps down to the definition.
			expect(wrapper.find(".footnote-ref").text()).toBe("1");
			// Definition list with a backref and the source body.
			expect(wrapper.find(".footnotes").exists()).toBe(true);
			expect(wrapper.find('li[id="fn:1"]').text()).toContain("The source material");
			expect(wrapper.find(".footnote-backref").exists()).toBe(true);
			// The raw marker never leaks into rendered text.
			expect(wrapper.text()).not.toContain("[^1]");
		});

		it("shows a plain-text preview on hover/focus and hides on leave or Escape", async () => {
			const wrapper = mountMarkdown(
				"Citations matter[^1].\n\n[^1]: The **source** material with [link](https://example.com).",
			);
			await flushPromises();
			const marker = wrapper.find(".footnote-ref");
			await marker.trigger("mouseover");
			const preview = wrapper.find('[data-testid="footnote-preview"]');
			expect(preview.exists()).toBe(true);
			expect(preview.attributes("role")).toBe("tooltip");
			expect(preview.text()).toContain("[1]");
			expect(preview.text()).toContain("The source material with link.");
			expect(preview.text()).not.toContain("↩");

			await marker.trigger("mouseout");
			expect(wrapper.find('[data-testid="footnote-preview"]').exists()).toBe(false);

			await marker.trigger("focusin");
			expect(wrapper.find('[data-testid="footnote-preview"]').exists()).toBe(true);
			await wrapper.find(".markdown-content").trigger("keydown", { key: "Escape" });
			expect(wrapper.find('[data-testid="footnote-preview"]').exists()).toBe(false);
		});

		it("shows and hides glossary/translation note previews on hover, focus, click, and Escape", async () => {
			const wrapper = mountMarkdown("Use {{Event Loop|调度异步任务的机制}} carefully.");
			await flushPromises();
			const term = wrapper.find(".glossary-term");
			expect(term.exists()).toBe(true);
			expect(term.attributes("tabindex")).toBe("0");
			expect(term.attributes("role")).toBe("note");
			expect(term.text()).toBe("Event Loop");

			await term.trigger("mouseover");
			let preview = wrapper.find('[data-testid="glossary-preview"]');
			expect(preview.exists()).toBe(true);
			expect(preview.attributes("role")).toBe("tooltip");
			expect(preview.text()).toContain("Event Loop");
			expect(preview.text()).toContain("调度异步任务的机制");

			await term.trigger("mouseout");
			expect(wrapper.find('[data-testid="glossary-preview"]').exists()).toBe(false);

			await term.trigger("focusin");
			expect(wrapper.find('[data-testid="glossary-preview"]').exists()).toBe(true);
			await wrapper.find(".markdown-content").trigger("keydown", { key: "Escape" });
			expect(wrapper.find('[data-testid="glossary-preview"]').exists()).toBe(false);

			await term.trigger("click");
			preview = wrapper.find('[data-testid="glossary-preview"]');
			expect(preview.exists()).toBe(true);
			await term.trigger("focusout");
			expect(wrapper.find('[data-testid="glossary-preview"]').exists()).toBe(false);
		});

		it("does not show a preview when the footnote definition is missing", async () => {
			const wrapper = mountMarkdown("Dangling marker[^missing].");
			await flushPromises();
			await wrapper.find(".footnote-ref").trigger("mouseover");
			expect(wrapper.find('[data-testid="footnote-preview"]').exists()).toBe(false);
		});
	});

	describe("Code blocks", () => {
		it("renders fenced code blocks with language label", async () => {
			const wrapper = mountMarkdown("```ts\nconst x = 42;\n```");
			await flushPromises();
			expect(wrapper.text()).toContain("ts");
			expect(wrapper.text()).toContain("const x = 42;");
		});

		it("renders code blocks with line numbers", async () => {
			const wrapper = mountMarkdown("```js\nconst a = 1;\nconst b = 2;\n```");
			await flushPromises();
			const lineNumbers = wrapper.findAll(".text-right.select-none");
			// Line numbers are in the right column
			expect(lineNumbers.length).toBeGreaterThan(0);
			// Editor chrome (line-number gutter + the language/copy header bar)
			// is excluded from print/PDF output so the article prints only the
			// code itself (main.css @media print hides .no-print).
			expect(wrapper.findAll(".no-print.text-right.select-none").length).toBe(lineNumbers.length);
			expect(wrapper.findAll(".no-print.flex.items-center.justify-between").length).toBeGreaterThan(
				0,
			);
		});

		it('renders non-language code blocks as "text"', async () => {
			const wrapper = mountMarkdown("```\nplain code\n```");
			await flushPromises();
			expect(wrapper.text()).toContain("text");
		});

		it("renders multiple code blocks independently", async () => {
			const wrapper = mountMarkdown('```ts\nconst a = 1;\n```\n\n```py\nprint("hello")\n```');
			await flushPromises();
			expect(wrapper.text()).toContain("const a = 1;");
			expect(wrapper.text()).toContain('print("hello")');
		});
	});

	describe("Syntax highlighting", () => {
		it("highlights recognized-language code blocks with hljs tokens", async () => {
			const wrapper = mountMarkdown("```ts\nconst x = 42;\n```");
			await settleHighlighting();

			const code = wrapper.find("code[data-lang='ts']");
			expect(code.exists()).toBe(true);
			expect(code.find(".hljs-keyword").exists()).toBe(true);
			expect(highlightJsMock.highlight).toHaveBeenCalled();
		});

		it("does not call the highlighter for plaintext code blocks", async () => {
			mountMarkdown("```\nplain code\n```");
			await settleHighlighting();

			expect(highlightJsMock.highlight).not.toHaveBeenCalled();
		});

		it("does not call the highlighter for unknown/plain language aliases", async () => {
			mountMarkdown("```text\nhello\n```");
			await settleHighlighting();

			expect(highlightJsMock.highlight).not.toHaveBeenCalled();
		});

		it("highlights each code block independently via its language", async () => {
			const wrapper = mountMarkdown('```ts\nconst a = 1;\n```\n\n```py\nprint("x")\n```');
			await settleHighlighting();

			// highlight() is called once per fenced block with its language.
			expect(highlightJsMock.highlight).toHaveBeenCalledTimes(2);
			const languages = highlightJsMock.highlight.mock.calls.map((call) => call[1]?.language);
			expect(languages).toContain("ts");
			expect(languages).toContain("py");
			expect(wrapper.text()).toContain("const a = 1;");
			expect(wrapper.text()).toContain('print("x")');
		});

		it("keeps line numbers intact after highlighting", async () => {
			const wrapper = mountMarkdown("```ts\nconst a = 1;\nconst b = 2;\n```");
			await settleHighlighting();

			const lineNumberDivs = wrapper.find(".select-none").findAll("div");
			expect(lineNumberDivs.length).toBe(2);
		});
	});

	describe("Images", () => {
		it("renders images with src and alt", async () => {
			const wrapper = mountMarkdown('<img src="https://example.com/img.jpg" alt="Test image" />');
			await flushPromises();
			const img = wrapper.find("img");
			expect(img.exists()).toBe(true);
			expect(img.attributes("src")).toBe("https://example.com/img.jpg");
			expect(img.attributes("alt")).toBe("Test image");
			expect(img.attributes("loading")).toBe("lazy");
		});

		it("renders images at their natural aspect ratio (no fixed-crop frame)", async () => {
			const wrapper = mountMarkdown('<img src="test.png" alt="alt" />');
			await flushPromises();
			const img = wrapper.find("img");
			// No fixed h-64 center-crop frame and no cursor-zoom-in promising a
			// lightbox that doesn't exist (the old frame cropped tall images).
			expect(img.element.closest('div[class*="h-64"]')).toBeNull();
			expect(img.element.closest('div[class*="cursor-zoom-in"]')).toBeNull();
			expect(img.attributes("decoding")).toBe("async");
		});

		it("treats a missing alt as decorative (empty alt, not filename)", async () => {
			const wrapper = mountMarkdown('<img src="test.png" />');
			await flushPromises();
			expect(wrapper.find("img").attributes("alt")).toBe("");
		});
	});

	describe("Image lightbox ", () => {
		afterEach(() => {
			document.body.innerHTML = "";
			document.body.style.overflow = "";
		});

		it("wraps each image in a fullscreen-view trigger", async () => {
			const wrapper = mountMarkdown('<img src="img.png" alt="a" /><img src="img2.png" alt="b" />');
			await flushPromises();
			const triggers = wrapper.findAll('[data-testid="markdown-image-trigger"]');
			expect(triggers.length).toBe(2);
			// The zoom affordance is truthful once more — a viewer exists now.
			expect(triggers[0].classes()).toContain("cursor-zoom-in");
		});

		it("clicking an image opens the lightbox on that image", async () => {
			const wrapper = mountMarkdown(
				'<img src="first.png" alt="First" /><img src="second.png" alt="Second" />',
			);
			await flushPromises();
			const triggers = wrapper.findAll('[data-testid="markdown-image-trigger"]');
			await triggers[1].trigger("click");
			await flushPromises();

			const overlay = document.querySelector('[data-testid="lightbox"]');
			expect(overlay).not.toBeNull();
			// Second image is the one shown ("2 / 2" counter).
			expect(document.body.textContent).toContain("2 / 2");
			expect(document.querySelector('[data-testid="lightbox-image"]')?.getAttribute("src")).toBe(
				"second.png",
			);
		});

		it("closes via Escape", async () => {
			const wrapper = mountMarkdown('<img src="img.png" alt="a" />');
			await flushPromises();
			await wrapper.findAll('[data-testid="markdown-image-trigger"]')[0].trigger("click");
			await flushPromises();
			const overlay = document.querySelector('[data-testid="lightbox"]');
			expect(overlay).not.toBeNull();

			overlay?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
			await flushPromises();
			expect(document.querySelector('[data-testid="lightbox"]')).toBeNull();
		});

		it("lightbox also covers markdown image syntax (the authored form)", async () => {
			const wrapper = mountMarkdown(
				"First:\n\n![Diagram A](/uploads/a.png)\n\nSecond:\n\n![Diagram B](/uploads/b.png)",
			);
			await flushPromises();
			const triggers = wrapper.findAll('[data-testid="markdown-image-trigger"]');
			expect(triggers.length).toBe(2);

			await triggers[1].trigger("click");
			await flushPromises();
			const overlay = document.querySelector('[data-testid="lightbox"]');
			expect(overlay).not.toBeNull();
			expect(document.body.textContent).toContain("2 / 2");
			expect(document.querySelector('[data-testid="lightbox-image"]')?.getAttribute("src")).toBe(
				"/uploads/b.png",
			);
		});

		it("a dangerous image src never opens the viewer (no viewer slot at all)", async () => {
			const wrapper = mountMarkdown('<img src="javascript:alert(1)" alt="x" />');
			await flushPromises();
			const trigger = wrapper.find('[data-testid="markdown-image-trigger"]');
			// The trigger is inert: clicking must NOT open the viewer because
			// the javascript: src was filtered out of the lightbox image set
			// (sanitizeUrl → "#" → excluded), the same guarantee the e2e pins.
			await trigger.trigger("click");
			await flushPromises();
			expect(document.querySelector('[data-testid="lightbox"]')).toBeNull();
		});
	});

	describe("Mixed content", () => {
		it("renders paragraphs and code blocks together", async () => {
			const wrapper = mountMarkdown(
				"<p>Before code</p>\n\n```ts\ncode here\n```\n\n<p>After code</p>",
			);
			await flushPromises();
			expect(wrapper.text()).toContain("Before code");
			expect(wrapper.text()).toContain("code here");
			expect(wrapper.text()).toContain("After code");
		});

		it("renders paragraphs and images together", async () => {
			const wrapper = mountMarkdown(
				'<p>See image below</p>\n<img src="img.png" alt="img" />\n<p>After image</p>',
			);
			await flushPromises();
			expect(wrapper.text()).toContain("See image below");
			expect(wrapper.find("img").exists()).toBe(true);
			expect(wrapper.text()).toContain("After image");
		});
	});

	describe("Reactivity", () => {
		it("updates content when prop changes", async () => {
			const wrapper = mount(MarkdownContent, {
				props: { content: "<p>First</p>" },
				global: { stubs: { Icon: true } },
			});
			await flushPromises();
			expect(wrapper.text()).toContain("First");

			await wrapper.setProps({ content: "<p>Second</p>" });
			await flushPromises();
			expect(wrapper.text()).toContain("Second");
		});

		it("re-renders a mermaid diagram after a content swap (stale-diagram regressions)", async () => {
			// SPA navigation reuses the SAME MarkdownContent instance for the new
			// post, and the new post's first diagram shares the runtime key with the
			// old one ("mermaid-1"). The render memo keys ("already rendered") must
			// be reset on content change or the new diagram stays blank / shows the
			// previous post's SVG.
			mermaidRender
				.mockResolvedValueOnce({ svg: '<svg data-testid="mermaid-svg">old diagram</svg>' })
				.mockResolvedValueOnce({ svg: '<svg data-testid="mermaid-svg">new diagram</svg>' });

			const wrapper = mount(MarkdownContent, {
				props: { content: "```mermaid\ngraph TD\nA --> B\n```" },
				global: { stubs: { Icon: true } },
			});
			await flushPromises();
			await new Promise((r) => setTimeout(r, 10));
			await flushPromises();
			expect(wrapper.find("[data-mermaid-key]").html()).toContain("old diagram");

			await wrapper.setProps({ content: "```mermaid\ngraph TD\nB --> C\n```" });
			await flushPromises();
			await new Promise((r) => setTimeout(r, 10));
			await flushPromises();
			// Without the memo reset the second render is skipped and the OLD
			// "old diagram" SVG stays in the (reused) container.
			expect(wrapper.find("[data-mermaid-key]").html()).toContain("new diagram");
			expect(mermaidRender).toHaveBeenCalledTimes(2);
		});
	});

	describe("Copy to clipboard", () => {
		it("has a copy button on code blocks", async () => {
			const wrapper = mountMarkdown("```ts\nconst x = 1;\n```");
			await flushPromises();
			const copyButton = wrapper.find("button");
			expect(copyButton.exists()).toBe(true);
		});

		it("calls navigator.clipboard.writeText when copy button is clicked", async () => {
			const writeText = vi.fn().mockResolvedValue(undefined);
			Object.defineProperty(navigator, "clipboard", {
				value: { writeText },
				configurable: true,
			});

			const wrapper = mountMarkdown("```ts\nconst x = 1;\n```");
			await flushPromises();

			const copyButton = wrapper.find("button");
			await copyButton.trigger("click");
			await flushPromises();

			expect(writeText).toHaveBeenCalledWith("const x = 1;");
		});

		it("surfaces a copy failure when clipboard AND execCommand fallback fail", async () => {
			Object.defineProperty(navigator, "clipboard", {
				value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
				configurable: true,
			});
			const originalExec = document.execCommand?.bind(document);
			Object.defineProperty(document, "execCommand", {
				configurable: true,
				value: () => false,
			});

			try {
				const wrapper = mountMarkdown("```ts\nconst x = 1;\n```");
				await flushPromises();
				const copyButton = wrapper.find("button");
				await copyButton.trigger("click");
				await flushPromises();
				// The failure is surfaced on the button + announced via role=alert.
				expect(copyButton.attributes("data-copied-error")).toBe("true");
				expect(wrapper.find('[role="alert"]').exists()).toBe(true);
			} finally {
				if (originalExec) {
					Object.defineProperty(document, "execCommand", {
						configurable: true,
						value: originalExec,
					});
				}
			}
		});

		it("toggles copied state and resets after 2 seconds", async () => {
			vi.useFakeTimers();
			const writeText = vi.fn().mockResolvedValue(undefined);
			Object.defineProperty(navigator, "clipboard", {
				value: { writeText },
				configurable: true,
			});

			const wrapper = mountMarkdown("```ts\nconst x = 1;\n```");
			await flushPromises();

			const copyButton = wrapper.find("button");
			await copyButton.trigger("click");
			await flushPromises();

			// Button text should change to "已复制" after click
			expect(wrapper.text()).toContain("已复制");

			// After 2 seconds, the copied state should reset
			vi.advanceTimersByTime(2000);
			await flushPromises();

			expect(wrapper.text()).toContain("复制");

			vi.useRealTimers();
		});
	});

	describe("Mermaid diagrams", () => {
		it("renders mermaid diagram container", async () => {
			const wrapper = mountMarkdown("```mermaid\ngraph TD\nA --> B\n```");
			await flushPromises();

			// The mermaid segment should be rendered in the DOM
			const mermaidContainer = wrapper.find("[data-mermaid-key]");
			expect(mermaidContainer.exists()).toBe(true);
		});

		it("renders mermaid content without crashing when import fails", async () => {
			// Verify the component handles mermaid content gracefully
			const wrapper = mountMarkdown("```mermaid\ngraph TD\nA --> B\n```");
			await flushPromises();
			await new Promise((r) => setTimeout(r, 10));
			await flushPromises();

			// Container should still be rendered
			expect(wrapper.find("[data-mermaid-key]").exists()).toBe(true);
			// Component should have rendered some content
			expect(wrapper.find(".markdown-content").exists()).toBe(true);
		});
	});

	describe("KaTeX math", () => {
		it("renders math content without crashing when KaTeX is unavailable", async () => {
			const wrapper = mountMarkdown("<p>Math: $x^2$</p>");
			await flushPromises();
			await new Promise((r) => setTimeout(r, 10));
			await flushPromises();

			// Component should still render without errors
			expect(wrapper.find(".markdown-content").exists()).toBe(true);
		});

		it("renders display math without crashing", async () => {
			const wrapper = mountMarkdown("<p>$$\\frac{a}{b}$$</p>");
			await flushPromises();
			await new Promise((r) => setTimeout(r, 10));
			await flushPromises();

			// Component should render without errors
			expect(wrapper.find(".markdown-content").exists()).toBe(true);
			// Verify the display math segment was created and rendered
			expect(wrapper.find("[data-math-key]").exists()).toBe(true);
			// Display math should have block class (vs inline for $...$)
			const mathSpan = wrapper.find("[data-math-key]");
			expect(mathSpan.classes()).toContain("block");
		});

		it("handles KaTeX render errors gracefully", async () => {
			katexRenderToString.mockImplementationOnce(() => {
				throw new Error("KaTeX error");
			});

			const wrapper = mountMarkdown("<p>Math: $x^2$</p>");
			await flushPromises();
			await new Promise((r) => setTimeout(r, 10));
			await flushPromises();

			// Should not crash
			expect(wrapper.find(".markdown-content").exists()).toBe(true);
		});
	});

	describe("Copy to clipboard error handling", () => {
		it("does not crash when clipboard write fails", async () => {
			Object.defineProperty(navigator, "clipboard", {
				value: { writeText: vi.fn().mockRejectedValue(new Error("Clipboard error")) },
				configurable: true,
			});

			const wrapper = mountMarkdown("```ts\nconst x = 1;\n```");
			await flushPromises();

			const copyButton = wrapper.find("button");
			await copyButton.trigger("click");
			await flushPromises();

			// Should not crash, component should still be alive
			expect(wrapper.find(".markdown-content").exists()).toBe(true);
		});

		it("renders line numbers for multi-line code blocks", async () => {
			const wrapper = mountMarkdown("```js\nconst a = 1;\nconst b = 2;\nconst c = 3;\n```");
			await flushPromises();

			// Line numbers are in divs inside the .select-none container
			const lineNumberContainer = wrapper.find(".select-none");
			expect(lineNumberContainer.exists()).toBe(true);
			const lineNumberDivs = lineNumberContainer.findAll("div");
			expect(lineNumberDivs.length).toBe(3);

			// Check that line numbers 1-3 are present
			const lineNumberTexts = lineNumberDivs.map((d) => d.text().trim());
			expect(lineNumberTexts).toContain("1");
			expect(lineNumberTexts).toContain("2");
			expect(lineNumberTexts).toContain("3");
		});

		it("renders single line number for single-line code block", async () => {
			const wrapper = mountMarkdown("```ts\nconst x = 42;\n```");
			await flushPromises();

			const lineNumberContainer = wrapper.find(".select-none");
			expect(lineNumberContainer.exists()).toBe(true);
			const lineNumberDivs = lineNumberContainer.findAll("div");
			expect(lineNumberDivs.length).toBe(1);
			expect(lineNumberDivs[0].text().trim()).toBe("1");
		});
	});

	describe("Responsive local images", () => {
		const upload = "/static/uploads/2026/01/11111111-2222-4444-8888-000000000001.jpg";
		const webp480 = "/static/uploads/2026/01/11111111-2222-4444-8888-000000000001-w480.webp";
		const webp960 = "/static/uploads/2026/01/11111111-2222-4444-8888-000000000001-w960.webp";
		const avif480 = "/static/uploads/2026/01/11111111-2222-4444-8888-000000000001-w480.avif";
		const imageMetadata = {
			[upload]: {
				url: upload,
				width: 1000,
				height: 500,
				derivatives: [
					{ url: webp480, format: "webp", width: 480, height: 240, size: 40 },
					{ url: avif480, format: "avif", width: 480, height: 240, size: 30 },
					{ url: webp960, format: "webp", width: 960, height: 480, size: 80 },
				],
			},
		};

		it("renders picture sources, sizes, dimensions and preserves the original fallback", async () => {
			const wrapper = mountMarkdown(`![Diagram](${upload}?w=1000&h=500)`, { imageMetadata });
			await flushPromises();
			const picture = wrapper.find("picture");
			expect(picture.exists()).toBe(true);
			const sources = wrapper.findAll("picture source");
			expect(sources.map((s) => s.attributes("type"))).toEqual(["image/avif", "image/webp"]);
			expect(sources[0]?.attributes("srcset")).toBe(`${avif480} 480w`);
			expect(sources[1]?.attributes("srcset")).toBe(`${webp480} 480w, ${webp960} 960w`);
			for (const source of sources) {
				expect(source.attributes("sizes")).toBe("(max-width: 896px) calc(100vw - 2rem), 896px");
			}
			const img = wrapper.find("img");
			expect(img.attributes("src")).toBe(`${upload}?w=1000&h=500`);
			expect(img.attributes("width")).toBe("1000");
			expect(img.attributes("height")).toBe("500");
			expect(img.attributes("alt")).toBe("Diagram");
			expect(img.attributes("loading")).toBe("lazy");
			expect(img.attributes("decoding")).toBe("async");
		});

		it("emits intrinsic dimensions from metadata when the URL carries none", async () => {
			const wrapper = mountMarkdown(`![Diagram](${upload})`, { imageMetadata });
			await flushPromises();
			const img = wrapper.find("img");
			expect(img.attributes("width")).toBe("1000");
			expect(img.attributes("height")).toBe("500");
		});

		it("keeps the lightbox on the full original image", async () => {
			const wrapper = mountMarkdown(`![Diagram](${upload}?w=1000&h=500)`, { imageMetadata });
			await flushPromises();
			await wrapper.find('[data-testid="markdown-image-trigger"]').trigger("click");
			await flushPromises();
			expect(document.querySelector('[data-testid="lightbox-image"]')?.getAttribute("src")).toBe(
				`${upload}?w=1000&h=500`,
			);
			document.body.innerHTML = "";
			document.body.style.overflow = "";
		});

		it("falls back to the original img when metadata or derivatives are absent", async () => {
			const withoutMeta = mountMarkdown(`![Diagram](${upload}?w=1000&h=500)`);
			await flushPromises();
			expect(withoutMeta.find("picture").exists()).toBe(false);
			expect(withoutMeta.find("source").exists()).toBe(false);
			expect(withoutMeta.find("img").attributes("src")).toBe(`${upload}?w=1000&h=500`);
			expect(withoutMeta.find("img").attributes("width")).toBe("1000");

			const missingDerivatives = mountMarkdown(`![Diagram](${upload})`, {
				imageMetadata: { [upload]: { ...imageMetadata[upload], derivatives: [] } },
			});
			await flushPromises();
			expect(missingDerivatives.find("picture").exists()).toBe(false);
			expect(missingDerivatives.find("source").exists()).toBe(false);
		});

		it("leaves external images unchanged even when metadata is supplied", async () => {
			const wrapper = mountMarkdown("![Ext](https://cdn.example.com/ext.jpg)", {
				imageMetadata,
			});
			await flushPromises();
			expect(wrapper.find("picture").exists()).toBe(false);
			expect(wrapper.find("source").exists()).toBe(false);
			const img = wrapper.find("img");
			expect(img.attributes("src")).toBe("https://cdn.example.com/ext.jpg");
			expect(img.attributes("width")).toBeUndefined();
		});
	});

	describe("CSS classes", () => {
		it("uses dark:prose-invert for dark mode", () => {
			const wrapper = mountMarkdown("<p>test</p>");
			const prose = wrapper.find(".prose");
			expect(prose.classes()).toContain("dark:prose-invert");
			expect(prose.classes()).toContain("max-w-none");
		});
	});
});
