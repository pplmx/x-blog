/**
 * CommentList component tests
 * Tests rendering states: loading, empty, populated comments,
 * date formatting, pagination, and the loadPage navigation callback.
 *
 * Mocks the public comments API module to return
 * controlled mock data, then verifies the component renders
 * correctly in each state.
 */

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { parseApiDate } from "~~/composables/apiDate";

// Mock the API module before importing the component.
// In the vitest config the ~/ alias resolves to the frontend root
// (matching Nuxt's resolution), so vi.mock can intercept the specifier.
// vi.hoisted ensures the mock function is created before the factory runs
// (vi.mock is hoisted to the top of the file).
const {
	mockFetchComments,
	mockGetComments,
	mockCreateComment,
	mockLikeComment,
	mockUpdateMyComment,
	mockDeleteMyComment,
	mockFlagComment,
} = vi.hoisted(() => ({
	mockFetchComments: vi.fn(),
	mockGetComments: vi.fn(),
	mockCreateComment: vi.fn(),
	mockLikeComment: vi.fn(),
	mockUpdateMyComment: vi.fn(),
	mockDeleteMyComment: vi.fn(),
	mockFlagComment: vi.fn(),
}));
vi.mock("~~/api/public/comments", () => ({
	useComments: mockFetchComments,
	getComments: mockGetComments,
	createComment: mockCreateComment,
	likeComment: mockLikeComment,
	flagComment: mockFlagComment,
}));
vi.mock("~~/api/reader/comments", () => ({
	updateMyComment: mockUpdateMyComment,
	deleteMyComment: mockDeleteMyComment,
}));

// Blocked-reader suppression: stub the composable so a
// test can inject a blocked set and observe that the rows disappear from the
// rendered thread while unblocked rows stay.
const mockBlockedSet = ref(new Set<number>());
const mockLoadBlocked = vi.fn();
vi.mock("~~/composables/useBlockedReaderIds", () => ({
	useBlockedReaderIds: () => ({
		blockedReaderIds: mockBlockedSet,
		loadBlockedReaderIds: mockLoadBlocked,
	}),
}));

import CommentList from "~~/components/CommentList.vue";

// Mock comment data
const mockComments = {
	items: [
		{
			id: 1,
			post_id: 1,
			parent_id: null,
			nickname: "Alice",
			email: "alice@test.com",
			content: "This is a great post!",
			is_approved: true,
			ip_address: "127.0.0.1",
			created_at: "2024-01-15T10:30:00Z",
		},
		{
			id: 2,
			post_id: 1,
			parent_id: null,
			nickname: "Bob",
			email: "bob@test.com",
			content: "Thanks for sharing.",
			is_approved: true,
			ip_address: "127.0.0.1",
			created_at: "2024-02-20T14:00:00Z",
		},
	],
	total: 2,
	total_pages: 3,
	page: 1,
	limit: 20,
};

const mockEmptyComments = {
	items: [],
	total: 0,
	total_pages: 0,
	page: 1,
	limit: 20,
};

async function mountCommentList({
	comments = mockComments,
	pending = false,
	postId = 1,
	postSlug,
	attachToBody = false,
	getCommentsImpl,
	initialError = null,
}: {
	comments?: typeof mockComments | null;
	pending?: boolean;
	postId?: number;
	postSlug?: string;
	attachToBody?: boolean;
	/** Override the getComments mock (used by sort/pagination/deep-link walk). */
	getCommentsImpl?: (postId: number, page: number, limit: number, sort?: string) => Promise<any>;
	/** Error ref for the initial useComments fetch (initial-load failure). */
	initialError?: unknown;
} = {}) {
	const mockData = ref(comments ? { ...comments } : null);
	const errorRef = ref(initialError);
	const mockResult = {
		data: mockData,
		pending: ref(pending),
		error: errorRef,
		refresh: vi.fn(async () => {
			// A retry clears the error and repopulates with the mock payload,
			// mirroring how useFetch's refresh() settles a failed initial load.
			errorRef.value = null;
			mockData.value = comments ? { ...comments } : null;
		}),
	};

	mockFetchComments.mockReset().mockReturnValue(mockResult);
	// The imperative re-fetch (sort change / pagination) resolves with the
	// settled data object, which refreshList assigns straight to commentData.
	mockGetComments.mockReset();
	if (getCommentsImpl) mockGetComments.mockImplementation(getCommentsImpl);
	else mockGetComments.mockResolvedValue(comments ? { ...comments } : null);

	// The component uses `await useComments(...)` (via fetchComments' reactive
	// replacement) in <script setup>, making setup async. We wrap it in a
	// <Suspense> boundary, same pattern as the page tests (see slug.spec.ts,
	// search.spec.ts, etc.).
	const SuspenseWrapper: any = {
		components: { CommentList },
		template:
			"<Suspense>" +
			`<template #default><CommentList :post-id="${postId}"${postSlug ? ` post-slug="${postSlug}"` : ""} /></template>` +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};

	const wrapper = mount(SuspenseWrapper, {
		attachTo: attachToBody ? document.body : undefined,
		global: {
			stubs: {
				Icon: {
					template: '<svg class="iconstub" :data-icon="icon"></svg>',
					props: ["icon"],
				},
				// The verified-reader display name links to /readers/{id}
				//; stub NuxtLink so tests can assert the
				// href lands on the reader's public profile.
				NuxtLink: {
					template: '<a :href="to"><slot/></a>',
					props: ["to"],
				},
				// The shared ReaderAvatar; stub to the bare img so the
				// avatar assertions stay on the resolved <img src>.
				ReaderAvatar: {
					props: ["url", "name"],
					template: '<img v-if="url" :src="url" :alt="name || \'\'" />',
				},
			},
		},
	});

	await flushPromises();
	return { wrapper, mockData, mockResult };
}

