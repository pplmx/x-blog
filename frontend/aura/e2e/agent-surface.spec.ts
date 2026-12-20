import { expect, test } from "@playwright/test";

test.describe("Agent content surface", () => {
	test("serves llms.txt, pretty Markdown, and read-only MCP tools", async ({ request }) => {
		const llms = await request.get("/llms.txt");
		expect(llms.status()).toBe(200);
		expect(llms.headers()["content-type"]).toContain("text/markdown");
		const llmsBody = await llms.text();
		expect(llmsBody).toContain("# X-Blog");
		expect(llmsBody).toContain("/posts/welcome-to-x-blog");
		expect(llmsBody).toContain("/pages/{slug}.md");
		expect(llmsBody).toContain("/mcp");

		const markdown = await request.get("/posts/welcome-to-x-blog.md");
		expect(markdown.status()).toBe(200);
		expect(markdown.headers()["content-type"]).toContain("text/markdown");
		expect(await markdown.text()).toContain("# 欢迎使用 X-Blog");
		const etag = markdown.headers()["etag"];
		expect(etag).toBeTruthy();
		const notModified = await request.get("/posts/welcome-to-x-blog.md", {
			headers: { "if-none-match": etag },
		});
		expect(notModified.status()).toBe(304);

		expect((await request.get("/api/posts/welcome-to-x-blog/markdown")).status()).toBe(200);

		const rpc = async (payload: Record<string, unknown>, expectedStatus = 200) => {
			const response = await request.post("/mcp", {
				headers: {
					"content-type": "application/json",
					accept: "application/json, text/event-stream",
				},
				data: payload,
			});
			expect(response.status()).toBe(expectedStatus);
			return response;
		};

		const initialize = await rpc({
			jsonrpc: "2.0",
			id: 1,
			method: "initialize",
			params: {
				protocolVersion: "2025-06-18",
				capabilities: {},
				clientInfo: { name: "e2e", version: "1" },
			},
		});
		expect(initialize.headers()["mcp-protocol-version"]).toBe("2025-06-18");
		expect((await initialize.json()).result.capabilities.tools.listChanged).toBe(false);

		const tools = await rpc({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} });
		const toolNames = (await tools.json()).result.tools.map((tool: { name: string }) => tool.name);
		expect(toolNames).toEqual([
			"search_posts",
			"get_post",
			"get_post_manifest",
			"list_posts",
			"list_series",
			"list_categories",
			"list_tags",
			"list_authors",
			"list_archive",
			"list_pages",
			"get_page",
			"get_site_info",
		]);

		const fetched = await rpc({
			jsonrpc: "2.0",
			id: 3,
			method: "tools/call",
			params: { name: "get_post", arguments: { slug: "welcome-to-x-blog" } },
		});
		const fetchedBody = await fetched.json();
		expect(fetchedBody.result.isError).toBe(false);
		expect(fetchedBody.result.content[0].text).toContain("/posts/welcome-to-x-blog");

		const searched = await rpc({
			jsonrpc: "2.0",
			id: 4,
			method: "tools/call",
			params: { name: "search_posts", arguments: { query: "FastAPI", limit: 5 } },
		});
		const searchedBody = await searched.json();
		expect(searchedBody.result.isError).toBe(false);
		expect(JSON.parse(searchedBody.result.content[0].text).items.length).toBeGreaterThan(0);

		const unknown = await rpc({
			jsonrpc: "2.0",
			id: 5,
			method: "tools/call",
			params: { name: "write_post", arguments: {} },
		});
		expect((await unknown.json()).error.code).toBe(-32602);

		const siteInfo = await rpc({
			jsonrpc: "2.0",
			id: 6,
			method: "tools/call",
			params: { name: "get_site_info", arguments: {} },
		});
		const siteInfoBody = await siteInfo.json();
		expect(siteInfoBody.result.isError).toBe(false);
		const info = JSON.parse(siteInfoBody.result.content[0].text);
		expect(info.title).toBeTruthy();
		expect(info.counts.published_posts).toBeGreaterThan(0);
		expect(info.endpoints.llms_txt).toMatch(/\/llms\.txt$/);
		expect(info.feeds.rss).toMatch(/\/rss\/feed\.xml$/);
	});
});
