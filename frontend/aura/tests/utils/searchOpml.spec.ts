import { describe, expect, it } from "vite-plus/test";

import { buildSavedSearchesOpml } from "~~/utils/searchOpml";

describe("buildSavedSearchesOpml", () => {
	it("serializes every saved search as an absolute RSS outline with escaped XML", () => {
		const opml = buildSavedSearchesOpml(
			[
				{
					name: 'Quantum & <Physics> "A"',
					q: "quantum & more",
					category: "Tech",
					language: "en",
					sort: "newest",
				},
				{ name: "Nuxt only", q: "nuxt" },
			],
			"https://blog.example.com/",
		);
		expect(opml).toContain('<opml version="2.0">');
		expect(opml).toContain(
			'text="Quantum &amp; &lt;Physics&gt; &quot;A&quot;" title="Quantum &amp; &lt;Physics&gt; &quot;A&quot;" type="rss" xmlUrl="https://blog.example.com/rss/search.xml?q=quantum+%26+more&amp;category=Tech&amp;language=en&amp;sort=newest"',
		);
		expect(opml).toContain(
			'text="Nuxt only" title="Nuxt only" type="rss" xmlUrl="https://blog.example.com/rss/search.xml?q=nuxt"',
		);
	});

	it("produces a valid OPML document with no outlines for an empty list", () => {
		const opml = buildSavedSearchesOpml([], "https://blog.example.com");
		expect(opml).toContain("<body>\n\n  </body>");
		expect(opml).not.toContain("<outline");
	});
});