describe("CommentList", () => {
	afterEach(() => {
		vi.restoreAllMocks();
	});

	describe("Section header", () => {
		it("renders the comment title with total count", async () => {
			const { wrapper } = await mountCommentList();
			expect(wrapper.text()).toContain("评论");
			expect(wrapper.text()).toContain("2");
		});

		it("renders section title even with zero comments", async () => {
			const { wrapper } = await mountCommentList({
				comments: mockEmptyComments,
			});
			expect(wrapper.text()).toContain("评论");
			expect(wrapper.text()).toContain("0");
		});

		it("makes the heading the #comments fragment target", async () => {
			const { wrapper } = await mountCommentList();
			const heading = wrapper.find("h2#comments");
			expect(heading.exists()).toBe(true);
			// tabindex -1 lets the browser move focus here when the article
			// header's 评论 link is followed, without adding a tab stop.
			expect(heading.attributes("tabindex")).toBe("-1");
		});

		it("offers a per-post comments RSS link when the post slug is provided", async () => {
			const { wrapper } = await mountCommentList({ postSlug: "my-post" });
			const link = wrapper.find('a[href="/rss/posts/my-post/comments.xml"]');
			expect(link.exists()).toBe(true);
			expect(link.attributes("type")).toBe("application/rss+xml");
			expect(link.text()).toContain("订阅评论 RSS");
		});
	});

	describe("Loading state", () => {
		it("renders loading skeletons when pending", async () => {
			const { wrapper } = await mountCommentList({
				pending: true,
				comments: null,
			});
			const skeletons = wrapper.findAll(".animate-pulse");
			expect(skeletons.length).toBeGreaterThan(0);
		});
	});

	describe("Empty state", () => {
		it("renders empty message when no comments", async () => {
			const { wrapper } = await mountCommentList({
				comments: mockEmptyComments,
			});
			expect(wrapper.text()).toContain("还没有评论");
		});

		it("prompts user to write first comment", async () => {
			const { wrapper } = await mountCommentList({
				comments: mockEmptyComments,
			});
			expect(wrapper.text()).toContain("发第一个评论");
		});
	});

	describe("Initial-load failure (deep-dive)", () => {
		it("renders a retryable error instead of the fake 'be the first' empty state", async () => {
			// A null data payload from a failed initial fetch must NOT fall through
			// to the "no comments yet" branch above an active form (a reader on a
			// flaky connection would believe a busy thread was empty).
			const { wrapper } = await mountCommentList({
				comments: null,
				initialError: new Error("offline"),
			});
			expect(wrapper.text()).toContain("评论加载失败，请稍后重试。");
			expect(wrapper.text()).not.toContain("还没有评论");
			// And it offers a retry to re-run the same initial fetch.
			const retry = wrapper.findAll("button").find((b) => b.text() === "重试");
			expect(retry).toBeDefined();
		});

		it("retry clears the error and re-renders the thread", async () => {
			// Keep the mock payload available so the retry's refresh() can
			// repopulate the list (the refresh impl restores the initial comments).
			const { wrapper } = await mountCommentList({
				comments: mockComments,
				initialError: new Error("offline"),
			});
			const retry = wrapper.findAll("button").find((b) => b.text() === "重试");
			expect(retry).toBeDefined();
			if (!retry) throw new Error("expected a retry button");
			await retry.trigger("click");
			await flushPromises();
			expect(wrapper.text()).not.toContain("评论加载失败，请稍后重试。");
			expect(wrapper.text()).toContain("Alice");
		});
	});

	describe("Comment rendering", () => {
		it("renders all comment items", async () => {
			const { wrapper } = await mountCommentList();
			expect(wrapper.text()).toContain("Alice");
			expect(wrapper.text()).toContain("Bob");
		});

		it("badges featured comments on top-level and reply rows", async () => {
			const featuredTop = { ...mockComments.items[0], is_featured: true };
			const featuredReply = {
				...mockComments.items[1],
				parent_id: featuredTop.id,
				is_featured: true,
			};
			const { wrapper } = await mountCommentList({
				comments: {
					...mockComments,
					items: [featuredTop, featuredReply],
				},
			});
			const badges = wrapper.findAll('[data-testid="comment-featured-badge"]');
			expect(badges).toHaveLength(2);
			expect(badges[0].text()).toContain("精选");
		});

		it("badges an author reply from the queue ", async () => {
			const authorReply = {
				...mockComments.items[0],
				nickname: "X-Blog",
				is_author_reply: true,
			};
			const { wrapper } = await mountCommentList({
				comments: {
					...mockComments,
					items: [authorReply, ...mockComments.items.slice(1)],
				},
			});
			expect(wrapper.text()).toContain("X-Blog");
			expect(wrapper.text()).toContain("作者"); // the reader-facing author badge
		});

		it("renders comment content", async () => {
			const { wrapper } = await mountCommentList();
			expect(wrapper.text()).toContain("This is a great post!");
			expect(wrapper.text()).toContain("Thanks for sharing.");
		});

		it("renders formatted dates", async () => {
			const { wrapper } = await mountCommentList();
			expect(wrapper.text()).toContain("2024");
		});

		it("renders quoted excerpts as escaped text with a parent-comment anchor", async () => {
			const quoted = {
				items: [
					{
						...mockComments.items[0],
						quote: "<script>window.__quote_xss=1</script> quoted text",
					},
					{
						...mockComments.items[1],
						parent_id: 1,
						quote: "quoted reply context",
					},
				],
				total: 2,
				total_pages: 1,
				page: 1,
				limit: 20,
			};
			const { wrapper } = await mountCommentList({ comments: quoted });
			const quotes = wrapper.findAll('[data-testid="comment-quote"]');
			expect(quotes.length).toBe(2);
			expect(quotes[0].text()).toContain("<script>window.__quote_xss=1</script> quoted text");
			expect((wrapper.element as HTMLElement).querySelector("script")).toBeNull();
			expect(quotes[1].find('a[href="#comment-1"]').exists()).toBe(true);
		});

		it("prefills the reply quote preview with the parent comment", async () => {
			const { wrapper } = await mountCommentList();
			const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!replyBtn) throw new Error("expected a reply button");
			await replyBtn.trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="comment-quote-preview"]').text()).toContain(
				"This is a great post!",
			);
		});

		it("links each timestamp to its own comment so a reply can be shared", async () => {
			const { wrapper } = await mountCommentList();
			const link = wrapper.find('li[id="comment-1"] a[href="#comment-1"]');
			expect(link.exists()).toBe(true);
			// The permalink's accessible name includes its visible date, so
			// label-in-name passes while the link purpose stays explicit.
			expect(link.attributes("aria-label")).toContain("2024");
			expect(link.attributes("aria-label")).toContain("指向该评论的链接");
			expect(link.text()).toContain("2024");
		});

		it("renders a #comment-<id> anchor on every comment ", async () => {
			const { wrapper } = await mountCommentList();
			expect(wrapper.find('li[id="comment-1"]').exists()).toBe(true);
			expect(wrapper.find('li[id="comment-2"]').exists()).toBe(true);
		});

		it("scrolls to the #comment-<id> anchor on mount when the hash matches", async () => {
			const original = Element.prototype.scrollIntoView;
			const scrollIntoView = vi.fn();
			Element.prototype.scrollIntoView =
				scrollIntoView as unknown as typeof Element.prototype.scrollIntoView;
			window.history.replaceState(null, "", "/posts/x#comment-2");
			expect(window.location.hash).toBe("#comment-2");
			try {
				await mountCommentList({ attachToBody: true });
				const target = document.getElementById("comment-2");
				expect(target).toBeTruthy();
				expect(target?.getAttribute("tabindex")).toBe("-1");
				expect(scrollIntoView).toHaveBeenCalledTimes(1);
				// The viewport is not enough: focus follows the permalink target.
				expect(document.activeElement).toBe(target);
			} finally {
				Element.prototype.scrollIntoView = original;
				window.history.replaceState(null, "", "/");
			}
		});

		it("walks to the comment's page when it is beyond page 1 (deep-dive fix)", async () => {
			const original = Element.prototype.scrollIntoView;
			const scrollIntoView = vi.fn();
			Element.prototype.scrollIntoView =
				scrollIntoView as unknown as typeof Element.prototype.scrollIntoView;
			window.history.replaceState(null, "", "/posts/x#comment-99");

			// Page 1 (already loaded) doesn't contain it; page 2 does.
			const p1 = {
				items: [{ ...mockComments.items[0] }],
				total: 21,
				total_pages: 2,
				page: 1,
				limit: 20,
			};
			const p2 = {
				items: [
					{
						id: 99,
						post_id: 1,
						parent_id: null,
						nickname: "Deeplink",
						email: "dl@x.com",
						content: "past page 1",
						is_approved: true,
						created_at: "2024-03-01T10:00:00Z",
					},
				],
				total: 21,
				total_pages: 2,
				page: 2,
				limit: 20,
			};
			try {
				await mountCommentList({
					comments: p1,
					attachToBody: true,
					getCommentsImpl: () => Promise.resolve(p2),
				});
				await vi.waitFor(() => {
					expect(scrollIntoView).toHaveBeenCalledTimes(1);
				});
				// The walk exercised the imperative fetch (getComments) for page 2.
				expect(mockGetComments).toHaveBeenCalled();
			} finally {
				Element.prototype.scrollIntoView = original;
				window.history.replaceState(null, "", "/");
			}
		});

		it("does not scroll when the hash is not a comment deep-link", async () => {
			const original = Element.prototype.scrollIntoView;
			const scrollIntoView = vi.fn();
			Element.prototype.scrollIntoView =
				scrollIntoView as unknown as typeof Element.prototype.scrollIntoView;
			window.history.replaceState(null, "", "/posts/x#some-other-anchor");
			try {
				await mountCommentList({ attachToBody: true });
				expect(scrollIntoView).not.toHaveBeenCalled();
			} finally {
				Element.prototype.scrollIntoView = original;
				window.history.replaceState(null, "", "/");
			}
		});

		it("renders each comment in a list item", async () => {
			const { wrapper } = await mountCommentList();
			const items = wrapper.findAll("li");
			expect(items.length).toBeGreaterThanOrEqual(2);
		});
	});

	describe("Markdown rendering ", () => {
		it("renders comment markdown as HTML (code block, bold, line breaks)", async () => {
			const mdComments = {
				items: [
					{
						id: 1,
						post_id: 1,
						parent_id: null,
						nickname: "U",
						email: "u@x.com",
						content: "Line one\nLine two\n\n**bold** and `code`\n\n```ts\nconst x = 1;\n```",
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-01-15T10:30:00Z",
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			};
			const { wrapper } = await mountCommentList({ comments: mdComments });
			expect(wrapper.find(".comment-body pre code").exists()).toBe(true);
			expect(wrapper.find(".comment-body strong").exists()).toBe(true);
			expect(wrapper.find(".comment-body br").exists()).toBe(true); // breaks: true keeps newlines
		});

		it("strips script tags and event handlers from comment HTML (XSS-safe)", async () => {
			const xssComments = {
				items: [
					{
						id: 2,
						post_id: 1,
						parent_id: null,
						nickname: "X",
						email: "x@x.com",
						content:
							'hello <script>window.__xss=1</script> <img src=x onerror="alert(1)"> [click](javascript:alert(1))',
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-01-15T10:30:00Z",
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			};
			const { wrapper } = await mountCommentList({ comments: xssComments });
			expect(wrapper.find(".comment-body script").exists()).toBe(false);
			expect((wrapper.element as HTMLElement).querySelector("script")).toBeNull();
			expect(wrapper.find("[onerror]").exists()).toBe(false);
			// javascript: links are neutralized by the sanitizer.
			expect((wrapper.element as HTMLElement).querySelector('a[href^="javascript:"]')).toBeNull();
		});
	});

	describe("Syntax highlighting ", () => {
		it("tokenizes fenced code blocks in comment bodies with highlight.js", async () => {
			const codeComments = {
				items: [
					{
						id: 3,
						post_id: 1,
						parent_id: null,
						nickname: "Snippy",
						email: "s@x.com",
						content: "```ts\nconst x = 1;\n```",
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-01-15T10:30:00Z",
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			};
			const { wrapper } = await mountCommentList({ comments: codeComments });
			// Highlight loads the lazy highlight.js bundle asynchronously after
			// mount + DOMPurify upgrade, so poll for the token spans.
			await vi.waitFor(() => {
				const code = wrapper.find(".comment-body pre code.language-ts");
				expect(code.exists()).toBe(true);
				// `const` is a keyword in the typescript grammar — its token
				// span only exists once highlighting has run.
				expect(code.find(".hljs-keyword").exists()).toBe(true);
			});
			// The highlighted HTML still carries the escaped source (no live tags).
			expect(wrapper.find(".comment-body pre code.language-ts").text()).toContain("const x = 1;");
		});

		it("keeps unknown-language blocks as plain escaped text (no highlight error)", async () => {
			const plainComments = {
				items: [
					{
						id: 4,
						post_id: 1,
						parent_id: null,
						nickname: "Plain",
						email: "p@x.com",
						content: "```weirdlang\nsudo rm -rf /\n```",
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-01-15T10:30:00Z",
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			};
			const { wrapper } = await mountCommentList({ comments: plainComments });
			await vi.waitFor(() => {
				expect(wrapper.find(".comment-body pre code").exists()).toBe(true);
			});
			// highlightCode falls back to escaped plain text; the raw source is
			// still visible (no highlight.js failure, no raw HTML).
			expect(wrapper.find(".comment-body pre code").text()).toContain("sudo rm -rf /");
			expect(wrapper.find(".comment-body pre code .hljs-keyword").exists()).toBe(false);
		});
	});

	describe("Comment likes ", () => {
		beforeEach(() => {
			localStorage.clear();
			mockLikeComment.mockReset();
		});

		it("renders the like count for each comment and likes on click", async () => {
			const comment = mockComments.items[0];
			mockLikeComment.mockResolvedValue({ ...comment, likes: 3 });
			const { wrapper } = await mountCommentList();

			const likeButton = wrapper.find(`#comment-${comment.id} .comment-like`);
			expect(likeButton.exists()).toBe(true);
			// initial count is 0 (no likes on the mock data)
			expect(likeButton.get(".like-count").text()).toBe("0");

			await likeButton.trigger("click");
			await flushPromises();
			expect(mockLikeComment).toHaveBeenCalledWith(comment.id);
			expect(likeButton.get(".like-count").text()).toBe("3");
			expect(localStorage.getItem("liked-comments:1")).toBe("1");
		});

		it("does not re-like a comment the visitor already liked (dedup)", async () => {
			const comment = { ...mockComments.items[0], likes: 7 };
			localStorage.setItem("liked-comments:1", "1");
			mockLikeComment.mockResolvedValue({ ...comment, likes: 8 });
			// Seed the rendered row with the already-liked count (7).
			const { wrapper } = await mountCommentList({
				comments: { ...mockComments, items: [comment] },
			});

			const likeButton = wrapper.find(`#comment-${comment.id} .comment-like`);
			// Already-liked button is marked and has the stored count.
			expect(likeButton.attributes("aria-pressed")).toBe("true");
			expect(likeButton.get(".like-count").text()).toBe("7");
			await likeButton.trigger("click");
			await flushPromises();
			// Dedup short-circuits before hitting the API; count stays 7.
			expect(mockLikeComment).not.toHaveBeenCalled();
			expect(likeButton.get(".like-count").text()).toBe("7");
		});

		it("shows a friendly error when liking fails", async () => {
			const comment = mockComments.items[0];
			mockLikeComment.mockRejectedValue(new Error("boom"));
			const { wrapper } = await mountCommentList();

			await wrapper.find(`#comment-${comment.id} .comment-like`).trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("点赞失败");
			expect(localStorage.getItem("liked-comments:1")).toBeNull();
		});
	});

	describe("Comment edit/delete by author ", () => {
		const ownReader = { id: 7, display_name: "Me" };
		const ownComments = {
			items: [
				{
					id: 50,
					post_id: 1,
					parent_id: null,
					nickname: "Me",
					content: "my original comment",
					is_approved: true,
					ip_address: "127.0.0.1",
					likes: 0,
					created_at: "2024-01-15T10:30:00Z",
					edited_at: null,
					reader: ownReader,
				},
			],
			total: 1,
			total_pages: 1,
			page: 1,
			limit: 20,
		};

		beforeEach(() => {
			localStorage.clear();
			localStorage.setItem("reader_token", "reader.jwt");
			localStorage.setItem(
				"reader_profile",
				JSON.stringify({ id: 7, email: "me@x.com", display_name: "Me", created_at: null }),
			);
			mockUpdateMyComment.mockReset();
			mockDeleteMyComment.mockReset();
		});

		it("shows Edit/Delete only on the reader's own comments", async () => {
			const { wrapper } = await mountCommentList();
			// With the signed-in reader (id 7) and no own comment in the seeded
			// data, no edit/delete controls render.
			expect(wrapper.find(".comment-edit").exists()).toBe(false);

			// When the seeded comment belongs to the reader, the controls appear.
			const { wrapper: w2 } = await mountCommentList({ comments: ownComments });
			expect(w2.find(".comment-edit").exists()).toBe(true);
			expect(w2.find(".comment-delete").exists()).toBe(true);
		});

		it("edits content and shows an edited marker", async () => {
			// Auto-approve tier (is_approved stays true): the edit republishes
			// immediately. The list refetches after save (server truth), so the
			// refetch must return the edited row for it to stay visible.
			const edited = {
				...ownComments.items[0],
				content: "my edited body",
				edited_at: "2024-02-01T00:00:00Z",
				is_approved: true,
			};
			const editedList = { ...ownComments, items: [edited] };
			mockUpdateMyComment.mockResolvedValue(edited);
			const { wrapper } = await mountCommentList({
				comments: ownComments,
				getCommentsImpl: () => Promise.resolve(editedList),
			});

			await wrapper.find(".comment-edit").trigger("click");
			await flushPromises();
			const textarea = wrapper.find("textarea");
			expect(textarea.exists()).toBe(true);
			await textarea.setValue("my edited body");
			const saveBtn = wrapper.findAll("button").find((b) => b.text() === "保存");
			expect(saveBtn).toBeDefined();
			await saveBtn?.trigger("click");
			await flushPromises();

			expect(mockUpdateMyComment).toHaveBeenCalledWith(50, "my edited body");
			expect(wrapper.text()).toContain("my edited body");
			expect(wrapper.text()).toContain("已编辑");
		});

		it("tells the author an edit re-entered moderation (awaiting review)", async () => {
			// Moderated deployment (AUTO_APPROVE off — the default): the backend
			// resets is_approved, so the edited text leaves the public thread. The
			// refetch returns the row WITHOUT is_approved (list only serves approved
			// comments), and the reader must get an explicit "awaiting review"
			// acknowledgement instead of believing the edit is live.
			const updated = {
				...ownComments.items[0],
				content: "my edited body",
				edited_at: "2024-02-01T00:00:00Z",
				is_approved: false,
			};
			mockUpdateMyComment.mockResolvedValue(updated);
			const remaining = { ...ownComments, items: [], total: 0, total_pages: 1 };
			const { wrapper } = await mountCommentList({
				comments: ownComments,
				getCommentsImpl: () => Promise.resolve(remaining),
			});

			await wrapper.find(".comment-edit").trigger("click");
			await flushPromises();
			const textarea = wrapper.find("textarea");
			await textarea.setValue("my edited body");
			const saveBtn = wrapper.findAll("button").find((b) => b.text() === "保存");
			await saveBtn?.trigger("click");
			await flushPromises();

			expect(mockUpdateMyComment).toHaveBeenCalledWith(50, "my edited body");
			// The awaiting-review acknowledgement is shown — not a silent refresh
			// that merely drops the row.
			expect(wrapper.text()).toContain("等待审核");
		});

		it("shows a saving state on the inline edit Save while the update is in flight", async () => {
			// An unresolved promise keeps the edit in the saving state so the
			// pending affordance is observable — a disabled-looking Save with no
			// spinner was indistinguishable from a dead click.
			let resolveUpdate: ((v: (typeof ownComments.items)[0]) => void) | undefined;
			mockUpdateMyComment.mockImplementation(() => new Promise((res) => (resolveUpdate = res)));
			const { wrapper } = await mountCommentList({ comments: ownComments });

			await wrapper.find(".comment-edit").trigger("click");
			await flushPromises();
			const textarea = wrapper.find("textarea");
			await textarea.setValue("my edited body");
			const saveBtn = wrapper.findAll("button").find((b) => b.text() === "保存");
			await saveBtn?.trigger("click");
			await flushPromises();

			// After the click, the button flips to a "保存中…" label with a spinner.
			const savingBtn = wrapper.findAll("button").find((b) => b.text() === "保存中…");
			expect(savingBtn).toBeDefined();
			expect(savingBtn?.attributes("disabled")).toBeDefined();
			expect(savingBtn?.find("[data-testid='comment-edit-save-spinner']").exists()).toBe(true);

			// Once the update resolves the edit box closes and the label returns.
			resolveUpdate?.(ownComments.items[0] as never);
			await flushPromises();
			expect(wrapper.findAll("button").find((b) => b.text() === "保存中…")).toBeUndefined();
		});

		it("deletes a comment after confirmation", async () => {
			mockDeleteMyComment.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);
			try {
				const { wrapper } = await mountCommentList({ comments: ownComments });
				await wrapper.find(".comment-delete").trigger("click");
				await flushPromises();
				expect(mockDeleteMyComment).toHaveBeenCalledWith(50);
			} finally {
				vi.unstubAllGlobals();
			}
		});

		it("does not delete when the confirmation is dismissed", async () => {
			mockDeleteMyComment.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => false);
			try {
				const { wrapper } = await mountCommentList({ comments: ownComments });
				await wrapper.find(".comment-delete").trigger("click");
				await flushPromises();
				expect(mockDeleteMyComment).not.toHaveBeenCalled();
			} finally {
				vi.unstubAllGlobals();
			}
		});
	});

	describe("Comment flag/report ", () => {
		beforeEach(() => {
			localStorage.clear();
			mockFlagComment.mockReset();
		});

		it("flags a comment and marks it locally", async () => {
			mockFlagComment.mockResolvedValue({ comment_id: 1, flags: 1, is_new: true });
			const { wrapper } = await mountCommentList();
			const flagBtn = wrapper.find("#comment-1 .comment-flag");
			expect(flagBtn.exists()).toBe(true);
			await flagBtn.trigger("click");
			await flushPromises();
			expect(mockFlagComment).toHaveBeenCalledWith(1);
			expect(localStorage.getItem("flagged-comments:1")).toBe("1");
			expect(wrapper.find("#comment-1 .comment-flag").text()).toContain("已举报");
		});

		it("does not flag a comment already flagged by this browser", async () => {
			localStorage.setItem("flagged-comments:1", "1");
			const { wrapper } = await mountCommentList();
			await wrapper.find("#comment-1 .comment-flag").trigger("click");
			await flushPromises();
			expect(mockFlagComment).not.toHaveBeenCalled();
		});
	});

	describe("Comment sort ", () => {
		it("renders a sort dropdown once there are comments", async () => {
			const { wrapper } = await mountCommentList();
			expect(wrapper.find("select#comment-sort").exists()).toBe(true);
		});

		it("does not render the sort dropdown when there are no comments", async () => {
			const { wrapper } = await mountCommentList({
				comments: mockEmptyComments,
			});
			expect(wrapper.find("select#comment-sort").exists()).toBe(false);
		});

		it("shows the three sort options (newest, oldest, most helpful)", async () => {
			const { wrapper } = await mountCommentList();
			const options = wrapper.findAll("select#comment-sort option");
			expect(options.map((o) => o.attributes("value"))).toEqual(["newest", "oldest", "likes"]);
		});

		it("re-fetches with the selected sort and resets to page 1", async () => {
			const { wrapper } = await mountCommentList();
			const select = wrapper.find("select#comment-sort");
			await select.setValue("likes");
			await flushPromises();
			expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "likes", "");
		});
	});

	describe("Search inside the thread ", () => {
		it("debounced keyword input re-fetches with q and resets to page 1", async () => {
			vi.useFakeTimers();
			try {
				// The re-fetch resolves with a filtered payload so we can assert
				// the committed request carries the term.
				mockGetComments.mockResolvedValue({
					items: [],
					total: 0,
					total_pages: 1,
					page: 1,
					limit: 20,
				});
				const { wrapper } = await mountCommentList();

				const input = wrapper.find("input#comment-search");
				await input.setValue("Docker");
				vi.advanceTimersByTime(350);
				await flushPromises();

				// q rides the imperative re-fetch after the debounce.
				expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "newest", "Docker");
			} finally {
				vi.useRealTimers();
			}
		});

		it("clearing the box restores the unfiltered thread", async () => {
			vi.useFakeTimers();
			try {
				mockGetComments.mockResolvedValue({
					items: [],
					total: 0,
					total_pages: 1,
					page: 1,
					limit: 20,
				});
				const { wrapper } = await mountCommentList();
				const input = wrapper.find("input#comment-search");

				await input.setValue("Docker");
				vi.advanceTimersByTime(350);
				await flushPromises();
				expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "newest", "Docker");

				// Clear button empties the box and re-fetches without q (the test
				// environment renders zh locale, so the label is the Chinese copy).
				const clear = wrapper.find("button[aria-label='清除搜索']");
				expect(clear.exists()).toBe(true);
				await clear.trigger("click");
				await flushPromises();
				expect(input.element as HTMLInputElement).toHaveProperty("value", "");
				expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "newest", "");
			} finally {
				vi.useRealTimers();
			}
		});

		it("hides the search controls when there are no comments", async () => {
			const { wrapper } = await mountCommentList({ comments: mockEmptyComments });
			expect(wrapper.find("input#comment-search").exists()).toBe(false);
		});

		it("clears the pending search debounce on unmount (no delayed re-fetch after teardown)", async () => {
			// The 350ms thread-search debounce must be cancelled when the thread
			// unmounts (SPA navigation / page turn). Without that, a query typed
			// just before leaving still fires applyQuery() against a dismantled
			// list — re-fetching the whole thread for a reader who is no longer
			// on the page (wasted server call, same hygiene as history/liked/
			// comments which clear their search debounce on unmount).
			vi.useFakeTimers();
			try {
				mockGetComments.mockResolvedValue({
					items: [],
					total: 0,
					total_pages: 1,
					page: 1,
					limit: 20,
				});
				const { wrapper } = await mountCommentList();
				const callsBefore = mockGetComments.mock.calls.length;

				const input = wrapper.find("input#comment-search");
				await input.setValue("Docker");
				// Leave before the 350ms debounce elapses.
				wrapper.unmount();
				await vi.advanceTimersByTime(400);
				await flushPromises();

				// No re-fetch fires after teardown: the debounce was cleared with
				// the component instead of triggering applyQuery's fetch.
				expect(mockGetComments.mock.calls.length).toBe(callsBefore);
			} finally {
				vi.useRealTimers();
			}
		});
	});

	describe("Comment surfacing ", () => {
		const parentComment = {
			id: 5,
			post_id: 1,
			parent_id: null,
			nickname: "Parent",
			content: "top-level with likes",
			is_approved: true,
			created_at: "2024-01-01T00:00:00Z",
		};

		it("surfaces a reply posted under the most-helpful sort even though its parent is on page 1 ", async () => {
			// The new reply (0 likes) sorts to the TAIL of a most-helpful
			// thread, not page 1. Pre-fix handleReplied jumped to page 1 for
			// every non-oldest sort and — because the parent WAS on page 1 —
			// skipped the page-walk, so the reply was nowhere on screen (silent
			// failure inviting a double post). It must target the tail page and
			// walk to the row.
			vi.useFakeTimers();
			const original = Element.prototype.scrollIntoView;
			const scrollIntoView = vi.fn();
			Element.prototype.scrollIntoView =
				scrollIntoView as unknown as typeof Element.prototype.scrollIntoView;
			let wrapper: VueWrapper | null = null;
			try {
				const newReply = {
					id: 30,
					post_id: 1,
					parent_id: 5,
					nickname: "Replier",
					content: "brand new reply",
					is_approved: true,
					created_at: "2024-03-01T00:00:00Z",
				};
				const page1 = { items: [parentComment], total: 2, total_pages: 3, page: 1, limit: 20 };
				const page3 = { items: [newReply], total: 2, total_pages: 3, page: 3, limit: 20 };
				mockCreateComment.mockResolvedValue(newReply);

				({ wrapper } = await mountCommentList({
					comments: page1,
					attachToBody: true,
					getCommentsImpl: async (_postId, page) =>
						page === 1 ? page1 : page === 3 ? page3 : { items: [], ...page1, page },
				}));

				// Switch to most-helpful and reply to the page-1 comment.
				await wrapper.find("select#comment-sort").setValue("likes");
				await flushPromises();
				const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
				expect(replyBtn).toBeDefined();
				await replyBtn?.trigger("click");
				await flushPromises();

				// Anonymous reply: fill the inline form and submit.
				await wrapper.find('input[autocomplete="nickname"]').setValue("Replier");
				await wrapper.find('input[autocomplete="email"]').setValue("r@example.com");
				await wrapper.find("textarea").setValue("brand new reply");
				await wrapper.find("form").trigger("submit.prevent");
				await flushPromises();

				// The surfacing targets the LAST page for a 0-like tail comment…
				expect(mockGetComments.mock.calls.some((c) => c[1] === 3)).toBe(true);
				// …renders the new reply…
				expect(wrapper.text()).toContain("brand new reply");
				// …and scrolls to its anchor.
				expect(scrollIntoView).toHaveBeenCalled();
			} finally {
				wrapper?.unmount();
				vi.useRealTimers();
				Element.prototype.scrollIntoView = original;
			}
		});

		it("surfaceComment under newest jumps to page 1 and scrolls the fresh comment (regression guard)", async () => {
			const original = Element.prototype.scrollIntoView;
			const scrollIntoView = vi.fn();
			Element.prototype.scrollIntoView =
				scrollIntoView as unknown as typeof Element.prototype.scrollIntoView;
			try {
				const fresh = {
					...parentComment,
					id: 40,
					nickname: "Newcomer",
					content: "just posted",
					created_at: "2024-04-01T00:00:00Z",
				};
				const page1 = { items: [fresh], total: 1, total_pages: 1, page: 1, limit: 20 };
				const { wrapper } = await mountCommentList({
					comments: page1,
					attachToBody: true,
					getCommentsImpl: async () => page1,
				});
				const list = wrapper.findComponent(CommentList);
				await (
					list.vm as unknown as { surfaceComment: (c: unknown) => Promise<void> }
				).surfaceComment(fresh);
				await flushPromises();
				expect(wrapper.text()).toContain("just posted");
				expect(scrollIntoView).toHaveBeenCalled();
			} finally {
				Element.prototype.scrollIntoView = original;
			}
		});
	});

	describe("Refresh failures + page drain ", () => {
		it("surfaces a sort-refresh failure with a working retry instead of staying silent", async () => {
			const { wrapper } = await mountCommentList();
			mockGetComments.mockRejectedValueOnce(new Error("network down"));
			const select = wrapper.find("select#comment-sort");
			await select.setValue("likes");
			await flushPromises();

			// The failure renders a visible, retryable banner (previously the
			// void refreshList() rejection was silent and the UI never moved).
			expect(wrapper.text()).toContain("评论刷新失败，请重试。");

			mockGetComments.mockResolvedValueOnce({ ...mockComments, page: 1 });
			const retry = wrapper.findAll("button").find((b) => b.text() === "重试");
			expect(retry).toBeDefined();
			await retry?.trigger("click");
			await flushPromises();
			expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "likes", "");
			expect(wrapper.text()).not.toContain("评论刷新失败，请重试。");
		});

		it("clamps back to the last valid page after deleting the only comment on it", async () => {
			// Deleting the last comment of the LAST page must not drop the list
			// into the misleading "No comments yet — be the first!" empty state:
			// refresh sees an empty page under a non-zero total and clamps to
			// the last valid page.
			const ownReader = { id: 7, display_name: "Me" };
			const page1Data = {
				items: [
					{
						id: 80,
						post_id: 1,
						parent_id: null,
						nickname: "Someone",
						content: "first page comment",
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-01-10T10:00:00Z",
					},
				],
				total: 5,
				total_pages: 2,
				page: 1,
				limit: 20,
			};
			const page2Data = {
				items: [
					{
						id: 90,
						post_id: 1,
						parent_id: null,
						nickname: "Me",
						content: "my last comment",
						is_approved: true,
						ip_address: "127.0.0.1",
						likes: 0,
						created_at: "2024-01-15T10:30:00Z",
						edited_at: null,
						reader: ownReader,
					},
				],
				total: 5,
				total_pages: 2,
				page: 2,
				limit: 20,
			};
			const drainedPage2 = { items: [], total: 4, total_pages: 1, page: 2, limit: 20 };
			const clampedPage1 = { items: page1Data.items, total: 4, total_pages: 1, page: 1, limit: 20 };

			localStorage.setItem("reader_token", "reader.jwt");
			localStorage.setItem(
				"reader_profile",
				JSON.stringify({ id: 7, email: "me@x.com", display_name: "Me", created_at: null }),
			);
			mockDeleteMyComment.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);

			const { wrapper } = await mountCommentList({ comments: page1Data });
			mockGetComments.mockResolvedValueOnce(page2Data);
			await wrapper.findAll("nav button")[1].trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("my last comment");

			mockGetComments.mockResolvedValueOnce(drainedPage2).mockResolvedValueOnce(clampedPage1);
			await wrapper.find(".comment-delete").trigger("click");
			await flushPromises();

			expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "newest", "");
			expect(wrapper.text()).toContain("first page comment");
			expect(wrapper.text()).not.toContain("还没有评论，来发第一个评论吧！");
			vi.unstubAllGlobals();
		});
	});

	describe("Pagination", () => {
		it("renders pagination when total_pages > 1", async () => {
			const { wrapper } = await mountCommentList();
			const nav = wrapper.find("nav");
			expect(nav.exists()).toBe(true);
		});

		it("does NOT render pagination when only 1 page", async () => {
			const { wrapper } = await mountCommentList({
				comments: { ...mockComments, total_pages: 1 },
			});
			const nav = wrapper.find("nav");
			expect(nav.exists()).toBe(false);
		});

		it("renders page buttons", async () => {
			const { wrapper } = await mountCommentList();
			const buttons = wrapper.findAll("nav button");
			expect(buttons.length).toBe(3);
		});

		it("highlights current page button", async () => {
			const { wrapper } = await mountCommentList();
			const buttons = wrapper.findAll("nav button");
			expect(buttons[0].classes()).toContain("bg-blue-600");
		});

		it("calls getComments when clicking a page button", async () => {
			const { wrapper } = await mountCommentList();
			const buttons = wrapper.findAll("nav button");
			await buttons[1].trigger("click");
			await flushPromises();

			expect(mockGetComments).toHaveBeenCalledTimes(1);
			expect(mockGetComments).toHaveBeenLastCalledWith(1, 2, 20, "newest", "");
		});

		it("offers first/last + ellipsis far-page affordance ", async () => {
			const { wrapper } = await mountCommentList({
				comments: { ...mockComments, total_pages: 10 },
			});
			const texts = wrapper.findAll("nav button").map((b) => b.text());
			// first page, current window, ellipsis, last page — jumpable directly
			expect(texts[0]).toBe("1");
			expect(texts).toContain("…");
			expect(texts[texts.length - 1]).toBe("10");

			const lastBtn = wrapper.findAll("nav button").find((b) => b.text() === "10");
			expect(lastBtn).toBeDefined();
			if (!lastBtn) throw new Error("last-page button not rendered");
			await lastBtn.trigger("click");
			await flushPromises();
			expect(mockGetComments).toHaveBeenLastCalledWith(1, 10, 20, "newest", "");
		});

		it("shows an in-flight spinner while a pagination refetch runs ", async () => {
			let resolvePage!: (v: unknown) => void;
			const { wrapper } = await mountCommentList();
			mockGetComments.mockImplementationOnce(() => new Promise((r) => (resolvePage = r)) as never);
			const buttons = wrapper.findAll("nav button");
			await buttons[1].trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-icon="lucide:loader-2"]').exists()).toBe(true);

			resolvePage({ ...mockComments, page: 2 });
			await flushPromises();
			expect(wrapper.find('[data-icon="lucide:loader-2"]').exists()).toBe(false);
		});
	});

	describe("No pagination when total_pages is 0", () => {
		it("does not render nav when total_pages is 0", async () => {
			const { wrapper } = await mountCommentList({
				comments: mockEmptyComments,
			});
			const nav = wrapper.find("nav");
			expect(nav.exists()).toBe(false);
		});
	});

	describe("Stale-response race (deep-dive)", () => {
		it("does not let a slow earlier page overwrite a newer one in the list", async () => {
			// Rapid page clicks (page 3 then page 4) put two fetches in flight; if
			// the earlier page-3 response resolves LAST, it must be ignored —
			// otherwise the list shows page-3 comments while pagination highlights
			// page 4 (the old guard only covered the error banner/refreshing, not
			// the data assignment itself).
			let resolvePage3!: (v: unknown) => void;
			let resolvePage4!: (v: unknown) => void;
			const { wrapper } = await mountCommentList({
				comments: { ...mockComments, total_pages: 4, total: 80 },
			});
			const buttons = wrapper.findAll("nav button");
			expect(buttons.length).toBe(4);

			mockGetComments
				.mockImplementationOnce(() => new Promise((r) => (resolvePage3 = r)) as never)
				.mockImplementationOnce(() => new Promise((r) => (resolvePage4 = r)) as never);
			await buttons[2].trigger("click"); // page 3 — hangs
			await buttons[3].trigger("click"); // page 4 — hangs, newest intent
			expect(mockGetComments).toHaveBeenCalledTimes(2);

			// Page 4 resolves first; the newer page owns the list.
			resolvePage4({
				...mockComments,
				total: 80,
				total_pages: 4,
				page: 4,
				items: [{ ...mockComments.items[0], id: 40, content: "PAGE4-ITEM" }],
			});
			await flushPromises();

			// The slow page-3 response finally lands — it must NOT overwrite page 4.
			resolvePage3({
				...mockComments,
				total: 80,
				total_pages: 4,
				page: 3,
				items: [{ ...mockComments.items[0], id: 30, content: "PAGE3-ITEM" }],
			});
			await flushPromises();

			expect(wrapper.text()).toContain("PAGE4-ITEM");
			expect(wrapper.text()).not.toContain("PAGE3-ITEM");
			expect(buttons[3].classes()).toContain("bg-blue-600");
			expect(buttons[2].classes()).not.toContain("bg-blue-600");
		});
	});

	describe("Reply on a far page jumps to the new comment ", () => {
		it("moves to page 1 and re-fetches when a new comment is submitted from page 2+", async () => {
			// A reader replying from page 2 under the default newest sort: the new
			// comment (newest created_at) lands on page 1, so refreshing the current
			// page left their post off-screen — reading as a silent failure and
			// inviting a double-post. handleReplied must jump to page 1 (oldest
			// sort to the last page) and re-fetch so the new row renders.
			const page2 = { ...mockComments, page: 2, items: [{ ...mockComments.items[0], id: 21 }] };
			const page1WithNew = {
				items: [{ ...mockComments.items[0], id: 99, content: "MY-NEW-REPLY" }],
				page: 1,
				total: 21,
				total_pages: 2,
				limit: 20,
			};
			const fetchCalls: Array<[number, number, string]> = [];
			const impl = async (_id: number, page: number, _limit?: number, sort?: string) => {
				fetchCalls.push([_id, page, sort ?? "newest"]);
				return page === 2 ? { ...page2 } : { ...page1WithNew };
			};

			const { wrapper } = await mountCommentList({
				comments: { ...mockComments, total: 21, total_pages: 2 },
				getCommentsImpl: impl as never,
			});

			// Navigate to page 2 (replying context).
			const buttons = wrapper.findAll("nav button");
			await buttons[1].trigger("click");
			await flushPromises();
			expect(fetchCalls.at(-1)?.[1]).toBe(2);

			// A new comment is submitted from this page — handleReplied must jump
			// back to page 1 to reveal it.
			const vm = wrapper.findComponent(CommentList).vm as unknown as {
				handleReplied: (c: { id: number; parent_id?: number | null } | undefined) => Promise<void>;
			};
			await vm.handleReplied({ id: 99, parent_id: null });
			await flushPromises();

			expect(fetchCalls.at(-1)?.[1]).toBe(1);
			expect(fetchCalls.at(-1)?.[0]).toBe(1);
			expect(wrapper.text()).toContain("MY-NEW-REPLY");
		});
	});

	describe("Threaded replies", () => {
		const threadedComments = {
			items: [
				{
					id: 1,
					post_id: 1,
					parent_id: null,
					nickname: "Alice",
					email: "alice@test.com",
					content: "Top-level comment",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-15T10:30:00Z",
				},
				{
					id: 2,
					post_id: 1,
					parent_id: 1,
					nickname: "Bob",
					email: "bob@test.com",
					content: "A reply to Alice",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-16T10:30:00Z",
				},
				{
					id: 3,
					post_id: 1,
					parent_id: null,
					nickname: "Carol",
					email: "carol@test.com",
					content: "Another top-level",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-17T10:30:00Z",
				},
			],
			total: 3,
			total_pages: 1,
			page: 1,
			limit: 20,
		};

		it("shows a Reply button on each top-level comment", async () => {
			const { wrapper } = await mountCommentList({ comments: threadedComments });
			expect(wrapper.text()).toContain("回复");
		});

		it("renders replies nested under their parent (not as top-level)", async () => {
			const { wrapper } = await mountCommentList({ comments: threadedComments });
			expect(wrapper.text()).toContain("A reply to Alice");
			// Both top-level comments are anchors of list items; the reply is
			// nested inside Alice's li.
			const aliceLi = wrapper.findAll("li").find((li) => li.text().includes("Top-level comment"));
			expect(aliceLi).toBeDefined();
			expect(aliceLi?.text()).toContain("A reply to Alice");
		});

		it("does not render a top-level li for a reply", async () => {
			const { wrapper } = await mountCommentList({ comments: threadedComments });
			// Reply content should only appear once (nested), not as its own item
			const replyOccurrences = wrapper.text().split("A reply to Alice").length - 1;
			expect(replyOccurrences).toBe(1);
		});

		it("opens an inline reply form when Reply is clicked", async () => {
			const { wrapper } = await mountCommentList({ comments: threadedComments });
			const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			expect(replyBtn).toBeDefined();
			if (!replyBtn) throw new Error("expected a reply button");
			await replyBtn.trigger("click");
			await flushPromises();
			// CommentForm is mocked at the module level in a sibling spec, but
			// here the real CommentForm renders; at minimum a textarea appears.
			expect(wrapper.find("textarea").exists()).toBe(true);
			expect(wrapper.text()).toContain("正在回复");
		});
	});

	describe("Reply draft protection (deep-dive)", () => {
		// Regression: the old discard-confirm lived in CommentForm's parentId
		// watch, but every reply form is a FRESH instance mounted inside
		// `v-if="replyTo?.id === comment.id"` — re-targeting unmounts it before
		// the watch can fire, so a draft vanished silently. The guard now lives
		// in CommentList on the transition itself.
		const comments = {
			items: [
				{
					id: 1,
					post_id: 1,
					parent_id: null,
					nickname: "Alice",
					email: "alice@test.com",
					content: "Top-level comment",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-15T10:30:00Z",
				},
				{
					id: 2,
					post_id: 1,
					parent_id: 1,
					nickname: "Bob",
					email: "bob@test.com",
					content: "A reply to Alice",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-16T10:30:00Z",
				},
				{
					id: 3,
					post_id: 1,
					parent_id: null,
					nickname: "Carol",
					email: "carol@test.com",
					content: "Another top-level",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-17T10:30:00Z",
				},
			],
			total: 3,
			total_pages: 1,
			page: 1,
			limit: 20,
		};

		it("declining the discard keeps the draft on its original reply target", async () => {
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			const { wrapper } = await mountCommentList({ comments });
			// Open the reply form on Alice (first "回复" in DOM order).
			const aliceBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			expect(aliceBtn).toBeDefined();
			if (!aliceBtn) throw new Error("expected a reply button");
			await aliceBtn.trigger("click");
			await flushPromises();
			const textarea = wrapper.find("textarea");
			expect(textarea.exists()).toBe(true);
			await textarea.setValue("Careful draft.");
			await flushPromises();

			// Try to re-target to the next comment (Bob's nested reply button —
			// Alice's row now reads "取消回复" so the first remaining "回复" is Bob).
			const nextReply = wrapper.findAll("button").find((b) => b.text() === "回复");
			expect(nextReply).toBeDefined();
			if (!nextReply) throw new Error("expected a reply button");
			await nextReply.trigger("click");
			await flushPromises();

			expect(confirmSpy).toHaveBeenCalled();
			// Still replying to Alice, draft intact, form still mounted.
			expect(wrapper.text()).toContain("正在回复 Alice");
			expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
				"Careful draft.",
			);
		});

		it("switches the reply target to the new comment when the discard is accepted", async () => {
			const confirmSpy = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmSpy);
			const { wrapper } = await mountCommentList({ comments });
			const aliceBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!aliceBtn) throw new Error("expected a reply button");
			await aliceBtn.trigger("click");
			await flushPromises();
			await wrapper.find("textarea").setValue("Draft to trash.");
			await flushPromises();

			const nextReply = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!nextReply) throw new Error("expected a reply button");
			await nextReply.trigger("click");
			await flushPromises();

			expect(confirmSpy).toHaveBeenCalled();
			expect(wrapper.text()).toContain("正在回复 Bob");
		});

		it("cancelling a dirty reply via the form's own cancel button asks first", async () => {
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			const { wrapper } = await mountCommentList({ comments });
			const aliceBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!aliceBtn) throw new Error("expected a reply button");
			await aliceBtn.trigger("click");
			await flushPromises();
			await wrapper.find("textarea").setValue("Careful draft.");
			await flushPromises();

			// Two "取消回复" buttons now: Alice's row toggle (earlier in DOM) and
			// the reply form's cancel (inside the reply-context box, later).
			const cancels = wrapper.findAll("button").filter((b) => b.text() === "取消回复");
			const formCancel = cancels[cancels.length - 1];
			expect(formCancel).toBeDefined();
			await formCancel.trigger("click");
			await flushPromises();

			expect(confirmSpy).toHaveBeenCalled();
			expect(wrapper.text()).toContain("正在回复 Alice");
			expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
				"Careful draft.",
			);
		});

		it("does not prompt when switching replies with no draft typed", async () => {
			const confirmSpy = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmSpy);
			const { wrapper } = await mountCommentList({ comments });
			const aliceBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!aliceBtn) throw new Error("expected a reply button");
			await aliceBtn.trigger("click");
			await flushPromises();

			const nextReply = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!nextReply) throw new Error("expected a reply button");
			await nextReply.trigger("click");
			await flushPromises();

			expect(confirmSpy).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("正在回复 Bob");
		});
	});

	describe("Unsaved-input guard on sort/page refresh (deep-dive)", () => {
		// Regression: the reply-draft guard covered cancel/re-target
		// only. A sort switch or page turn re-fetches page 1 / swaps rows in
		// place — the per-row reply form and the author edit box unmount and the
		// typed text vanishes with no prompt. The refresh paths must ask first.
		const comments = {
			items: [
				{
					id: 1,
					post_id: 1,
					parent_id: null,
					nickname: "Alice",
					content: "Top-level comment",
					is_approved: true,
					created_at: "2024-01-15T10:30:00Z",
				},
				{
					id: 2,
					post_id: 1,
					parent_id: null,
					nickname: "Bob",
					content: "Second top-level",
					is_approved: true,
					created_at: "2024-01-16T10:30:00Z",
				},
			],
			total: 2,
			total_pages: 1,
			page: 1,
			limit: 20,
		};

		it("sort change asks before discarding a dirty reply draft", async () => {
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			const { wrapper } = await mountCommentList({ comments });
			const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!replyBtn) throw new Error("expected a reply button");
			await replyBtn.trigger("click");
			await flushPromises();
			await wrapper.find("textarea").setValue("Half-typed reply.");
			await flushPromises();

			const select = wrapper.find("select#comment-sort");
			await select.setValue("likes");
			await flushPromises();

			expect(confirmSpy).toHaveBeenCalled();
			// Draft survives, sort did not change, no re-fetch happened.
			expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
				"Half-typed reply.",
			);
			expect(mockGetComments).not.toHaveBeenCalled();
		});

		it("sort change proceeds when the draft is confirmed discarded", async () => {
			const confirmSpy = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmSpy);
			const { wrapper } = await mountCommentList({ comments });
			const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			if (!replyBtn) throw new Error("expected a reply button");
			await replyBtn.trigger("click");
			await flushPromises();
			await wrapper.find("textarea").setValue("Half-typed reply.");
			await flushPromises();

			await wrapper.find("select#comment-sort").setValue("likes");
			await flushPromises();

			expect(confirmSpy).toHaveBeenCalled();
			expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "likes", "");
		});

		it("sort/pagination do not prompt when nothing is typed", async () => {
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			const { wrapper } = await mountCommentList({ comments });
			await wrapper.find("select#comment-sort").setValue("likes");
			await flushPromises();
			expect(confirmSpy).not.toHaveBeenCalled();
			expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "likes", "");
		});

		it("an author edit box with unsaved changes is guarded on Esc and Cancel", async () => {
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			localStorage.setItem("reader_token", "reader.jwt");
			localStorage.setItem(
				"reader_profile",
				JSON.stringify({
					id: 7,
					email: "me@x.com",
					display_name: "Me",
					created_at: null,
				}),
			);
			const own = {
				...comments,
				items: [
					{
						...comments.items[0],
						nickname: "Me",
						reader: { id: 7, display_name: "Me" },
						edited_at: null,
					},
				],
			};
			const { wrapper } = await mountCommentList({ comments: own });
			await wrapper.find(".comment-edit").trigger("click");
			await flushPromises();
			await wrapper.find("textarea").setValue("Unfinished edit...");
			await flushPromises();

			// Esc on the textarea's wrapper asks before discarding.
			await wrapper.find("textarea").trigger("keydown.esc");
			await flushPromises();
			expect(confirmSpy).toHaveBeenCalled();
			// Declining keeps the editor open with the typed text.
			expect(wrapper.find("textarea").exists()).toBe(true);
			expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
				"Unfinished edit...",
			);
		});

		it("an unsaved edit with no changes typed is not guarded (open alone is fine)", async () => {
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			localStorage.setItem("reader_token", "reader.jwt");
			localStorage.setItem(
				"reader_profile",
				JSON.stringify({ id: 7, email: "me@x.com", display_name: "Me", created_at: null }),
			);
			const own = {
				...comments,
				items: [
					{
						...comments.items[0],
						nickname: "Me",
						reader: { id: 7, display_name: "Me" },
						edited_at: null,
					},
				],
			};
			const { wrapper } = await mountCommentList({ comments: own });
			await wrapper.find(".comment-edit").trigger("click");
			await flushPromises();

			await wrapper.find("textarea").trigger("keydown.esc");
			await flushPromises();
			expect(confirmSpy).not.toHaveBeenCalled();
			expect(wrapper.find("textarea").exists()).toBe(false);
		});

		it("thread search asks before discarding a dirty reply draft ", async () => {
			// The search box commits by re-fetching page 1 and swapping rows in
			// place — pre-fix it bypassed confirmDiscardUnsaved (added after the
			// sort/page-turn guard) and silently dropped a half-typed reply.
			vi.useFakeTimers();
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			try {
				const { wrapper } = await mountCommentList({ comments });
				const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
				if (!replyBtn) throw new Error("expected a reply button");
				await replyBtn.trigger("click");
				await flushPromises();
				await wrapper.find("textarea").setValue("Half-typed reply.");
				await flushPromises();

				const input = wrapper.find("input#comment-search");
				await input.setValue("Docker");
				vi.advanceTimersByTime(350);
				await flushPromises();

				expect(confirmSpy).toHaveBeenCalled();
				// Declining: draft survives, no search was committed.
				expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
					"Half-typed reply.",
				);
				expect(mockGetComments).not.toHaveBeenCalled();
			} finally {
				vi.useRealTimers();
				vi.unstubAllGlobals();
			}
		});

		it("thread search proceeds when the dirty draft is confirmed discarded", async () => {
			vi.useFakeTimers();
			const confirmSpy = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmSpy);
			try {
				const { wrapper } = await mountCommentList({ comments });
				const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
				if (!replyBtn) throw new Error("expected a reply button");
				await replyBtn.trigger("click");
				await flushPromises();
				await wrapper.find("textarea").setValue("Half-typed reply.");
				await flushPromises();

				const input = wrapper.find("input#comment-search");
				await input.setValue("Docker");
				vi.advanceTimersByTime(350);
				await flushPromises();

				expect(confirmSpy).toHaveBeenCalled();
				expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "newest", "Docker");
			} finally {
				vi.useRealTimers();
				vi.unstubAllGlobals();
			}
		});

		it("clearing the thread search also asks before dropping a dirty draft", async () => {
			// clearQuery restores the full thread by re-swapping rows — the same
			// draft-loss path as committing a term.
			vi.useFakeTimers();
			const confirmSpy = vi.fn(() => false);
			vi.stubGlobal("confirm", confirmSpy);
			try {
				const { wrapper } = await mountCommentList({ comments });
				const input = wrapper.find("input#comment-search");
				await input.setValue("Docker");
				vi.advanceTimersByTime(350);
				await flushPromises();

				const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
				if (!replyBtn) throw new Error("expected a reply button");
				await replyBtn.trigger("click");
				await flushPromises();
				await wrapper.find("textarea").setValue("Half-typed reply.");
				await flushPromises();

				const clear = wrapper.find("button[aria-label='清除搜索']");
				await clear.trigger("click");
				await flushPromises();

				expect(confirmSpy).toHaveBeenCalled();
				// Declining keeps the search committed and the draft alive.
				expect((wrapper.find("textarea").element as HTMLTextAreaElement).value).toBe(
					"Half-typed reply.",
				);
				expect(mockGetComments).toHaveBeenLastCalledWith(1, 1, 20, "newest", "Docker");
			} finally {
				vi.useRealTimers();
				vi.unstubAllGlobals();
			}
		});
	});

	describe("Deep replies (reply to a reply)", () => {
		const deepComments = {
			items: [
				{
					id: 10,
					post_id: 1,
					parent_id: null,
					nickname: "Root",
					email: "root@test.com",
					content: "Root comment",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-10T10:00:00Z",
				},
				{
					id: 11,
					post_id: 1,
					parent_id: 10,
					nickname: "Level1",
					email: "l1@test.com",
					content: "Reply to root",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-11T10:00:00Z",
				},
				{
					id: 12,
					post_id: 1,
					parent_id: 11,
					nickname: "Level2",
					email: "l2@test.com",
					content: "Reply to the reply (deep)",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-12T10:00:00Z",
				},
			],
			total: 3,
			total_pages: 1,
			page: 1,
			limit: 20,
		};

		it("renders a reply-to-a-reply nested under its top-level ancestor", async () => {
			const { wrapper } = await mountCommentList({ comments: deepComments });
			expect(wrapper.text()).toContain("Root comment");
			expect(wrapper.text()).toContain("Reply to root");
			// The deep reply must appear (previously dropped entirely)
			expect(wrapper.text()).toContain("Reply to the reply (deep)");
			const rootLi = wrapper.findAll("li").find((li) => li.text().includes("Root comment"));
			expect(rootLi).toBeDefined();
			// Deep reply lives inside the root's list item
			expect(rootLi?.text()).toContain("Reply to the reply (deep)");
		});

		it("does not render the deep reply as its own top-level item", async () => {
			const { wrapper } = await mountCommentList({ comments: deepComments });
			// The deep reply should not be a top-level <li> sibling of root
			const deepOccurrences = wrapper.text().split("Reply to the reply (deep)").length - 1;
			expect(deepOccurrences).toBe(1);
		});

		it("shows a Reply button on nested replies and opens a reply form ", async () => {
			const { wrapper } = await mountCommentList({ comments: deepComments });
			// Two nested replies (Level1 id=11, Level2 id=12) each get a Reply button.
			const replyButtons = wrapper.findAll("button").filter((b) => b.text() === "回复");
			// 1 top-level (Root) + 2 nested = 3 reply buttons.
			expect(replyButtons.length).toBe(3);

			// Click the deepest reply's (Level2) Reply button — it's the last
			// one, as nested replies render after the top-level comment.
			await replyButtons[2].trigger("click");
			await flushPromises();

			// The inline reply form appears (CommentForm renders a textarea).
			expect(wrapper.find("textarea").exists()).toBe(true);
			// And it targets the Level2 comment as its parent via the real
			// CommentForm: the "正在回复 {name}" context is shown for Level2.
			expect(wrapper.text()).toContain("Level2");
		});
	});

	describe("verified reader badge ", () => {
		it("renders a verified badge for reader-attributed comments", async () => {
			const readerComments = {
				items: [
					{
						id: 30,
						post_id: 1,
						parent_id: null,
						nickname: "Riki",
						content: "Signed-in comment",
						is_approved: true,
						created_at: "2024-06-01T10:00:00Z",
						reader: { id: 1, display_name: "Riki" },
					},
					{
						id: 31,
						post_id: 1,
						parent_id: null,
						nickname: "Guest",
						content: "Anonymous comment",
						is_approved: true,
						created_at: "2024-06-02T10:00:00Z",
						reader: null,
					},
				],
				total: 2,
				total_pages: 1,
				page: 1,
				limit: 20,
			} as const;
			const { wrapper } = await mountCommentList({ comments: readerComments });
			// The reader-attributed comment carries the verified badge icon.
			expect(wrapper.findAll('[data-icon="lucide:badge-check"]').length).toBe(1);
			// The anonymous comment has none.
			expect(wrapper.text()).toContain("Riki");
			expect(wrapper.text()).toContain("Guest");
		});

		it("links the verified reader display name to their public profile page ", async () => {
			const readerComments = {
				items: [
					{
						id: 32,
						post_id: 1,
						parent_id: null,
						// The backend stamps a reader comment's nickname with the
						// account display name, so the two are EQUAL at render
						// time — the link must not key off them differing.
						nickname: "Riki",
						content: "Signed-in comment",
						is_approved: true,
						created_at: "2024-06-01T10:00:00Z",
						reader: { id: 9, display_name: "Riki" },
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			} as const;
			const { wrapper } = await mountCommentList({ comments: readerComments });
			// The verified reader's name is a link into /readers/{id}, not inert
			// text — even when it equals the stored nickname.
			const link = wrapper.find('a[href="/readers/9"]');
			expect(link.exists()).toBe(true);
			expect(link.text()).toContain("Riki");
		});

		it("renders a reader's avatar beside their verified name ", async () => {
			const readerComments = {
				items: [
					{
						id: 34,
						post_id: 1,
						parent_id: null,
						nickname: "Riki",
						content: "Signed-in comment",
						is_approved: true,
						created_at: "2024-06-01T10:00:00Z",
						reader: { id: 9, display_name: "Riki", avatar_url: "/static/avatars/riki.png" },
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			} as const;
			const { wrapper } = await mountCommentList({ comments: readerComments });
			const avatar = wrapper.find('img[src="/static/avatars/riki.png"]');
			expect(avatar.exists()).toBe(true);
		});

		it("omits the avatar and falls back to the name when a reader has none ", async () => {
			const readerComments = {
				items: [
					{
						id: 35,
						post_id: 1,
						parent_id: null,
						nickname: "Riki",
						content: "Signed-in comment",
						is_approved: true,
						created_at: "2024-06-01T10:00:00Z",
						reader: { id: 9, display_name: "Riki" },
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			} as const;
			const { wrapper } = await mountCommentList({ comments: readerComments });
			expect(wrapper.find("img").exists()).toBe(false);
			expect(wrapper.text()).toContain("Riki");
		});

		it("never surfaces a no-display_name reader's email as their public name ", async () => {
			const readerComments = {
				items: [
					{
						id: 33,
						post_id: 1,
						parent_id: null,
						// crud stamps `display_name or email` (crud.py create_comment):
						// with no display_name the stored nickname IS the email — it
						// must not render as the commenter's public name.
						nickname: "reader@example.com",
						content: "No-name reader comment",
						is_approved: true,
						created_at: "2024-06-01T10:00:00Z",
						reader: { id: 10, display_name: null },
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			} as const;
			const { wrapper } = await mountCommentList({ comments: readerComments });
			// The generic reader identity (zh value of readerNoName) replaces the
			// email; no profile link, but the verified badge still shows.
			expect(wrapper.text()).toContain("读者");
			expect(wrapper.text()).not.toContain("reader@example.com");
			expect(wrapper.find('a[href="/readers/10"]').exists()).toBe(false);
			// Sanity: the verified badge is still rendered for the no-name reader.
			expect(wrapper.findAll('[data-icon="lucide:badge-check"]').length).toBeGreaterThan(0);
		});
	});

	describe("Naive-UTC dates (deep-dive)", () => {
		it("renders a zone-less timestamp via parseApiDate (not raw local parse)", async () => {
			// The backend serializes naive-UTC datetimes without a zone marker;
			// `new Date("2024-01-15T10:30:00")` would treat the wall-clock as the
			// browser's LOCAL time. Assert the rendered day matches what
			// parseApiDate produces (the UTC-anchored instant converted to local).
			const naive = "2024-01-15T10:30:00"; // no Z
			const expected = parseApiDate(naive)?.toLocaleDateString("zh-CN", {
				year: "numeric",
				month: "short",
				day: "numeric",
			});
			expect(expected).toBeTruthy();
			const { wrapper } = await mountCommentList({
				comments: {
					...mockComments,
					items: [{ ...mockComments.items[0], created_at: naive }],
				},
			});
			expect(wrapper.text()).toContain(String(expected));
		});
	});

	describe("Reply after a failed refresh (deep-dive)", () => {
		// Replying POSTs the comment, then CommentList refreshes the list to show
		// it. If that refresh fails, the old code closed the reply form anyway —
		// dropping the "posted" flash and leaving a reader unsure whether their
		// comment landed (a re-click risks a duplicate). The form must stay open
		// with the success message visible until the list refreshes.
		const replyData = {
			items: [
				{
					id: 1,
					post_id: 1,
					parent_id: null,
					nickname: "Alice",
					email: "alice@test.com",
					content: "Original",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-01-15T10:30:00Z",
				},
			],
			total: 1,
			total_pages: 1,
			page: 1,
			limit: 20,
		};

		it("keeps the reply form open when the post-refresh fetch fails", async () => {
			// Sign the "reader" in so the reply form needs only content (the
			// anonymous path would also require nickname+email, muddying the test).
			localStorage.setItem("reader_token", "reader.jwt");
			localStorage.setItem(
				"reader_profile",
				JSON.stringify({ id: 7, email: "me@x.com", display_name: "Me", created_at: null }),
			);
			const { wrapper } = await mountCommentList({ comments: replyData });
			const replyBtn = wrapper.findAll("button").find((b) => b.text() === "回复");
			expect(replyBtn).toBeDefined();
			if (!replyBtn) throw new Error("expected a reply button");
			await replyBtn.trigger("click");
			await flushPromises();
			await vi.waitFor(() => {
				expect(wrapper.find("textarea").exists()).toBe(true);
			});

			await wrapper.find("textarea").setValue("A fresh reply");
			await flushPromises();
			// The POST succeeds; the refresh that follows it fails.
			mockCreateComment.mockResolvedValueOnce({
				...replyData.items[0],
				id: 99,
				content: "A fresh reply",
			});
			mockGetComments.mockRejectedValueOnce(new Error("offline"));

			const submit = wrapper.find('form button[type="submit"]');
			expect(submit.exists()).toBe(true);
			await submit.trigger("submit");
			await flushPromises();

			// The reply was created...
			expect(mockCreateComment).toHaveBeenCalled();
			// ...but the refresh failed: the form must STAY open (a re-click would
			// now re-open), and the success note must still be visible so the
			// reader knows their comment posted.
			expect(wrapper.find("textarea").exists()).toBe(true);
			expect(wrapper.text()).toContain("评论提交成功，等待审核中！");
			expect(wrapper.text()).toContain("评论刷新失败，请重试。");
		});
	});

	describe("Reply/flag no-op states (deep-dive)", () => {
		it("disables an already-liked like button (no silent no-op)", async () => {
			localStorage.setItem("liked-comments:1", "1");
			const { wrapper } = await mountCommentList();
			const likeButton = wrapper.find("#comment-1 .comment-like");
			expect((likeButton.element as HTMLButtonElement).disabled).toBe(true);
			expect(likeButton.attributes("aria-pressed")).toBe("true");
		});

		it("disables an already-flagged flag button and marks it pressed", async () => {
			localStorage.setItem("flagged-comments:1", "1");
			const { wrapper } = await mountCommentList();
			const flagButton = wrapper.find("#comment-1 .comment-flag");
			expect((flagButton.element as HTMLButtonElement).disabled).toBe(true);
			expect(flagButton.attributes("aria-pressed")).toBe("true");
		});
	});

	describe("Nested verified-reader badge (deep-dive)", () => {
		it("shows the display_name on a nested reply badge like the top-level one", async () => {
			const nestedData = {
				items: [
					{
						id: 1,
						post_id: 1,
						parent_id: null,
						nickname: "Alice",
						email: "alice@test.com",
						content: "Top",
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-01-15T10:30:00Z",
					},
					{
						id: 2,
						post_id: 1,
						parent_id: 1,
						nickname: "rinn",
						email: "rinn@test.com",
						content: "Reply",
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-01-16T10:30:00Z",
						reader: { id: 5, display_name: "Rinn Cooper" },
					},
				],
				total: 2,
				total_pages: 1,
				page: 1,
				limit: 20,
			};
			const { wrapper } = await mountCommentList({ comments: nestedData });
			// The nested badge previously dropped display_name (icon + title only);
			// it must now announce "Rinn Cooper" like the top-level badge does.
			expect(wrapper.findAll('[data-icon="lucide:badge-check"]').length).toBe(1);
			expect(wrapper.text()).toContain("Rinn Cooper");
		});
	});

	describe("Exposed refresh ", () => {
		it("exposes refreshList so a sibling comment form can re-fetch after submit", async () => {
			const { wrapper } = await mountCommentList();
			const vm = wrapper.findComponent(CommentList).vm as unknown as {
				refreshList: () => Promise<void>;
			};
			expect(typeof vm.refreshList).toBe("function");

			mockGetComments.mockReset().mockResolvedValue({
				items: [
					{
						id: 99,
						post_id: 1,
						parent_id: null,
						nickname: "Zoe",
						email: "zoe@test.com",
						content: "Freshly submitted comment",
						is_approved: true,
						ip_address: "127.0.0.1",
						created_at: "2024-03-01T00:00:00Z",
					},
				],
				total: 1,
				total_pages: 1,
				page: 1,
				limit: 20,
			});
			await vm.refreshList();
			expect(mockGetComments).toHaveBeenCalledWith(1, 1, 20, "newest", "");
			expect(wrapper.text()).toContain("Freshly submitted comment");
		});
	});
});

describe("Comment image lightbox ", () => {
	// A comment body containing markdown images (pipeline renders them
	// as real <img>): clicking one must open the same fullscreen MarkdownLightbox
	// the post body uses, with the comment's own images as the browse set.
	const imageComment = {
		items: [
			{
				id: 9,
				post_id: 1,
				parent_id: null,
				nickname: "Img",
				email: "img@test.com",
				content: "See ![one](https://example.com/one.png) and ![two](https://example.com/two.png)",
				is_approved: true,
				ip_address: "127.0.0.1",
				created_at: "2024-03-01T10:00:00Z",
			},
		],
		total: 1,
		total_pages: 1,
		page: 1,
		limit: 20,
	};

	it("opens the lightbox on a .comment-body img click, scoped to that comment's images", async () => {
		const { wrapper } = await mountCommentList({
			comments: imageComment,
			attachToBody: true,
		});
		const imgs = wrapper.findAll(".comment-body img");
		expect(imgs.length).toBe(2);

		await imgs[0].trigger("click");
		await flushPromises();

		// The lightbox Teleports to <body>; the post-surface viewer already
		// proves the overlay contract, so assert the comment integration: the
		// right image is shown and both comment images are browsable.
		const dialog = document.querySelector('[data-testid="lightbox"]');
		expect(dialog).not.toBeNull();
		const shown = document.querySelector('[data-testid="lightbox-image"]');
		expect(shown?.getAttribute("src")).toBe("https://example.com/one.png");
		// Counter reflects the comment's own image set (2, not the post's).
		expect(document.querySelector('[data-testid="lightbox-counter"]')?.textContent).toContain(
			"/ 2",
		);

		// Cleanup: close the viewer so body scroll-lock is released for later tests.
		document
			.querySelector('[data-testid="lightbox-close"]')
			?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
		await flushPromises();
		wrapper.unmount();
	});

	it("a dangerous (javascript:) image src never opens the viewer", async () => {
		const evilComment = {
			items: [
				{
					id: 10,
					post_id: 1,
					parent_id: null,
					nickname: "Evil",
					email: "evil@test.com",
					content: "![x](javascript:window.__e=1)",
					is_approved: true,
					ip_address: "127.0.0.1",
					created_at: "2024-03-02T10:00:00Z",
				},
			],
			total: 1,
			total_pages: 1,
			page: 1,
			limit: 20,
		};
		const { wrapper } = await mountCommentList({
			comments: evilComment,
			attachToBody: true,
		});

		// The marked+sanitize pipeline already neutralizes a javascript: src
		// (the inline <img> renders with a dead/normalized src), so the comment
		// body exposes no image the lightbox collector could pick up.
		const imgs = wrapper.findAll(".comment-body img");
		const dangerous = imgs.filter((i) => {
			const src = i.attributes("src") ?? "";
			return src.replace(/^\/\//, "").startsWith("javascript:");
		});
		expect(dangerous.length).toBe(0);
		await imgs[0]?.trigger("click");
		await flushPromises();
		expect(document.querySelector('[data-testid="lightbox"]')).toBeNull();
		wrapper.unmount();
	});
});

describe("Moderated-comment surfacing ", () => {
	// On a moderated deployment (AUTO_APPROVE_READER_COMMENTS off, the default)
	// the create endpoint returns the PENDING comment (is_approved=false) but
	// the list endpoint only serves approved rows — so a post-comment
	// surfaceComment that jumps pages / walks the thread is hunting a row that
	// structurally cannot render. It must skip the jump+walk entirely and keep
	// the awaiting-review feedback as the truth.
	it("does not jump pages or walk the thread for a pending comment", async () => {
		const original = Element.prototype.scrollIntoView;
		const scrollIntoView = vi.fn();
		Element.prototype.scrollIntoView =
			scrollIntoView as unknown as typeof Element.prototype.scrollIntoView;
		try {
			const { wrapper } = await mountCommentList({
				comments: mockComments,
				attachToBody: true,
			});
			const vm = wrapper.findComponent(CommentList).vm as unknown as {
				surfaceComment: (c: unknown) => Promise<void>;
			};
			const getCommentsBefore = mockGetComments.mock.calls.length;
			const pending = {
				...mockComments.items[0],
				id: 501,
				nickname: "Pending",
				content: "awaiting review",
				is_approved: false,
			};
			await vm.surfaceComment(pending);
			await flushPromises();

			// No refresh fetch was triggered by the pending surfacing, and no
			// scroll happened (the row rendered nowhere).
			expect(mockGetComments.mock.calls.length).toBe(getCommentsBefore);
			expect(scrollIntoView).not.toHaveBeenCalled();
		} finally {
			Element.prototype.scrollIntoView = original;
		}
	});

	it("still surfaces an approved comment: scrolls to its row after a refresh", async () => {
		const original = Element.prototype.scrollIntoView;
		const scrollIntoView = vi.fn();
		Element.prototype.scrollIntoView =
			scrollIntoView as unknown as typeof Element.prototype.scrollIntoView;
		try {
			const { wrapper } = await mountCommentList({
				comments: mockComments,
				attachToBody: true,
			});
			const vm = wrapper.findComponent(CommentList).vm as unknown as {
				surfaceComment: (c: unknown) => Promise<void>;
			};
			const fresh = {
				...mockComments.items[0],
				id: 502,
				nickname: "Fresh",
				content: "hello world",
				is_approved: true,
			};
			mockGetComments.mockResolvedValue({
				...mockComments,
				items: [fresh, ...mockComments.items],
			});
			await vm.surfaceComment(fresh);
			await flushPromises();

			// The approved fresh row rendered and was scrolled into view.
			expect(wrapper.find('li[id="comment-502"]').exists()).toBe(true);
			expect(scrollIntoView).toHaveBeenCalled();
		} finally {
			Element.prototype.scrollIntoView = original;
		}
	});
});

describe("Blocked-reader suppression ", () => {
	beforeEach(() => {
		mockBlockedSet.value = new Set();
		mockLoadBlocked.mockReset();
	});

	it("drops blocked readers' comments from the thread and keeps unblocked/guest rows", async () => {
		// Give the two mock comments credited readers so the block filter can
		// target them by id; a third comment stays anonymous (a guest).
		const withReaders = {
			...mockComments,
			items: [
				{ ...mockComments.items[0], reader: { id: 42, display_name: "Reader 42" } },
				{ ...mockComments.items[1], reader: { id: 43, display_name: "Reader 43" } },
				{
					id: 3,
					post_id: 1,
					parent_id: null,
					nickname: "Guest",
					content: "a guest comment",
					is_approved: true,
					created_at: "2024-03-01T09:00:00Z",
				},
			],
			total: 3,
		};
		const { wrapper } = await mountCommentList({ comments: withReaders });
		// Nothing blocked yet: all three render.
		expect(wrapper.find('li[id="comment-1"]').exists()).toBe(true);
		expect(wrapper.find('li[id="comment-2"]').exists()).toBe(true);
		expect(wrapper.find('li[id="comment-3"]').exists()).toBe(true);

		// Block reader 42: its comment vanishes, the other reader and the guest
		// comment stay (the guest has no reader id and cannot be blocked).
		mockBlockedSet.value = new Set([42]);
		await flushPromises();
		expect(wrapper.find('li[id="comment-1"]').exists()).toBe(false);
		expect(wrapper.find('li[id="comment-2"]').exists()).toBe(true);
		expect(wrapper.find('li[id="comment-3"]').exists()).toBe(true);

		// Block both readers: only the guest comment remains.
		mockBlockedSet.value = new Set([42, 43]);
		await flushPromises();
		expect(wrapper.find('li[id="comment-1"]').exists()).toBe(false);
		expect(wrapper.find('li[id="comment-2"]').exists()).toBe(false);
		expect(wrapper.find('li[id="comment-3"]').exists()).toBe(true);
	});

	it("keeps an unblocked reply under a blocked comment (parent-missing promote)", async () => {
		// A blocked reader's top-level comment has a reply by an unblocked
		// reader: suppressing the blocked author must not censor the reply.
		const thread = {
			items: [
				{ ...mockComments.items[0], id: 10, reader: { id: 42, display_name: "Blocked" } },
				{
					...mockComments.items[1],
					id: 11,
					parent_id: 10,
					reader: { id: 43, display_name: "Keen" },
				},
			],
			total: 2,
		};
		const { wrapper } = await mountCommentList({ comments: thread });
		expect(wrapper.find('li[id="comment-11"]').exists()).toBe(true);

		mockBlockedSet.value = new Set([42]);
		await flushPromises();
		// The blocked top-level row is gone; its unblocked reply is promoted and
		// still rendered (the thread does not censor third-party content).
		expect(wrapper.find('li[id="comment-10"]').exists()).toBe(false);
		expect(wrapper.find('li[id="comment-11"]').exists()).toBe(true);
	});

	it("renders the empty state (not a blank thread) when every row is by a blocked reader", async () => {
		// Both comments on the page are credited to one reader; blocking them
		// leaves the filtered list empty while the server total stays > 0 (the
		// truth of the thread) — the empty-page copy must show instead of a
		// blank <ul>.
		const allByBlocked = {
			...mockComments,
			items: [
				{ ...mockComments.items[0], id: 21, reader: { id: 42, display_name: "All" } },
				{ ...mockComments.items[1], id: 22, reader: { id: 42, display_name: "All" } },
			],
			total: 2,
		};
		const { wrapper } = await mountCommentList({ comments: allByBlocked });
		expect(wrapper.find('li[id="comment-22"]').exists()).toBe(true);

		mockBlockedSet.value = new Set([42]);
		await flushPromises();
		expect(wrapper.find('li[id="comment-21"]').exists()).toBe(false);
		expect(wrapper.find('li[id="comment-22"]').exists()).toBe(false);
		// total > 0 → the "this page is empty" copy, not "be the first".
		expect(wrapper.text()).toContain("这一页暂时没有评论。");
		expect(wrapper.text()).not.toContain("还没有评论，来发第一个评论吧！");
	});
});
