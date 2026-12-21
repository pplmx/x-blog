<script setup lang="ts">
const { t } = useLang();
</script>

<template>
	<p role="alert" class="mt-3 flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400">
		<Icon
			icon="lucide:triangle-alert"
			class="w-4 h-4 shrink-0"
			aria-hidden="true"
			role="presentation"
		/>
		{{ t("common.sessionExpired") }}
		<NuxtLink to="/login" class="font-medium underline underline-offset-2 hover:opacity-80">
			{{ t("reader.nav.signIn") }}
		</NuxtLink>
	</p>
</template>
