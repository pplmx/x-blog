<script setup lang="ts">
import { useLang } from "~~/composables/useLang";

interface TocItem {
	id: string;
	text: string;
	level: number;
}

defineProps<{
	items: TocItem[];
	activeId: string;
}>();

const emit = defineEmits<{ select: [event: MouseEvent] }>();

const { t } = useLang();
</script>

<template>
	<nav
		v-if="items.length > 1"
		:aria-label="t('post.tableOfContents')"
		data-reading-chrome="toc"
		class="hidden xl:block w-64 shrink-0"
	>
		<div class="sticky top-24">
			<div class="border-l-2 border-gray-100 dark:border-gray-800 pl-4 space-y-1">
				<a
					v-for="item in items"
					:key="item.id"
					:href="`#${item.id}`"
					:aria-current="activeId === item.id ? 'location' : undefined"
					:style="{ marginLeft: item.level === 1 ? '0px' : `${(item.level - 1) * 16}px` }"
					:class="[
						'block text-sm py-1.5 transition-all duration-200 border-l-2 -ml-[18px] pl-3',
						activeId === item.id
							? 'text-blue-600 dark:text-blue-400 border-blue-500 font-medium'
							: 'text-gray-600 dark:text-gray-300 border-transparent hover:text-gray-700 dark:hover:text-gray-300 hover:border-gray-300',
					]"
					@click="emit('select', $event)"
				>
					{{ item.text }}
				</a>
			</div>
		</div>
	</nav>
</template>
