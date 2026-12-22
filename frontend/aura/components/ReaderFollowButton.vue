<script setup lang="ts">
/**
 * Inline follow toggle on a public reader profile. State seeds from the
 * profile payload (`is_following`); guests/self-profiles get no control.
 */
import { computed, ref, watch } from "vue";
import { followReader, unfollowReader } from "~~/api/reader/follows";
import { useLang } from "~~/composables/useLang";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useReaderEntityFollow } from "~~/composables/useReaderEntityFollow";
import FollowErrorBubble from "~~/components/FollowErrorBubble.vue";

defineOptions({ name: "ReaderFollowButton" });

const props = defineProps<{
	readerId: number;
	/** The caller's own stance from the profile payload (false for guests). */
	initialFollowing: boolean;
	/** Public follower count from the profile payload. */
	initialFollowerCount: number;
}>();

const { t } = useLang();
const { isAuthenticated: signedIn, reader } = useReaderAuth();

// A reader viewing their OWN profile: the server rejects self-follow anyway,
// and a "Follow yourself" button is noise — hide it (the count still shows).
const isSelf = computed(() => signedIn.value && reader.value?.id === props.readerId);

const followerCount = ref(props.initialFollowerCount);

const {
	following,
	busy: followBusy,
	followError,
	sessionExpired,
	toggleFollow,
	reset: resetFollowState,
} = useReaderEntityFollow(
	() => props.readerId,
	{
		follow: followReader,
		unfollow: unfollowReader,
	},
	{
		signedIn,
		initialFollowing: () => props.initialFollowing,
		onFollowingChange: (following) => {
			followerCount.value = Math.max(0, followerCount.value + (following ? 1 : -1));
		},
	},
);

watch(
	() => [props.readerId, props.initialFollowing, props.initialFollowerCount] as const,
	([id, _isFollowing, count]) => {
		// Reset to the profile's freshest state when the page targets another
		// reader or the profile reloads (SPA nav regression guard).
		resetFollowState();
		followerCount.value = id === props.readerId ? count : 0;
	},
	{ immediate: true },
);

const followerCountLabel = computed(() =>
	t(
		followerCount.value === 1
			? "readerProfile.followerCountOne"
			: "readerProfile.followerCountMany",
		{
			count: followerCount.value,
		},
	),
);
</script>

<template>
	<span class="relative inline-flex items-center gap-3">
		<FollowErrorBubble :message="followError ? t('readerProfile.followFailed') : ''" />
		<!-- Follower count — public, every visitor sees it (like an author-follow
			 count). Rendered as a span even for guests, so the profile header is
			 not just a blank gap when signed out. -->
		<span
			class="inline-flex items-center gap-1 text-sm text-gray-500 dark:text-gray-400"
			:aria-label="followerCountLabel"
		>
			<Icon icon="lucide:users" class="w-4 h-4" aria-hidden="true" />
			{{ followerCountLabel }}
		</span>
		<!-- Live region: the count bumps after a round-trip; re-announce the
			 settled label (HeaderSearch pattern). -->
		<span class="sr-only" role="status" aria-live="polite">{{ followerCountLabel }}</span>
		<button
			v-if="signedIn && !isSelf"
			type="button"
			:disabled="followBusy"
			:title="t(following ? 'readerProfile.followingTitle' : 'readerProfile.followTitle')"
			:aria-pressed="following ? 'true' : 'false'"
			:aria-busy="followBusy"
			class="inline-flex items-center gap-1 text-sm font-medium transition-colors disabled:opacity-60"
			:class="
				following
					? 'text-emerald-600 dark:text-emerald-400 hover:text-emerald-700 dark:hover:text-emerald-300'
					: 'text-blue-600 dark:text-blue-400 hover:text-blue-700 dark:hover:text-blue-300'
			"
			@click="toggleFollow"
		>
			<Icon :icon="following ? 'lucide:user-check' : 'lucide:user-plus'" class="w-4 h-4" />
			{{ t(following ? "readerProfile.following" : "readerProfile.follow") }}
		</button>
		<span
			v-if="sessionExpired"
			class="inline-flex items-center gap-1.5 text-[10px] font-medium text-amber-700 dark:text-amber-300"
		>
			{{ t("common.sessionExpired") }}
			<NuxtLink to="/login" class="font-semibold underline underline-offset-2 hover:opacity-80">
				{{ t("reader.nav.signIn") }}
			</NuxtLink>
		</span>
	</span>
</template>
