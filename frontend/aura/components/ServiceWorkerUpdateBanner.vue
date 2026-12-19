<script setup lang="ts">
/**
 * App-wide prompt for a waiting service-worker update.
 *
 * The worker waits instead of auto-activating so a reload never mixes old
 * page assets with new worker responses. The reader chooses when to activate
 * the waiting worker and reload; the banner can be dismissed until the next
 * update signal.
 */
import { ref, watch } from "vue";

import { useServiceWorkerUpdate } from "~~/composables/useServiceWorkerUpdate";

const { t } = useLang();
const { updateAvailable, applyingUpdate, applyUpdate } = useServiceWorkerUpdate();
const dismissed = ref(false);

watch(updateAvailable, (available) => {
	if (available) dismissed.value = false;
});

function dismiss() {
	if (!applyingUpdate.value) dismissed.value = true;
}
</script>

<template>
	<Teleport to="body">
		<div
			v-if="updateAvailable && !dismissed"
			data-testid="sw-update-banner"
			aria-live="polite"
			class="fixed bottom-4 left-4 z-[100] flex max-w-md items-start gap-3 rounded-xl border border-sky-200 bg-white p-4 shadow-lg dark:border-sky-800 dark:bg-gray-900"
		>
			<Icon
				icon="lucide:refresh-cw"
				class="mt-0.5 w-5 h-5 shrink-0 text-sky-500"
				aria-hidden="true"
				role="presentation"
			/>
			<div class="min-w-0 flex-1">
				<p class="text-sm font-medium text-gray-900 dark:text-gray-100">
					{{ t("common.update.available") }}
				</p>
				<p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
					{{ t("common.update.hint") }}
				</p>
				<div class="mt-3 flex flex-wrap items-center gap-2">
					<button
						type="button"
						data-testid="sw-update-apply"
						:disabled="applyingUpdate"
						class="inline-flex items-center rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-60 transition-colors"
						@click="applyUpdate"
					>
						{{ applyingUpdate ? t("common.update.applying") : t("common.update.apply") }}
					</button>
					<button
						type="button"
						data-testid="sw-update-dismiss"
						:disabled="applyingUpdate"
						class="inline-flex items-center rounded-lg px-2.5 py-1.5 text-xs font-medium text-gray-500 hover:bg-gray-100 hover:text-gray-700 disabled:cursor-not-allowed disabled:opacity-60 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200 transition-colors"
						@click="dismiss"
					>
						{{ t("common.update.later") }}
					</button>
				</div>
			</div>
		</div>
	</Teleport>
</template>
