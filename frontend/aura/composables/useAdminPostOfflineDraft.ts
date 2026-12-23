import type { Ref } from "vue";
import { ref } from "vue";

import type { PostForm } from "~~/api/admin/posts";
import { parseApiDate } from "~~/composables/apiDate";
import { localeTag } from "~~/composables/i18n";
import {
	clearOfflinePostDraft,
	readOfflinePostDraft,
	sanitizeOfflineDraftForm,
	writeOfflinePostDraft,
} from "~~/composables/useOfflinePostDraft";

const OFFLINE_DRAFT_DEBOUNCE_MS = 300;
type OfflineDraft = { savedAt: string; form: PostForm };
type TimerHandle = Parameters<typeof clearTimeout>[0];

export interface AdminPostOfflineDraftOptions {
	formData: Ref<PostForm>;
	isDirty: Ref<boolean>;
	snapshot: () => string;
	/** False until the server post/new baseline has been loaded. */
	canPersist: () => boolean;
	draftScope: () => string;
	locale: Ref<string>;
}

/** Offline localStorage fallback and recovery prompt for the admin post editor. */
export function useAdminPostOfflineDraft(options: AdminPostOfflineDraftOptions) {
	const offlineDraft = ref<OfflineDraft | null>(null);
	const offlineDraftSavedAt = ref<string | null>(null);
	const offlineDraftSuppressed = ref(false);
	let offlineDraftTimer: TimerHandle | undefined;
	let offlineDraftCheckedScope: string | null = null;

	function cancelOfflineDraftTimer(): void {
		clearTimeout(offlineDraftTimer);
		offlineDraftTimer = undefined;
	}

	function persistOfflineDraft(): void {
		if (!options.isDirty.value || !options.canPersist()) return;
		offlineDraftSavedAt.value = writeOfflinePostDraft(options.draftScope(), options.formData.value);
	}

	function scheduleOfflineDraft(): void {
		cancelOfflineDraftTimer();
		offlineDraftTimer = setTimeout(() => {
			offlineDraftTimer = undefined;
			persistOfflineDraft();
		}, OFFLINE_DRAFT_DEBOUNCE_MS);
	}

	function clearDraftScope(scope: string): void {
		clearOfflinePostDraft(scope);
	}

	function clearCurrentOfflineDraft(): void {
		cancelOfflineDraftTimer();
		clearDraftScope(options.draftScope());
		offlineDraftSavedAt.value = null;
	}

	function checkOfflineDraft(): void {
		const scope = options.draftScope();
		if (offlineDraftCheckedScope === scope) return;
		offlineDraftCheckedScope = scope;
		const draft = readOfflinePostDraft(scope);
		if (!draft) return;
		const restored = sanitizeOfflineDraftForm(draft.form, options.formData.value);
		if (JSON.stringify(restored) === options.snapshot()) {
			clearOfflinePostDraft(scope);
			return;
		}
		offlineDraft.value = { savedAt: draft.savedAt, form: restored };
		offlineDraftSavedAt.value = draft.savedAt;
	}

	function restoreOfflineDraft(): void {
		if (!offlineDraft.value) return;
		const restored = offlineDraft.value.form;
		offlineDraft.value = null;
		options.formData.value = restored;
		offlineDraftSavedAt.value = writeOfflinePostDraft(options.draftScope(), restored);
	}

	function discardOfflineDraft(): void {
		offlineDraft.value = null;
		clearCurrentOfflineDraft();
	}

	function formatOfflineDraftTime(savedAt: string): string {
		const parsed = parseApiDate(savedAt);
		if (!parsed) return savedAt;
		return parsed.toLocaleString(localeTag(options.locale.value), {
			month: "short",
			day: "numeric",
			hour: "2-digit",
			minute: "2-digit",
		});
	}

	return {
		offlineDraft,
		offlineDraftSavedAt,
		offlineDraftSuppressed,
		cancelOfflineDraftTimer,
		clearCurrentOfflineDraft,
		clearDraftScope,
		checkOfflineDraft,
		discardOfflineDraft,
		formatOfflineDraftTime,
		persistOfflineDraft,
		restoreOfflineDraft,
		scheduleOfflineDraft,
	};
}
