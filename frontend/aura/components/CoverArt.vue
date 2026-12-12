<script setup lang="ts">
import { coverGradient, coverTitle } from "~~/composables/useCoverImage";

const props = defineProps<{ title: string }>();
const colors = computed(() => coverGradient(props.title));
const label = computed(() => coverTitle(props.title));
</script>

<template>
	<div
		class="relative w-full h-full overflow-hidden"
		:style="{ background: `linear-gradient(135deg, ${colors.start}, ${colors.end})` }"
		aria-hidden="true"
	>
		<span
			class="absolute inset-0 flex items-center justify-center px-8 text-center text-xl sm:text-2xl font-bold leading-snug text-white"
		>
			{{ label }}
		</span>
	</div>
</template>
