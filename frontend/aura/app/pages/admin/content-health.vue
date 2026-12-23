<!--
  Admin Content Health Page
  Runs the bounded content health audit and renders loading/empty/error states
  through the shared ContentHealthPanel, with an explicit refresh action.
-->
<script setup lang="ts">
import ContentHealthPanel from "~~/components/ContentHealthPanel.vue";
import { useAdminContentHealth } from "~~/api/admin/content-health";
import { useAdminTitle } from "~~/composables/useSeo";

definePageMeta({ layout: "admin" });

const { t } = useLang();

useAdminTitle("admin.contentHealth.seoTitle");

const { data, pending, error, refresh } = await useAdminContentHealth();
const refreshing = ref(false);

async function handleRefresh() {
	if (refreshing.value) return;
	refreshing.value = true;
	try {
		await refresh();
	} finally {
		refreshing.value = false;
	}
}
</script>

<template>
	<div>
		<div class="mb-6">
			<h1
				class="text-2xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
			>
				{{ t("admin.contentHealth.title") }}
			</h1>
		</div>
		<ContentHealthPanel
			:report="data"
			:pending="pending"
			:error="error"
			:refreshing="refreshing"
			@refresh="handleRefresh"
		/>
	</div>
</template>
