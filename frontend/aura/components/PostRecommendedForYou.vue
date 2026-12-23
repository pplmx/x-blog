<script setup lang="ts">
import { onMounted, ref, watch } from "vue";

import type { PostList } from "~~/api/contracts/shared";
import { getReaderRecommendations } from "~~/api/reader/history";
import { useLang } from "~~/composables/useLang";
import { useReaderAuth } from "~~/composables/useReaderAuth";

const { t } = useLang();
const { isAuthenticated } = useReaderAuth();

const personalRecs = ref<PostList[]>([]);
const personalRecsLoading = ref(false);

async function loadPersonalRecs() {
	if (!isAuthenticated.value) {
		personalRecs.value = [];
		return;
	}
	personalRecsLoading.value = true;
	try {
		const recs = await getReaderRecommendations(6);
		personalRecs.value = recs ?? [];
	} catch {
		personalRecs.value = [];
	} finally {
		personalRecsLoading.value = false;
	}
}

watch(isAuthenticated, (authed) => {
	if (!authed) {
		personalRecs.value = [];
		personalRecsLoading.value = false;
	}
});

onMounted(() => {
	// Personalized recommendations: affinity-based strip at the article end for
	// signed-in readers; loads once per mount.
	void loadPersonalRecs();
});
</script>

<template>
	<section
		v-if="isAuthenticated && (personalRecsLoading || personalRecs.length)"
		class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
	>
		<h2 class="text-xl font-bold text-gray-900 dark:text-gray-100 mb-6 flex items-center gap-2">
			<Icon icon="lucide:sparkles" class="w-5 h-5 text-fuchsia-500" />
			{{ t("post.recommendedForYou") }}
		</h2>
		<div v-if="personalRecsLoading" class="grid gap-4 sm:grid-cols-2">
			<div
				v-for="i in 2"
				:key="i"
				class="h-28 rounded-2xl border border-gray-100 dark:border-gray-800 animate-pulse"
			/>
		</div>
		<div v-else class="grid gap-4 sm:grid-cols-2">
			<NuxtLink
				v-for="rp in personalRecs.slice(0, 6)"
				:key="rp.id"
				:to="`/posts/${rp.slug}`"
				class="group relative p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-fuchsia-200 dark:hover:border-fuchsia-800 hover:shadow-lg transition-all duration-200"
			>
				<h3
					class="font-semibold text-gray-900 dark:text-gray-100 group-hover:text-fuchsia-600 dark:group-hover:text-fuchsia-400 transition-colors line-clamp-2"
				>
					{{ rp.title }}
				</h3>
				<p v-if="rp.excerpt" class="text-sm text-gray-600 dark:text-gray-400 mt-2 line-clamp-2">
					{{ rp.excerpt }}
				</p>
				<div class="flex items-center gap-3 mt-3 text-xs text-gray-600 dark:text-gray-300">
					<span>{{ rp.category?.name }}</span>
					<span>{{ t("post.views", { count: rp.views }) }}</span>
				</div>
			</NuxtLink>
		</div>
	</section>
</template>
