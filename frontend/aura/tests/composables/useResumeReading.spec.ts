/**
 * useResumeReading composable tests.
 *
 * Per-post resume: a signed-in reader's last scroll offset is fetched on
 * restore() and applied to the window once the layout settles; save() records
 * it with a trailing debounce (throttling network writes) and flush() pushes
 * the pending offset on unmount/pagehide. Guests are inert — the server trail
 * is reader-only. The write path must use `$fetch` (via recordReaderHistory),
 * matching the rule for fire-and-forget lifecycle calls.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { defineComponent, h, ref } from "vue";

const authRef = ref(false);
const fetchPosition = vi.fn();
const recordHistory = vi.fn();

vi.mock("~~/api/reader/history", () => ({
	getReaderReadingPosition: (...a: unknown[]) => fetchPosition(...a),
	recordReaderHistory: (...a: unknown[]) => {
		recordHistory(...a);
		// The composable fire-and-forget `.catch(() => {})`s the returned
		// promise, so the mock must resolve rather than return undefined.
		return Promise.resolve({ post_id: a[0] as number, already_existed: false });
	},
}));

vi.mock("~~/composables/useReaderAuth", () => ({
	useReaderAuth: () => ({ isAuthenticated: authRef }),
}));

import { useResumeReading } from "~~/composables/useResumeReading";

/** Mount the composable inside a tiny component so onUnmounted (flush +
 * restore cleanup) actually runs on wrapper.unmount(). */
function mountResume(postId: number) {
	const Wrapper = defineComponent({
		setup() {
			return { api: useResumeReading(() => postId) };
		},
		render: () => h("div"),
	});
	const wrapper = mount(Wrapper);
	return {
		wrapper,
		api: (wrapper.vm as unknown as { api: ReturnType<typeof useResumeReading> }).api,
	};
}

