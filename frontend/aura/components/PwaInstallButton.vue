<script setup lang="ts">
/**
 * Footer install affordance shown only when the browser captured
 * beforeinstallprompt. Clicking invokes the native prompt; dismissing or
 * installing hides the button until the next captured prompt.
 */
import { computed, ref } from "vue";

import { usePwaInstall } from "~~/composables/usePwaInstall";

const { t } = useLang();
const { deferredPrompt, installed, promptInstall } = usePwaInstall();
const prompting = ref(false);
const canInstall = computed(() => deferredPrompt.value !== null && !installed.value);

async function install() {
	if (prompting.value || !canInstall.value) return;
	prompting.value = true;
	try {
		await promptInstall();
	} finally {
		prompting.value = false;
	}
}
</script>

<template>
	<button
		v-if="canInstall"
		type="button"
		data-testid="pwa-install-button"
		class="inline-flex items-center gap-1 hover:text-gray-700 dark:hover:text-gray-200 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
		:disabled="prompting"
		:title="t('common.pwa.installHint')"
		@click="install"
	>
		<Icon icon="lucide:download" class="w-4 h-4" />
		{{ prompting ? t("common.pwa.installing") : t("common.pwa.install") }}
	</button>
</template>
