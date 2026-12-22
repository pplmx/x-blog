/** Offline post draft storage and sanitization. */

import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import {
	OFFLINE_POST_DRAFT_VERSION,
	clearOfflinePostDraft,
	offlinePostDraftKey,
	readOfflinePostDraft,
	sanitizeOfflineDraftForm,
	writeOfflinePostDraft,
} from "~~/composables/useOfflinePostDraft";

const baseForm = {
	title: "Server title",
	slug: "server-slug",
	language: "zh" as const,
	content: "server content",
	excerpt: "server excerpt",
	published: false,
	pinned: false,
	comments_enabled: true,
	publish_at: null,
	category_id: 2,
	tag_ids: [1, 2],
	series_order: 0,
	audio_url: null,
	audio_transcript: null,
	audio_duration_seconds: null,
};

afterEach(() => {
	vi.restoreAllMocks();
	localStorage.clear();
});

describe("sanitizeOfflineDraftForm", () => {
	it("copies valid fields and rejects malformed values", () => {
		const restored = sanitizeOfflineDraftForm(
			{
				title: "Local title",
				content: 123,
				language: "fr",
				published: true,
				tag_ids: [3, "bad", 4.5, 5],
				category_id: null,
				series_order: "not-a-number",
				tags: ["a", 1, "b"],
				audio_url: "/static/audio/2026/12/episode.mp3",
				audio_transcript: "spoken words",
				audio_duration_seconds: 42,
				unknown_field: "ignored",
			},
			baseForm,
		);
		expect(restored.title).toBe("Local title");
		expect(restored.content).toBe("server content");
		expect(restored.language).toBe("zh");
		expect(restored.published).toBe(true);
		expect(restored.tag_ids).toEqual([3, 5]);
		expect(restored.category_id).toBeNull();
		expect(restored.series_order).toBe(0);
		expect(restored.tags).toEqual(["a", "b"]);
		expect(restored.audio_url).toBe("/static/audio/2026/12/episode.mp3");
		expect(restored.audio_transcript).toBe("spoken words");
		expect(restored.audio_duration_seconds).toBe(42);
		expect(restored).not.toHaveProperty("unknown_field");
	});

	it("returns a copy of base for non-object input", () => {
		expect(sanitizeOfflineDraftForm(null, baseForm)).toEqual(baseForm);
		expect(sanitizeOfflineDraftForm([], baseForm)).toEqual(baseForm);
	});
});

describe("offline draft storage", () => {
	it("round-trips a draft with version and timestamp, then clears it", () => {
		const savedAt = writeOfflinePostDraft("new", baseForm);
		expect(savedAt).toBeTruthy();
		const stored = readOfflinePostDraft("new");
		expect(stored?.version).toBe(OFFLINE_POST_DRAFT_VERSION);
		expect(stored?.savedAt).toBe(savedAt);
		expect(sanitizeOfflineDraftForm(stored?.form, baseForm).title).toBe("Server title");

		clearOfflinePostDraft("new");
		expect(readOfflinePostDraft("new")).toBeNull();
		expect(localStorage.getItem(offlinePostDraftKey("new"))).toBeNull();
	});

	it("ignores corrupt JSON, wrong versions, and invalid timestamps", () => {
		localStorage.setItem(offlinePostDraftKey("1"), "{not-json");
		expect(readOfflinePostDraft("1")).toBeNull();
		localStorage.setItem(
			offlinePostDraftKey("1"),
			JSON.stringify({ version: 0, savedAt: new Date().toISOString(), form: baseForm }),
		);
		expect(readOfflinePostDraft("1")).toBeNull();
		localStorage.setItem(
			offlinePostDraftKey("1"),
			JSON.stringify({ version: 1, savedAt: "not-a-date", form: baseForm }),
		);
		expect(readOfflinePostDraft("1")).toBeNull();
	});

	it("returns null when storage is unavailable or full", () => {
		const getter = vi.spyOn(window, "localStorage", "get").mockReturnValue({
			getItem: () => null,
			setItem: () => {
				throw new Error("QuotaExceededError");
			},
			removeItem: () => {},
			clear: () => {},
		} as unknown as Storage);
		expect(writeOfflinePostDraft("new", baseForm)).toBeNull();
		expect(readOfflinePostDraft("new")).toBeNull();

		getter.mockImplementation(() => {
			throw new Error("blocked");
		});
		expect(writeOfflinePostDraft("new", baseForm)).toBeNull();
		expect(readOfflinePostDraft("new")).toBeNull();
		clearOfflinePostDraft("new");
	});
});