describe("useResumeReading ", () => {
	beforeEach(() => {
		authRef.value = false;
		fetchPosition.mockReset();
		recordHistory.mockReset();
		vi.useFakeTimers();
		window.scrollTo = vi.fn();
	});

	afterEach(() => {
		vi.useRealTimers();
	});

	it("is inert for guests (no fetch, no save)", async () => {
		const { api, wrapper } = mountResume(7);
		await flushPromises();

		expect(await api.restore()).toBeNull();
		expect(fetchPosition).not.toHaveBeenCalled();

		api.save(500);
		vi.advanceTimersByTime(5000);
		expect(recordHistory).not.toHaveBeenCalled();

		wrapper.unmount();
	});

	it("returns null and does not scroll when the post has no saved position", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: null });
		const { api, wrapper } = mountResume(7);

		expect(await api.restore()).toBeNull();
		expect(fetchPosition).toHaveBeenCalledWith(7);
		expect(window.scrollTo).not.toHaveBeenCalled();
		expect(api.restoredPosition.value).toBeNull();

		wrapper.unmount();
	});

	it("restores a saved position by scrolling to it", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 1200 });
		const { api, wrapper } = mountResume(7);

		expect(await api.restore()).toBe(1200);
		expect(window.scrollTo).toHaveBeenCalledWith({ top: 1200, behavior: "auto" });
		expect(api.restoredPosition.value).toBe(1200);

		wrapper.unmount();
	});

	it("does not restore a sub-threshold offset (just-opened top)", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 40 });
		const { api, wrapper } = mountResume(7);

		expect(await api.restore()).toBeNull();
		expect(window.scrollTo).not.toHaveBeenCalled();

		wrapper.unmount();
	});

	it("debounces saves and sends only the last pending offset", async () => {
		authRef.value = true;
		const { api, wrapper } = mountResume(7);

		api.save(400);
		vi.advanceTimersByTime(1000);
		api.save(600);
		vi.advanceTimersByTime(1000);
		api.save(900);
		vi.advanceTimersByTime(2500);

		expect(recordHistory).toHaveBeenCalledTimes(1);
		expect(recordHistory).toHaveBeenCalledWith(7, 900, undefined);

		wrapper.unmount();
	});

	it("skips sub-threshold saves while scrolling", async () => {
		authRef.value = true;
		const { api, wrapper } = mountResume(7);

		api.save(40);
		api.save(89);
		vi.advanceTimersByTime(5000);

		expect(recordHistory).not.toHaveBeenCalled();

		wrapper.unmount();
	});

	it("flushes the pending offset on unmount", async () => {
		authRef.value = true;
		const { api, wrapper } = mountResume(7);

		api.save(800);
		// Unmount before the debounce fires — onUnmounted must flush.
		wrapper.unmount();

		expect(recordHistory).toHaveBeenCalledTimes(1);
		expect(recordHistory).toHaveBeenCalledWith(7, 800, undefined);
	});

	it("jumpToTop scrolls back to the top, clears the marker, and wipes the saved position", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 1500 });
		const { api, wrapper } = mountResume(7);

		await api.restore();
		expect(api.restoredPosition.value).toBe(1500);

		api.jumpToTop();
		expect(window.scrollTo).toHaveBeenCalledWith({ top: 0, behavior: "smooth" });
		expect(api.restoredPosition.value).toBeNull();
		// The `0` below the save threshold would never be persisted by the
		// debounced save; jumpToTop must send an explicit clear. The
		// fraction is cleared too so a later cross-device restore can't prefer
		// a stale nonzero fraction over the cleared pixel.
		expect(recordHistory).toHaveBeenCalledWith(7, 0, 0);

		wrapper.unmount();
	});

	it("jumpToTop drops any pending save so a stale offset is not written later", async () => {
		authRef.value = true;
		const { api, wrapper } = mountResume(7);

		api.save(2000); // armed but not yet fired
		api.jumpToTop();
		vi.advanceTimersByTime(5000);

		// Only the explicit clear was sent — the pending 2000 never landed. The
		// clear also wipes the fraction (third arg 0) so a cross-device restore
		// can't prefer a stale nonzero fraction.
		expect(recordHistory).toHaveBeenCalledTimes(1);
		expect(recordHistory).toHaveBeenCalledWith(7, 0, 0);

		wrapper.unmount();
	});

	it("reset() flushes the pending save (not drops it) for an SPA post switch", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 1200 });
		const { api, wrapper } = mountResume(7);

		await api.restore();
		expect(api.restoredPosition.value).toBe(1200);

		api.save(900); // pending, debounce not yet fired
		api.reset();

		expect(api.restoredPosition.value).toBeNull();
		// The old behaviour DROPPED the pending offset here (up to 2.5s of the
		// reader's end-of-article position lost on every SPA post hop); reset()
		// now flushes it immediately so the previous post keeps its resume point.
		expect(recordHistory).toHaveBeenCalledTimes(1);
		expect(recordHistory).toHaveBeenCalledWith(7, 900, undefined);
		vi.advanceTimersByTime(5000);
		// The flushed write ate the pending slot — nothing double-sends later.
		expect(recordHistory).toHaveBeenCalledTimes(1);

		wrapper.unmount();
	});

	it("reset() writes the pending offset to the post it belonged to, not the live getter", async () => {
		// The SPA post-switch watcher calls reset() AFTER the id getter already
		// returns the NEXT post; a flush that recomputed the id would tag the old
		// post's offset onto the new post's history row. pendingId must win.
		authRef.value = true;
		const postIdRef = ref(7);
		const Wrapper = defineComponent({
			setup() {
				return { api: useResumeReading(() => postIdRef.value) };
			},
			render: () => h("div"),
		});
		const wrapper = mount(Wrapper);
		const api = (wrapper.vm as unknown as { api: ReturnType<typeof useResumeReading> }).api;

		api.save(900); // pending save recorded against post 7
		postIdRef.value = 8; // reader navigated to post 8
		api.reset();

		expect(recordHistory).toHaveBeenCalledTimes(1);
		expect(recordHistory).toHaveBeenCalledWith(7, 900, undefined);

		wrapper.unmount();
	});

	it("reset() clears the dedup register so the next post can save the same pixel", async () => {
		// reset() flushes the old post (advancing lastSaved to its offset); if
		// that register leaked into the next post, a reader who happens to pause
		// at the same pixel would have their new-post save silently suppressed
		// (pos === lastSaved guard) and the server keep the older position.
		authRef.value = true;
		const postIdRef = ref(7);
		const Wrapper = defineComponent({
			setup() {
				return { api: useResumeReading(() => postIdRef.value) };
			},
			render: () => h("div"),
		});
		const wrapper = mount(Wrapper);
		const api = (wrapper.vm as unknown as { api: ReturnType<typeof useResumeReading> }).api;

		api.save(1200); // pending for post 7
		api.reset(); // flushes 1200 → lastSaved = 1200
		expect(recordHistory).toHaveBeenCalledWith(7, 1200, undefined);

		// SPA switch to post 8; scroll to the exact same pixel — must not be
		// dropped by post 7's flushed register.
		postIdRef.value = 8;
		api.save(1200);
		vi.advanceTimersByTime(2500);

		expect(recordHistory).toHaveBeenCalledTimes(2);
		expect(recordHistory).toHaveBeenLastCalledWith(8, 1200, undefined);

		wrapper.unmount();
	});

	it("an immediate scroll event is not mistaken for a manual scroll", async () => {
		// A programmatic window.scrollTo fires a scroll event too; the first
		// re-apply must not be cancelled as a user scroll. isUserScroll() is
		// gated on 200ms since the last auto-scroll.
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 1200 });
		const { api, wrapper } = mountResume(7);
		await api.restore();
		expect(window.scrollTo).toHaveBeenCalledTimes(1);

		// Same-tick scroll event (guard window): must NOT cancel the settle
		// re-applies.
		window.dispatchEvent(new Event("scroll"));
		vi.advanceTimersByTime(350); // first settle window
		expect(window.scrollTo).toHaveBeenCalledTimes(2); // settle re-apply still ran

		// A load event before settle also re-applies (images/embeds shift layout).
		window.dispatchEvent(new Event("load"));
		expect(window.scrollTo).toHaveBeenCalledTimes(3);

		wrapper.unmount();
	});

	it("a real user scroll cancels the pending restore re-applies", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 1200 });
		const { api, wrapper } = mountResume(7);
		await api.restore();
		expect(window.scrollTo).toHaveBeenCalledTimes(1);

		// Past the 200ms guard this is a genuine manual scroll: cancel the
		// re-applies so we never fight the user.
		vi.advanceTimersByTime(300);
		window.dispatchEvent(new Event("scroll"));

		// The listeners were removed and the settle timers cleared — nothing
		// re-applies afterwards.
		vi.advanceTimersByTime(5000);
		window.dispatchEvent(new Event("load"));
		expect(window.scrollTo).toHaveBeenCalledTimes(1); // initial only

		wrapper.unmount();
	});

	it("re-applies the restored offset as layout settles, then stops", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 800 });
		const { api, wrapper } = mountResume(7);
		await api.restore();
		expect(window.scrollTo).toHaveBeenCalledTimes(1);

		vi.advanceTimersByTime(350);
		expect(window.scrollTo).toHaveBeenCalledTimes(2); // first settle window
		vi.advanceTimersByTime(550); // → 900
		expect(window.scrollTo).toHaveBeenCalledTimes(3); // second
		vi.advanceTimersByTime(900); // → 1800
		expect(window.scrollTo).toHaveBeenCalledTimes(4); // third (last settle window)

		// Past the final settle window the listeners are torn down entirely.
		vi.advanceTimersByTime(1200); // → 3000 > lastSettle + 800 (cancel ran)
		window.dispatchEvent(new Event("scroll"));
		window.dispatchEvent(new Event("load"));
		expect(window.scrollTo).toHaveBeenCalledTimes(4);

		wrapper.unmount();
	});

	it("suppresses saves right after jumpToTop so intermediate offsets cannot overwrite the clear", async () => {
		// jumpToTop() sends an explicit `0` (the documented clear value) and then
		// ignores scroll events for ~1.5s so the smooth animation's intermediate
		// offsets cannot write a stale position back over it.
		authRef.value = true;
		const { api, wrapper } = mountResume(7);
		api.jumpToTop();
		expect(recordHistory).toHaveBeenCalledWith(7, 0, 0);

		api.save(1000); // inside the suppression window — must be dropped
		vi.advanceTimersByTime(5000);
		expect(recordHistory).toHaveBeenCalledTimes(1); // only the explicit clear

		wrapper.unmount();
	});

	it("jumpToTop does not touch the server position for a guest", async () => {
		// Guests have no server trail (activePostId is undefined), so the back-
		// to-top should scroll but never issue a `0` clear.
		const { api, wrapper } = mountResume(7);
		api.jumpToTop();
		expect(recordHistory).not.toHaveBeenCalled();
		expect(window.scrollTo).toHaveBeenCalledWith({ top: 0, behavior: "smooth" });

		wrapper.unmount();
	});

	it("restore stays inert when the saved-position fetch fails", async () => {
		// Best-effort resume: a failed fetch must not break the post page.
		authRef.value = true;
		fetchPosition.mockRejectedValue(new Error("network"));
		const { api, wrapper } = mountResume(7);

		expect(await api.restore()).toBeNull();
		expect(api.restoredPosition.value).toBeNull();
		expect(api.restoring.value).toBe(false);
		expect(window.scrollTo).not.toHaveBeenCalled();

		wrapper.unmount();
	});

	it("ignores a restore that resolves after unmount", async () => {
		authRef.value = true;
		let resolveFetch!: (value: unknown) => void;
		fetchPosition.mockReturnValue(
			new Promise((resolve) => {
				resolveFetch = resolve;
			}),
		);
		const { api, wrapper } = mountResume(7);
		const pending = api.restore();
		expect(api.restoring.value).toBe(true);

		wrapper.unmount();
		expect(api.restoring.value).toBe(false);
		resolveFetch({ post_id: 7, scroll_position: 1200 });
		expect(await pending).toBeNull();
		expect(window.scrollTo).not.toHaveBeenCalled();
		expect(api.restoredPosition.value).toBeNull();
	});

	it("drops a restore that resolves after reset() — an SPA post switch mid-fetch", async () => {
		// The post page's postId watcher calls reset() the moment the reader
		// navigates to another post. A restore that was still awaiting its GET
		// when that reset ran must NOT resolve later and scroll the NEW post —
		// the old post's saved offset would be re-interpreted against the new
		// article's (different) scroll height and teleport the reader down the
		// wrong article.
		authRef.value = true;
		// Capture the deferred fetch so restore() stays in flight across "navigation".
		let resolvePosition!: (v: unknown) => void;
		fetchPosition.mockImplementationOnce(
			() =>
				new Promise((r) => {
					resolvePosition = r;
				}),
		);
		const postIdRef = ref(7);
		const Wrapper = defineComponent({
			setup() {
				return { api: useResumeReading(() => postIdRef.value) };
			},
			render: () => h("div"),
		});
		const wrapper = mount(Wrapper);
		const api = (wrapper.vm as unknown as { api: ReturnType<typeof useResumeReading> }).api;

		const restorePromise = api.restore(); // in flight for post 7
		await flushPromises();
		expect(fetchPosition).toHaveBeenCalledWith(7);

		// Reader navigates to post 8 while the fetch is still pending.
		postIdRef.value = 8;
		api.reset();

		// The OLD post's position finally lands — it must be discarded.
		resolvePosition({ post_id: 7, scroll_position: 1200 });
		await flushPromises();

		expect(await restorePromise).toBeNull();
		expect(window.scrollTo).not.toHaveBeenCalled();
		expect(api.restoredPosition.value).toBeNull();

		wrapper.unmount();
	});

	it("drops a stale restore even after an A→B→A round-trip back to the same post", async () => {
		// The nastier window: reader hops 7 → 8 → 7 so fast that the FIRST
		// restore for 7 is still in flight when they land back on 7. An id-based
		// guard ("id !== activePostId()") would pass here — the reader IS back on
		// 7 — and let the stale position apply. Only a monotonic generation that
		// reset() advances (and each newer restore supersedes) closes it.
		authRef.value = true;
		let resolveOriginal!: (v: unknown) => void;
		fetchPosition.mockImplementationOnce(
			() =>
				new Promise((r) => {
					resolveOriginal = r;
				}),
		);
		const postIdRef = ref(7);
		const Wrapper = defineComponent({
			setup() {
				return { api: useResumeReading(() => postIdRef.value) };
			},
			render: () => h("div"),
		});
		const wrapper = mount(Wrapper);
		const api = (wrapper.vm as unknown as { api: ReturnType<typeof useResumeReading> }).api;

		const originalRestore = api.restore(); // post 7, hung
		await flushPromises();

		// 7 → 8: reset + a restore for 8 that resolves immediately (nothing saved).
		postIdRef.value = 8;
		api.reset();
		fetchPosition.mockResolvedValueOnce({ post_id: 8, scroll_position: null });
		expect(await api.restore()).toBeNull();

		// 8 → 7: reset + a NEW restore for 7, also empty.
		postIdRef.value = 7;
		api.reset();
		fetchPosition.mockResolvedValueOnce({ post_id: 7, scroll_position: null });
		expect(await api.restore()).toBeNull();
		expect(api.restoredPosition.value).toBeNull();

		// The ORIGINAL post-7 fetch finally arrives with a real saved position.
		// It belongs to the pre-hop session and must not apply now.
		resolveOriginal({ post_id: 7, scroll_position: 2000 });
		await flushPromises();

		expect(window.scrollTo).not.toHaveBeenCalled();
		expect(api.restoredPosition.value).toBeNull();
		expect(await originalRestore).toBeNull();

		wrapper.unmount();
	});

	it("cancelRestore clears any pending auto-scroll re-applies", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 1200 });
		const { api, wrapper } = mountResume(7);
		await api.restore();
		expect(window.scrollTo).toHaveBeenCalledTimes(1);

		api.cancelRestore(); // e.g. the reader grabbed the scroll wheel

		vi.advanceTimersByTime(5000);
		window.dispatchEvent(new Event("load"));
		expect(window.scrollTo).toHaveBeenCalledTimes(1); // never re-applied

		wrapper.unmount();
	});
});

