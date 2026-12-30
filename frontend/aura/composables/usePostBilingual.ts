import { computed, ref, watch, type ComputedRef, type Ref } from "vue";

import { getPostTranslation, type PostDetail, type PostTranslationPair } from "~~/api/public/posts";
import { useLatestRequest } from "./useLatestRequest";

/**
 * Side-by-side bilingual reading state for a post detail page: the shareable
 * `?bilingual=1` toggle, lazy fetch of the public translation pair, and reset
 * when the route query or the post slug changes.
 */
export function usePostBilingual(
	post: Ref<PostDetail | null | undefined>,
	translations: ComputedRef<PostDetail["translations"]>,
) {
	const route = useRoute();
	const bilingual = ref(route.query?.bilingual === "1" && translations.value.length > 0);
	const bilingualEnabled = computed(() => bilingual.value && translations.value.length > 0);
	const translationPair = ref<PostTranslationPair | null>(null);
	const translationPairLoading = ref(false);
	const translationPairError = ref(false);
	const bilingualPeer = computed(() => translationPair.value?.post ?? null);
	const translationPairRequest = useLatestRequest();

	async function loadTranslationPair() {
		if (!bilingualEnabled.value || !post.value?.slug) return;
		const seq = translationPairRequest.start();
		translationPairLoading.value = true;
		translationPairError.value = false;
		try {
			const pair = await getPostTranslation(post.value.slug);
			if (!translationPairRequest.isCurrent(seq)) return;
			translationPair.value = pair;
		} catch {
			if (!translationPairRequest.isCurrent(seq)) return;
			translationPair.value = null;
			translationPairError.value = true;
		} finally {
			if (translationPairRequest.isCurrent(seq)) translationPairLoading.value = false;
		}
	}

	function toggleBilingual() {
		if (!translations.value.length) return;
		bilingual.value = !bilingual.value;
		if (bilingualEnabled.value) void loadTranslationPair();
		else translationPair.value = null;
		void navigateTo(
			{
				query: {
					...route.query,
					bilingual: bilingual.value ? "1" : undefined,
				},
			},
			{ replace: true },
		);
	}

	watch(
		() => route.query?.bilingual,
		(value) => {
			const next = translations.value.length > 0 && value === "1";
			if (next === bilingual.value) return;
			bilingual.value = next;
			if (bilingualEnabled.value) void loadTranslationPair();
			else translationPair.value = null;
		},
	);

	watch(
		() => post.value?.slug,
		() => {
			bilingual.value = translations.value.length > 0 && route.query?.bilingual === "1";
			translationPair.value = null;
			if (bilingualEnabled.value) void loadTranslationPair();
		},
	);

	return {
		bilingual,
		bilingualEnabled,
		translationPairLoading,
		translationPairError,
		bilingualPeer,
		loadTranslationPair,
		toggleBilingual,
	};
}
