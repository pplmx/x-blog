<script setup lang="ts">
// Footer "Pages" links: the published static pages are only
// discoverable by URL unless the site links them somewhere, so the footer
// surfaces them. Client-side only (server: false) — the list must not add an
// SSR-blocking round trip to every page render.
import { computed } from "vue";
import { usePages } from "~~/api/public/pages";

const { t, locale } = useLang();
const { data: pages } = await usePages(() => locale.value);

// Keep only the active UI language (the API already filters published pages by
// language) and never repeat a slug. Missing language on legacy payloads is
// tolerated; drafts (if ever present in a payload) are filtered defensively.
const visiblePages = computed(() => {
	const activeLanguage = locale.value;
	const seen = new Set<string>();
	return (pages.value ?? []).filter((p) => {
		const row = p as typeof p & { published?: boolean };
		if (row.published === false) return false;
		if (p.language && p.language !== activeLanguage) return false;
		if (seen.has(p.slug)) return false;
		seen.add(p.slug);
		return true;
	});
});
// No published pages is a normal state (site owner hasn't created any), not
// an error — render nothing. A genuine failure also renders nothing rather
// than a dead link block; the pages remain reachable by URL.
</script>

<template>
	<nav v-if="visiblePages.length" class="mb-6" :aria-label="t('pages.footerLabel')">
		<NuxtLink
			v-for="p in visiblePages"
			:key="p.slug"
			:to="`/pages/${p.slug}`"
			:hreflang="p.language"
			:lang="p.language"
			class="inline-flex items-center gap-1 text-sm text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 transition-colors mr-4"
		>
			<Icon icon="lucide:file-text" class="w-3.5 h-3.5" />
			{{ p.title }}
		</NuxtLink>
	</nav>
</template>