describe("useResumeReading cross-viewport fraction ", () => {
	/** Pin the document to a known scroll range so fraction math is exact. */
	let prevScrollHeight: number;
	let prevInnerHeight: number;
	beforeEach(() => {
		vi.useFakeTimers();
		window.scrollTo = vi.fn();
		fetchPosition.mockReset();
		recordHistory.mockReset();
		prevScrollHeight = document.documentElement.scrollHeight;
		prevInnerHeight = window.innerHeight;
		Object.defineProperty(document.documentElement, "scrollHeight", {
			value: 10000,
			configurable: true,
		});
		Object.defineProperty(window, "innerHeight", { value: 768, configurable: true });
	});
	afterEach(() => {
		Object.defineProperty(document.documentElement, "scrollHeight", {
			value: prevScrollHeight,
			configurable: true,
		});
		Object.defineProperty(window, "innerHeight", { value: prevInnerHeight, configurable: true });
		vi.useRealTimers();
	});

	it("restore prefers the fraction, converting it for the current viewport", async () => {
		authRef.value = true;
		// range = 10000 - 768 = 9232; fraction 0.5 -> ~4616px, not the stale 500px.
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 500, scroll_fraction: 0.5 });
		const { api, wrapper } = mountResume(7);

		await api.restore();
		expect(api.restoredPosition.value).toBe(4616);
		expect(window.scrollTo).toHaveBeenCalledWith({ top: 4616, behavior: "auto" });

		wrapper.unmount();
	});

	it("restore falls back to the pixel when no fraction is saved", async () => {
		authRef.value = true;
		fetchPosition.mockResolvedValue({ post_id: 7, scroll_position: 1200, scroll_fraction: null });
		const { api, wrapper } = mountResume(7);

		await api.restore();
		expect(api.restoredPosition.value).toBe(1200);

		wrapper.unmount();
	});

	it("save sends the fraction it computed from the current document range", async () => {
		authRef.value = true;
		const { api, wrapper } = mountResume(7);

		api.save(900); // 900 / 9232 ≈ 0.0975
		vi.advanceTimersByTime(3000);

		const [id, pos, frac] = recordHistory.mock.calls[0] as [number, number, number];
		expect(id).toBe(7);
		expect(pos).toBe(900);
		expect(frac).toBeCloseTo(900 / 9232, 3);

		wrapper.unmount();
	});
});
