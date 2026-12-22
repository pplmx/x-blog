/** Client-only local draft snapshots so editor work survives offline autosave failures. */
import type { PostForm } from "~~/api/admin/posts";
import { readStoredValue, removeStoredValue, writeStoredValue } from "~~/utils/safeStorage";

export const OFFLINE_POST_DRAFT_VERSION = 1;
export const OFFLINE_POST_DRAFT_PREFIX = "xblog:offline-post-draft:";

export interface StoredOfflinePostDraft {
	version: number;
	savedAt: string;
	form: unknown;
}

export function offlinePostDraftKey(scope: string): string {
	return `${OFFLINE_POST_DRAFT_PREFIX}${scope}`;
}

/** Copy only well-typed known form fields from an untrusted stored draft. */
export function sanitizeOfflineDraftForm(raw: unknown, base: PostForm): PostForm {
	if (!raw || typeof raw !== "object" || Array.isArray(raw)) return { ...base };
	const input = raw as Record<string, unknown>;
	const result: PostForm = { ...base };
	if (typeof input.title === "string") result.title = input.title;
	if (typeof input.slug === "string") result.slug = input.slug;
	if (input.language === "zh" || input.language === "en") result.language = input.language;
	if (typeof input.content === "string") result.content = input.content;
	if (typeof input.excerpt === "string") result.excerpt = input.excerpt;
	if (typeof input.published === "boolean") result.published = input.published;
	if (typeof input.pinned === "boolean") result.pinned = input.pinned;
	if (typeof input.comments_enabled === "boolean") {
		result.comments_enabled = input.comments_enabled;
	}
	if (typeof input.publish_at === "string" || input.publish_at === null) {
		result.publish_at = input.publish_at;
	}
	if (typeof input.category_id === "number" || input.category_id === null) {
		result.category_id = input.category_id;
	}
	if (typeof input.cover_image === "string" || input.cover_image === null) {
		result.cover_image = input.cover_image;
	}
	if (typeof input.audio_url === "string" || input.audio_url === null) {
		result.audio_url = input.audio_url;
	}
	if (typeof input.audio_transcript === "string" || input.audio_transcript === null) {
		result.audio_transcript = input.audio_transcript;
	}
	if (typeof input.audio_duration_seconds === "number" || input.audio_duration_seconds === null) {
		result.audio_duration_seconds = input.audio_duration_seconds;
	}
	if (typeof input.series_id === "number" || input.series_id === null) {
		result.series_id = input.series_id;
	}
	if (typeof input.series_order === "number") result.series_order = input.series_order;
	if (typeof input.author_id === "number" || input.author_id === null) {
		result.author_id = input.author_id;
	}
	if (Array.isArray(input.tag_ids)) {
		result.tag_ids = input.tag_ids.filter(
			(value): value is number => typeof value === "number" && Number.isInteger(value),
		);
	}
	if (Array.isArray(input.tags)) {
		result.tags = input.tags.filter((value): value is string => typeof value === "string");
	}
	return result;
}

export function readOfflinePostDraft(scope: string): StoredOfflinePostDraft | null {
	const raw = readStoredValue(offlinePostDraftKey(scope));
	if (!raw) return null;
	try {
		const parsed: unknown = JSON.parse(raw);
		if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
		const draft = parsed as Partial<StoredOfflinePostDraft>;
		if (
			draft.version !== OFFLINE_POST_DRAFT_VERSION ||
			typeof draft.savedAt !== "string" ||
			Number.isNaN(Date.parse(draft.savedAt))
		) {
			return null;
		}
		return { version: draft.version, savedAt: draft.savedAt, form: draft.form };
	} catch {
		return null;
	}
}

/** Persist a draft; returns its timestamp, or null when storage is unavailable/full. */
export function writeOfflinePostDraft(scope: string, form: PostForm): string | null {
	const savedAt = new Date().toISOString();
	try {
		const payload = JSON.stringify({
			version: OFFLINE_POST_DRAFT_VERSION,
			savedAt,
			form,
		});
		return writeStoredValue(offlinePostDraftKey(scope), payload) ? savedAt : null;
	} catch {
		return null;
	}
}

export function clearOfflinePostDraft(scope: string): void {
	removeStoredValue(offlinePostDraftKey(scope));
}
