import { computed, ref, toValue } from "vue";
import type { MaybeRefOrGetter } from "vue";

import { apiErrorMessage } from "~~/api/errors";
import { useLang } from "./useLang";

export interface TaxonomyAdminItem {
	id: number;
	name: string;
	post_count?: number;
}

export interface TaxonomyMergeResult {
	source_name: string;
	target_name: string;
	moved_posts: number;
	moved_follows: number;
	deduplicated_posts: number;
	deduplicated_follows: number;
}

export interface UseAdminTaxonomyOptions {
	/** i18n namespace holding the surface copy (admin.categories / admin.tags). */
	namespace: "admin.categories" | "admin.tags";
	items: MaybeRefOrGetter<TaxonomyAdminItem[] | null | undefined>;
	create: (name: string) => Promise<unknown>;
	update: (id: number, name: string) => Promise<unknown>;
	remove: (id: number) => Promise<unknown>;
	merge: (sourceId: number, targetId: number) => Promise<TaxonomyMergeResult>;
	refresh: () => Promise<unknown> | unknown;
}

/**
 * Shared state/actions for the admin category and tag managers: create, inline
 * rename, delete confirmation, client-side search, and merge-with-target
 * dialog. Templates differ per surface, but the mutation lifecycle (single-
 * flight guard, localized error handling, refresh after write) is identical.
 */
export function useAdminTaxonomy(options: UseAdminTaxonomyOptions) {
	const { t } = useLang();
	const newName = ref("");
	const isProcessing = ref(false);
	const editingId = ref<number | null>(null);
	const editingName = ref("");
	const actionError = ref<string | null>(null);
	const mergeSuccess = ref<string | null>(null);
	const mergeSource = ref<TaxonomyAdminItem | null>(null);
	const mergeTargetId = ref<number | null>(null);
	const mergeError = ref<string | null>(null);
	const search = ref("");

	const items = () => toValue(options.items) ?? [];

	const mergeTargetOptions = computed(() =>
		items().filter((item) => item.id !== mergeSource.value?.id),
	);
	const selectedMergeTarget = computed(() => {
		if (mergeTargetId.value === null) return null;
		return items().find((item) => item.id === mergeTargetId.value) ?? null;
	});
	const visibleItems = computed(() => {
		const q = search.value.trim().toLowerCase();
		if (!q) return items();
		return items().filter((item) => item.name.toLowerCase().includes(q));
	});

	function getErrorMessage(error: unknown): string {
		return apiErrorMessage(error, t(`${options.namespace}.operationFailed`));
	}

	async function handleCreate() {
		if (isProcessing.value) return; // single-flight — Enter in the form can fire
		if (!newName.value.trim()) return;
		isProcessing.value = true;
		actionError.value = null;
		try {
			await options.create(newName.value.trim());
			newName.value = "";
			await options.refresh();
		} catch (error) {
			actionError.value = getErrorMessage(error);
		} finally {
			isProcessing.value = false;
		}
	}

	async function startEdit(item: TaxonomyAdminItem) {
		editingId.value = item.id;
		editingName.value = item.name;
	}

	/** Abandon an in-progress edit; Cancel/Escape restores the row. */
	function cancelEdit() {
		editingId.value = null;
		editingName.value = "";
	}

	async function confirmEdit(id: number) {
		if (isProcessing.value) return; // single-flight
		if (!editingName.value.trim()) return;
		isProcessing.value = true;
		actionError.value = null;
		try {
			await options.update(id, editingName.value.trim());
			editingId.value = null;
			await options.refresh();
		} catch (error) {
			actionError.value = getErrorMessage(error);
		} finally {
			isProcessing.value = false;
		}
	}

	async function handleDelete(id: number) {
		if (isProcessing.value) return; // single-flight
		if (!confirm(t(`${options.namespace}.confirmDelete`))) return;
		isProcessing.value = true;
		actionError.value = null;
		try {
			await options.remove(id);
			await options.refresh();
		} catch (error) {
			actionError.value = getErrorMessage(error);
		} finally {
			isProcessing.value = false;
		}
	}

	function openMergeDialog(item: TaxonomyAdminItem) {
		if (isProcessing.value) return;
		mergeSource.value = item;
		mergeTargetId.value = null;
		mergeError.value = null;
		mergeSuccess.value = null;
	}

	function closeMergeDialog() {
		if (isProcessing.value) return;
		mergeSource.value = null;
		mergeTargetId.value = null;
		mergeError.value = null;
	}

	async function handleMerge() {
		if (isProcessing.value || !mergeSource.value) return;
		const targetId = mergeTargetId.value;
		if (!targetId || targetId === mergeSource.value.id) return;
		isProcessing.value = true;
		mergeError.value = null;
		mergeSuccess.value = null;
		const sourceId = mergeSource.value.id;
		try {
			const result = await options.merge(sourceId, targetId);
			mergeSource.value = null;
			mergeTargetId.value = null;
			mergeSuccess.value = t(`${options.namespace}.mergeSuccess`, {
				source: result.source_name,
				target: result.target_name,
				moved_posts: result.moved_posts,
				moved_follows: result.moved_follows,
				deduplicated_posts: result.deduplicated_posts,
				deduplicated_follows: result.deduplicated_follows,
			});
			await options.refresh();
		} catch (error) {
			mergeError.value = getErrorMessage(error);
		} finally {
			isProcessing.value = false;
		}
	}

	return {
		newName,
		isProcessing,
		editingId,
		editingName,
		actionError,
		mergeSuccess,
		mergeSource,
		mergeTargetId,
		mergeError,
		mergeTargetOptions,
		selectedMergeTarget,
		search,
		visibleItems,
		handleCreate,
		startEdit,
		cancelEdit,
		confirmEdit,
		handleDelete,
		openMergeDialog,
		closeMergeDialog,
		handleMerge,
	};
}
