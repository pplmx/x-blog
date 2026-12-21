<script setup lang="ts">
/** Inline follow + notification toggle for the current series (signed-in readers only). */
import { watch } from "vue";
import {
	followReaderSeries,
	getReaderSeriesFollows,
	setSeriesFollowNotify,
	unfollowReaderSeries,
} from "~~/api/reader/follows";
import { useLang } from "~~/composables/useLang";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useReaderEntityFollow } from "~~/composables/useReaderEntityFollow";
import FollowErrorBubble from "~~/components/FollowErrorBubble.vue";

defineOptions({ name: "SeriesFollowButton" });

const props = defineProps<{
	seriesId: number;
	seriesTitle: string;
}>();

const { t } = useLang();
// Reactive reader-auth singleton: after guardFollowFailure() drops the dead
// token, isAuthenticated flips to false and the control unmounts.
const { isAuthenticated: signedIn } = useReaderAuth();

const {
	following: followsSeries,
	notify: followNotify,
	busy: followBusy,
	followError,
	sessionExpired,
	load: loadFollowState,
	toggleFollow,
	toggleNotify,
	reset: resetFollowState,
} = useReaderEntityFollow(
	() => props.seriesId,
	{
		getFollows: getReaderSeriesFollows,
		follow: followReaderSeries,
		unfollow: unfollowReaderSeries,
		setNotify: setSeriesFollowNotify,
		entryId: (item) => item.id,
	},
	{ signedIn },
);

// (Re)load whenever the series or sign-in state changes.
watch(
	[() => props.seriesId, signedIn],
	() => {
		resetFollowState();
		if (signedIn.value) {
			void loadFollowState();
		}
	},
	{ immediate: true },
);
</script>

<template>
	<!-- Dead-session prompt sits OUTSIDE the signedIn gate: guardFollowFailure
	     drops the dead token, which flips signedIn off and unmounts the
	     control — the prompt must survive that to offer the way back in. -->
	<span
		v-if="sessionExpired"
		role="alert"
		class="inline-flex items-center gap-1.5 rounded-md border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/40 px-2 py-1 text-[10px] font-medium text-amber-700 dark:text-amber-300"
	>
		<Icon
			icon="lucide:triangle-alert"
			class="h-3 w-3 shrink-0"
			aria-hidden="true"
			role="presentation"
		/>
		{{ t("common.sessionExpired") }}
		<NuxtLink to="/login" class="font-semibold underline underline-offset-2 hover:opacity-80">
			{{ t("reader.nav.signIn") }}
		</NuxtLink>
	</span>
	<span v-if="signedIn" class="relative inline-flex items-center gap-2">
		<!-- Transient failure bubble: visible and announced via role=status when a
		     follow/notify call rejects. Anchored absolutely so it never shifts the
		     series nav row; dropped BELOW the control into the whitespace. -->
		<FollowErrorBubble :message="followError ? t('series.followFailed') : ''" />
		<button
			type="button"
			:disabled="followBusy"
			:title="`${seriesTitle} ${t(followsSeries ? 'series.followingNewPartsTitle' : 'series.followNewPartsTitle')}`"
			:aria-pressed="followsSeries ? 'true' : 'false'"
			:aria-busy="followBusy"
			class="inline-flex items-center gap-1 text-sm font-medium text-fuchsia-500 hover:text-fuchsia-700 transition-colors disabled:opacity-60"
			@click="toggleFollow"
		>
			<Icon
				:icon="followBusy ? 'lucide:loader-2' : followsSeries ? 'lucide:bell-ring' : 'lucide:bell'"
				class="w-4 h-4"
				:class="{ 'animate-spin': followBusy }"
			/>
			{{ t(followsSeries ? "series.followingNewParts" : "series.followNewParts") }}
		</button>
		<button
			v-if="followsSeries"
			type="button"
			:disabled="followBusy"
			:title="`${seriesTitle} ${t('series.notifyTitle')}`"
			:aria-pressed="followNotify ? 'true' : 'false'"
			:aria-busy="followBusy"
			class="inline-flex items-center gap-1 text-sm font-medium text-indigo-500 hover:text-indigo-700 transition-colors disabled:opacity-60"
			@click="toggleNotify"
		>
			<Icon
				:icon="followBusy ? 'lucide:loader-2' : followNotify ? 'lucide:bell' : 'lucide:bell-off'"
				class="w-4 h-4"
				:class="{ 'animate-spin': followBusy }"
			/>
			{{ t(followNotify ? "series.notifyOn" : "series.notifyOff") }}
		</button>
	</span>
</template>
