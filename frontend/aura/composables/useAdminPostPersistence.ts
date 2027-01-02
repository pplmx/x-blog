import type { ComputedRef, Ref } from "vue";
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { onBeforeRouteLeave } from "vue-router";

import type { PostCreate, PostForm, PostUpdate } from "~~/api/admin/posts";
import { createAdminPost, updateAdminPost } from "~~/api/admin/posts";
import { useAdminPostOfflineDraft } from "~~/composables/useAdminPostOfflineDraft";
import { generateSlug } from "~~/utils/slug";

export type AdminPostAutoSaveStatus = "idle" | "saving" | "saved" | "error";
export type AdminPostPersistKind = "autosave" | "create" | "update";

const AUTOSAVE_DEBOUNCE_MS = 800;
const AUTOSAVE_WAIT_TIMEOUT_MS = 3000;
type TimerHandle = Parameters<typeof clearTimeout>[0];

export interface AdminPostPersistenceOptions {
	isNew: boolean;
	postId: number | null;
	hydratedId: Ref<number | null>;
	currentPostId: ComputedRef<number | null>;
	formData: Ref<PostForm>;
	tags: Ref<Array<{ id: number; name: string }>>;
	isNotifying: Ref<boolean>;
	t: (key: string, params?: Record<string, string | number>) => string;
	locale: Ref<string>;
	navigate: (path: string, options?: { replace?: boolean }) => unknown;
	onPersisted?: (kind: AdminPostPersistKind) => void;
}

/**
 * Autosave, manual save, dirty tracking, route-leave/beforeunload guards, and
 * offline draft recovery for the admin post editor. Extracted from the page so
 * the persistence state machine (including race guards and waiters) lives in
 * one testable module instead of the 1000-line SFC.
 */
