<script setup lang="ts">
import { useLang } from "~~/composables/useLang";
import { useReadingDensity } from "~~/composables/useReadingDensity";
import { useReadingPreferences } from "~~/composables/useReadingPreferences";

const emit = defineEmits<{ focusModeEnabled: [] }>();

const { t } = useLang();
const {
	increase: densityIncrease,
	decrease: densityDecrease,
	isMin: densityMin,
	isMax: densityMax,
} = useReadingDensity();
const {
	prefs: readingPrefs,
	setLeading,
	setWidth,
	setPalette,
	toggleFocusMode,
	toggleReduceMotion,
} = useReadingPreferences();

const leadingOptions = [
	{ value: "compact", labelKey: "post.readingPrefs.leadingCompact" },
	{ value: "standard", labelKey: "post.readingPrefs.leadingStandard" },
	{ value: "relaxed", labelKey: "post.readingPrefs.leadingRelaxed" },
] as const;
const widthOptions = [
	{ value: "standard", labelKey: "post.readingPrefs.widthStandard" },
	{ value: "wide", labelKey: "post.readingPrefs.widthWide" },
] as const;
const paletteOptions = [
	{ value: "default", labelKey: "post.readingPrefs.paletteDefault" },
	{ value: "warm", labelKey: "post.readingPrefs.paletteWarm" },
	{ value: "contrast", labelKey: "post.readingPrefs.paletteContrast" },
] as const;

function prefButtonClass(active: boolean): string {
	return active
		? "bg-gray-900 text-white dark:bg-gray-100 dark:text-gray-900"
		: "text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800";
}

function onToggleFocusMode(): void {
	toggleFocusMode();
	if (readingPrefs.value.focusMode) emit("focusModeEnabled");
}
</script>

<template>
	<div
		class="mt-8 flex flex-wrap items-center gap-x-5 gap-y-3"
		data-testid="reading-preferences"
		:aria-label="t('post.readingPrefs.label')"
	>
		<div class="flex items-center gap-2">
			<span class="text-sm text-gray-600 dark:text-gray-300">{{ t("post.density.label") }}</span>
			<span
				class="inline-flex items-center gap-1 border border-gray-200 dark:border-gray-700 rounded-full px-1 py-0.5"
				role="group"
				:aria-label="t('post.density.label')"
			>
				<button
					type="button"
					:disabled="densityMin"
					:aria-label="`A− ${t('post.density.decrease')}`"
					class="w-7 h-7 min-w-[44px] min-h-[44px] inline-flex items-center justify-center rounded-full text-sm text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 hover:text-gray-700 dark:hover:text-gray-200 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
					@click="densityDecrease"
				>
					A−
				</button>
				<button
					type="button"
					:disabled="densityMax"
					:aria-label="`A+ ${t('post.density.increase')}`"
					class="w-7 h-7 min-w-[44px] min-h-[44px] inline-flex items-center justify-center rounded-full text-base text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 hover:text-gray-700 dark:hover:text-gray-200 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
					@click="densityIncrease"
				>
					A+
				</button>
			</span>
		</div>

		<div class="flex items-center gap-2">
			<span class="text-sm text-gray-600 dark:text-gray-300">{{
				t("post.readingPrefs.leading")
			}}</span>
			<span
				class="inline-flex items-center gap-0.5 border border-gray-200 dark:border-gray-700 rounded-full p-0.5"
				role="group"
				:aria-label="t('post.readingPrefs.leading')"
			>
				<button
					v-for="option in leadingOptions"
					:key="option.value"
					type="button"
					:data-testid="`reader-leading-${option.value}`"
					:aria-pressed="readingPrefs.leading === option.value"
					:class="[
						'px-2.5 py-1 rounded-full text-xs font-medium transition-colors',
						prefButtonClass(readingPrefs.leading === option.value),
					]"
					@click="setLeading(option.value)"
				>
					{{ t(option.labelKey) }}
				</button>
			</span>
		</div>

		<div class="flex items-center gap-2">
			<span class="text-sm text-gray-600 dark:text-gray-300">{{
				t("post.readingPrefs.width")
			}}</span>
			<span
				class="inline-flex items-center gap-0.5 border border-gray-200 dark:border-gray-700 rounded-full p-0.5"
				role="group"
				:aria-label="t('post.readingPrefs.width')"
			>
				<button
					v-for="option in widthOptions"
					:key="option.value"
					type="button"
					:data-testid="`reader-width-${option.value}`"
					:aria-pressed="readingPrefs.width === option.value"
					:class="[
						'px-2.5 py-1 rounded-full text-xs font-medium transition-colors',
						prefButtonClass(readingPrefs.width === option.value),
					]"
					@click="setWidth(option.value)"
				>
					{{ t(option.labelKey) }}
				</button>
			</span>
		</div>

		<div class="flex items-center gap-2">
			<span class="text-sm text-gray-600 dark:text-gray-300">{{
				t("post.readingPrefs.palette")
			}}</span>
			<span
				class="inline-flex items-center gap-0.5 border border-gray-200 dark:border-gray-700 rounded-full p-0.5"
				role="group"
				:aria-label="t('post.readingPrefs.palette')"
			>
				<button
					v-for="option in paletteOptions"
					:key="option.value"
					type="button"
					:data-testid="`reader-palette-${option.value}`"
					:aria-pressed="readingPrefs.palette === option.value"
					:class="[
						'px-2.5 py-1 rounded-full text-xs font-medium transition-colors',
						prefButtonClass(readingPrefs.palette === option.value),
					]"
					@click="setPalette(option.value)"
				>
					{{ t(option.labelKey) }}
				</button>
			</span>
		</div>

		<div class="flex flex-wrap items-center gap-2">
			<button
				type="button"
				data-testid="reader-focus-toggle"
				:aria-pressed="readingPrefs.focusMode"
				:class="[
					'inline-flex items-center gap-1 rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium transition-colors',
					prefButtonClass(readingPrefs.focusMode),
				]"
				@click="onToggleFocusMode"
			>
				<Icon icon="lucide:focus" class="w-3.5 h-3.5" />
				{{ t("post.readingPrefs.focusMode") }}
			</button>
			<button
				type="button"
				data-testid="reader-motion-toggle"
				:aria-pressed="readingPrefs.reduceMotion"
				:class="[
					'inline-flex items-center gap-1 rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium transition-colors',
					prefButtonClass(readingPrefs.reduceMotion),
				]"
				@click="toggleReduceMotion"
			>
				<Icon icon="lucide:sparkles" class="w-3.5 h-3.5" />
				{{ t("post.readingPrefs.reduceMotion") }}
			</button>
		</div>
	</div>
</template>
