import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

const { getAdminPostViewsTrend } = vi.hoisted(() => ({
	getAdminPostViewsTrend: vi.fn(),
}));

vi.mock("~~/api/admin/posts", () => ({ getAdminPostViewsTrend }));
vi.mock("~~/composables/useLang", () => ({
	useLang: () => ({
		locale: { value: "zh" },
		t: (key: string, params?: Record<string, unknown>) =>
			params && "total" in params ? `${key}:${params.total}` : key,
	}),
}));

import PostReadingTrend from "~~/components/PostReadingTrend.vue";

function deferred<T>() {
	let resolve!: (value: T) => void;
	let reject!: (reason?: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

function trend(total: number, views = total) {
	return {
		total,
		series: [{ day: "2026-01-01", views }],
	};
}

let wrapper: ReturnType<typeof mount> | undefined;

beforeEach(() => {
	getAdminPostViewsTrend.mockReset();
});

afterEach(() => {
	wrapper?.unmount();
	wrapper = undefined;
});

describe("PostReadingTrend", () => {
	it("ignores stale responses from a previous postId", async () => {
		const first = deferred<ReturnType<typeof trend>>();
		const second = deferred<ReturnType<typeof trend>>();
		getAdminPostViewsTrend.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);

		wrapper = mount(PostReadingTrend, { props: { postId: 1 } });
		await wrapper.setProps({ postId: 2 });

		second.resolve(trend(20));
		await flushPromises();
		expect(wrapper.text()).toContain("admin.postEdit.readingTrend.total:20");

		// The older request finishes late; it must not overwrite the new post.
		first.resolve(trend(99));
		await flushPromises();
		expect(wrapper.text()).toContain("admin.postEdit.readingTrend.total:20");
		expect(wrapper.text()).not.toContain("admin.postEdit.readingTrend.total:99");
	});

	it("ignores a stale failure after switching posts", async () => {
		const first = deferred<ReturnType<typeof trend>>();
		const second = deferred<ReturnType<typeof trend>>();
		getAdminPostViewsTrend.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);

		wrapper = mount(PostReadingTrend, { props: { postId: 1 } });
		await wrapper.setProps({ postId: 2 });
		second.resolve(trend(10));
		await flushPromises();

		first.reject(new Error("late failure"));
		await flushPromises();
		expect(wrapper.text()).toContain("admin.postEdit.readingTrend.total:10");
		expect(wrapper.text()).not.toContain("admin.postEdit.readingTrend.failed");
	});

	it("resets trend and failure state when postId becomes null", async () => {
		const initial = deferred<ReturnType<typeof trend>>();
		getAdminPostViewsTrend.mockReturnValueOnce(initial.promise);

		wrapper = mount(PostReadingTrend, { props: { postId: 1 } });
		initial.reject(new Error("failed"));
		await flushPromises();
		expect(wrapper.text()).toContain("admin.postEdit.readingTrend.failed");

		// Going to null clears the failure/trend state and invalidates in-flight
		// requests.
		await wrapper.setProps({ postId: null });

		const stale = deferred<ReturnType<typeof trend>>();
		getAdminPostViewsTrend.mockReturnValueOnce(stale.promise);
		await wrapper.setProps({ postId: 3 });
		await wrapper.setProps({ postId: null });
		stale.resolve(trend(77));
		await flushPromises();

		// Returning to a post while a fresh request is pending must not show the
		// stale trend or the old failure banner.
		const fresh = deferred<ReturnType<typeof trend>>();
		getAdminPostViewsTrend.mockReturnValueOnce(fresh.promise);
		await wrapper.setProps({ postId: 4 });
		expect(wrapper.text()).not.toContain("admin.postEdit.readingTrend.total:77");
		expect(wrapper.text()).not.toContain("admin.postEdit.readingTrend.failed");
		fresh.resolve(trend(4));
		await flushPromises();
		expect(wrapper.text()).toContain("admin.postEdit.readingTrend.total:4");
	});
});