export function useAdminPostPersistence(options: AdminPostPersistenceOptions) {
	const { formData, postId, isNew, hydratedId, currentPostId, t } = options;

	const isSubmitting = ref(false);
	const submitError = ref<string | null>(null);
	const saveSuccess = ref(false);
	let saveSuccessTimer: TimerHandle | undefined;

	type AutoSaveStatus = AdminPostAutoSaveStatus;
	const autoSaveStatus = ref<AutoSaveStatus>("idle");
	const autoSaveError = ref<string | null>(null);
	let autosaveTimer: TimerHandle | undefined;
	let autosaveInFlight = false;
	let autosaveQueued = false;
	let autosaveSuspended = false;
	/** True while a route-leave flush runs: skip the new-draft URL bridge. */
	let isLeavingRoute = false;
	/** Id of the draft created from a /admin/posts/new session. */
	let autosavedId: number | null = null;
	let autosaveWaiters: Array<() => void> = [];

	const isDirty = ref(false);
	let loadedSnapshot = "";
	function snapshot(): string {
		return JSON.stringify(formData.value);
	}

	const offline = useAdminPostOfflineDraft({
		formData,
		isDirty,
		snapshot,
		canPersist: () => loadedSnapshot !== "",
		draftScope: () => {
			const id = currentPostId.value;
			return id == null ? "new" : String(id);
		},
		locale: options.locale,
	});

	const discardRequested = ref(false);

	/** Mark the current form as the persisted server/new baseline. */
	function markLoaded(): void {
		loadedSnapshot = snapshot();
		isDirty.value = false;
		offline.checkOfflineDraft();
	}

	/** Park manual-Save/notify callers until the autosave pipeline drains. */
	function waitForAutosaveIdle(): Promise<void> {
		if (!autosaveInFlight && !autosaveQueued) return Promise.resolve();
		return new Promise((resolve) => {
			const waiter = () => resolve();
			autosaveWaiters.push(waiter);
			setTimeout(() => {
				const i = autosaveWaiters.indexOf(waiter);
				if (i >= 0) autosaveWaiters.splice(i, 1);
				resolve();
			}, AUTOSAVE_WAIT_TIMEOUT_MS);
		});
	}

	function shouldWaitForAutosaveBeforeAction(): boolean {
		// Both create and update autosaves can race a manual action: an
		// in-flight update(A) landing after manual save(B) would overwrite the
		// newer form on the server. Always drain the autosave pipeline first.
		return autosaveInFlight || autosaveQueued;
	}

	async function ensureSavedForPostAction(): Promise<boolean> {
		if (isDirty.value) {
			await waitForAutosaveIdle();
			if (isDirty.value) {
				await runAutosave();
			}
			if (isDirty.value) return false;
		}
		return true;
	}

	/** Normalize form -> wire payload: unset timestamps/taxonomy become null. */
	function serializePayload(): PostUpdate {
		const payload = { ...formData.value };
		payload.publish_at = payload.publish_at ? toUtcNaiveIso(payload.publish_at) : null;
		payload.category_id = payload.category_id ?? null;
		payload.series_id = payload.series_id ?? null;
		return payload;
	}

	function withCreateTags(payload: PostUpdate): PostCreate {
		const tagIds = payload.tag_ids ?? [];
		const { tag_ids: _tagIds, ...rest } = payload;
		return {
			...rest,
			tags: options.tags.value.filter((tag) => tagIds.includes(tag.id)).map((tag) => tag.name),
		} as PostCreate;
	}

	function toUtcNaiveIso(localValue: string): string {
		if (!localValue) return "";
		const d = new Date(localValue);
		if (Number.isNaN(d.getTime())) return "";
		return `${d.toISOString().slice(0, 16)}:00`;
	}

	function draftScope(): string {
		const id = currentPostId.value;
		return id == null ? "new" : String(id);
	}

	function scheduleAutosave(): void {
		clearTimeout(autosaveTimer);
		autosaveTimer = setTimeout(() => {
			autosaveTimer = undefined;
			void runAutosave();
		}, AUTOSAVE_DEBOUNCE_MS);
	}

	async function runAutosave(force = false): Promise<void> {
		if (autosaveInFlight) {
			autosaveQueued = true;
			return;
		}
		if (autosaveSuspended) return;
		if (isSubmitting.value || (options.isNotifying.value && !force)) return;
		if (!isDirty.value) return;

		let startedSnapshot = snapshot();
		const draftScopeAtStart = draftScope();
		const payload = serializePayload();

		let targetId: number | null = postId;
		const wasCreate = targetId === null && autosavedId === null;
		if (targetId === null) {
			targetId = autosavedId;
			if (targetId === null) {
				if (!payload.title) return;
				if (!payload.slug) payload.slug = generateSlug(payload.title);
				if (!payload.slug) return;
			}
		}

		autosaveInFlight = true;
		autoSaveStatus.value = "saving";
		autoSaveError.value = null;
		try {
			const created =
				targetId === null
					? await createAdminPost(withCreateTags(payload))
					: await updateAdminPost(targetId, payload);
			const createdId = created.id;
			if (wasCreate && createdId !== null && payload.slug && !formData.value.slug) {
				// The create used a generated slug; keep the editor in sync so the
				// next update does not send an empty (422-invalid) slug.
				formData.value.slug = payload.slug;
				try {
					const baseline = JSON.parse(startedSnapshot) as Record<string, unknown>;
					baseline.slug = payload.slug;
					startedSnapshot = JSON.stringify(baseline);
				} catch {
					/* non-JSON snapshot fallback leaves dirty detection conservative */
				}
			}
			if (targetId === null && createdId !== null) {
				autosavedId = createdId;
				hydratedId.value = createdId;
				// A draft now exists: bridge /admin/posts/new to its canonical URL
				// even if the author kept typing while the create was in flight.
				// Otherwise queued autosaves target the created id while the URL
				// stays /new, and a refresh starts a fresh form (duplicate draft).
				if (!isLeavingRoute) {
					options.navigate(`/admin/posts/${createdId}`, { replace: true });
				}
			}
			loadedSnapshot = startedSnapshot;
			isDirty.value = snapshot() !== startedSnapshot;
			autoSaveStatus.value = isDirty.value ? "saving" : "saved";
			if (draftScope() !== draftScopeAtStart) offline.clearDraftScope(draftScopeAtStart);
			if (isDirty.value) {
				offline.persistOfflineDraft();
			} else {
				offline.clearCurrentOfflineDraft();
			}
			options.onPersisted?.("autosave");
		} catch (err) {
			const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
			autoSaveError.value = typeof detail === "string" ? detail : t("admin.postEdit.autoSaveError");
			autoSaveStatus.value = "error";
			offline.persistOfflineDraft();
		} finally {
			autosaveInFlight = false;
			if (autosaveQueued) {
				autosaveQueued = false;
				clearTimeout(autosaveTimer);
				autosaveTimer = undefined;
				void runAutosave();
			}
			if (!autosaveInFlight && !autosaveQueued && autosaveWaiters.length > 0) {
				const waiters = autosaveWaiters;
				autosaveWaiters = [];
				for (const resolve of waiters) resolve();
			}
		}
	}

	function onBeforeUnload(e: BeforeUnloadEvent) {
		if (isDirty.value) offline.persistOfflineDraft();
		if (isDirty.value) void runAutosave();
		if (isDirty.value) {
			e.preventDefault();
			e.returnValue = "";
		}
	}

	watch(
		formData,
		() => {
			if (autosaveSuspended) return;
			if (loadedSnapshot !== "" && snapshot() !== loadedSnapshot) {
				isDirty.value = true;
				scheduleAutosave();
				offline.scheduleOfflineDraft();
			}
		},
		{ deep: true },
	);

	onMounted(() => {
		if (!postId) markLoaded();
		window.addEventListener("beforeunload", onBeforeUnload);
	});

	onBeforeUnmount(() => {
		clearTimeout(autosaveTimer);
		autosaveTimer = undefined;
		offline.cancelOfflineDraftTimer();
		if (isDirty.value && !discardRequested.value && !offline.offlineDraftSuppressed.value) {
			offline.persistOfflineDraft();
		}
		window.removeEventListener("beforeunload", onBeforeUnload);
	});

	onBeforeRouteLeave(async () => {
		if (discardRequested.value) return true;
		if (!isDirty.value) return true;
		isLeavingRoute = true;
		clearTimeout(autosaveTimer);
		autosaveTimer = undefined;
		await runAutosave();
		if (isDirty.value) {
			const confirmed =
				typeof window !== "undefined" && typeof window.confirm === "function"
					? window.confirm(t("admin.postEdit.confirmDiscard"))
					: true;
			if (confirmed) {
				offline.offlineDraftSuppressed.value = true;
				offline.offlineDraft.value = null;
				offline.clearCurrentOfflineDraft();
			}
			return confirmed;
		}
		return true;
	});

	async function handleSubmit(e: Event) {
		e.preventDefault();
		if (isSubmitting.value) return;
		isSubmitting.value = true;
		submitError.value = null;

		try {
			if (shouldWaitForAutosaveBeforeAction()) {
				await waitForAutosaveIdle();
			}
			if (shouldWaitForAutosaveBeforeAction()) {
				// The bounded wait timed out while an older autosave is still in
				// flight — saving now would allow that stale write to land after
				// this newer snapshot.
				submitError.value = t("admin.postEdit.autoSaveBusy");
				return;
			}
			// Cancel any debounced autosave that has not fired: the manual save
			// below becomes the authoritative write for this snapshot.
			clearTimeout(autosaveTimer);
			autosaveTimer = undefined;

			let startedSnapshot = snapshot();
			const draftScopeAtStart = draftScope();
			const payload = serializePayload();
			if (isNew && !payload.slug && payload.title) {
				payload.slug = generateSlug(payload.title);
			}

			const targetId = postId ?? autosavedId;
			if (targetId === null) {
				const created = await createAdminPost(withCreateTags(payload));
				if (created.id !== null) {
					autosavedId = created.id;
					hydratedId.value = created.id;
					if (payload.slug && !formData.value.slug) {
						formData.value.slug = payload.slug;
						try {
							const baseline = JSON.parse(startedSnapshot) as Record<string, unknown>;
							baseline.slug = payload.slug;
							startedSnapshot = JSON.stringify(baseline);
						} catch {
							/* keep conservative dirty state */
						}
					}
				}
				options.onPersisted?.("create");
				options.navigate(`/admin/posts/${created.id}`, { replace: true });
			} else {
				await updateAdminPost(targetId, payload);
				options.onPersisted?.("update");
				clearTimeout(saveSuccessTimer);
				saveSuccessTimer = undefined;
				saveSuccess.value = true;
				saveSuccessTimer = setTimeout(() => {
					saveSuccess.value = false;
					saveSuccessTimer = undefined;
				}, 3000);
			}
			loadedSnapshot = startedSnapshot;
			isDirty.value = snapshot() !== startedSnapshot;
			if (draftScope() !== draftScopeAtStart) offline.clearDraftScope(draftScopeAtStart);
			if (isDirty.value) {
				autoSaveStatus.value = "saving";
				offline.persistOfflineDraft();
				scheduleAutosave();
			} else {
				autoSaveStatus.value = "saved";
				offline.clearCurrentOfflineDraft();
			}
		} catch (err) {
			const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
			submitError.value = typeof detail === "string" ? detail : t("admin.postEdit.saveError");
			offline.persistOfflineDraft();
			clearTimeout(saveSuccessTimer);
			saveSuccessTimer = undefined;
			saveSuccess.value = false;
		} finally {
			isSubmitting.value = false;
		}
	}

	/** Cancel pending autosaves and wait for any in-flight write before restore. */
	async function prepareForRevisionRestore(): Promise<boolean> {
		clearTimeout(autosaveTimer);
		autosaveTimer = undefined;
		autosaveQueued = false;
		if (autosaveInFlight) {
			await waitForAutosaveIdle();
		}
		if (autosaveInFlight) return false;
		autosaveSuspended = true;
		return true;
	}

	function finishRevisionRestore(): void {
		autosaveSuspended = false;
		clearTimeout(autosaveTimer);
		autosaveTimer = undefined;
	}

	function handleCancel() {
		if (isDirty.value && typeof window.confirm === "function") {
			if (!window.confirm(t("admin.postEdit.confirmDiscard"))) return;
		}
		discardRequested.value = true;
		isLeavingRoute = true;
		offline.offlineDraftSuppressed.value = true;
		offline.offlineDraft.value = null;
		offline.clearCurrentOfflineDraft();
		options.navigate("/admin/posts", { replace: true });
	}

	return {
		autoSaveError,
		autoSaveStatus,
		discardOfflineDraft: offline.discardOfflineDraft,
		ensureSavedForPostAction,
		finishRevisionRestore,
		formatOfflineDraftTime: offline.formatOfflineDraftTime,
		handleCancel,
		handleSubmit,
		isDirty,
		isSubmitting,
		markLoaded,
		offlineDraft: offline.offlineDraft,
		offlineDraftSavedAt: offline.offlineDraftSavedAt,
		prepareForRevisionRestore,
		restoreOfflineDraft: offline.restoreOfflineDraft,
		runAutosave,
		saveSuccess,
		shouldWaitForAutosaveBeforeAction,
		submitError,
		waitForAutosaveIdle,
	};
}
