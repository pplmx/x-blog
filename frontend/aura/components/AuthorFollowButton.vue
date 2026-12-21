<script setup lang="ts">
/**
 * Inline author-follow toggle on the post page. Guests see nothing; dead
 * sessions drop the token and show the sign-in prompt.
 */
import { watch } from "vue";
import {
	followReaderAuthor,
	getReaderAuthorFollows,
	unfollowReaderAuthor,
} from "~~/api/reader/follows";
import { useLang } from "~~/composables/useLang";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useReaderEntityFollow } from "~~/composables/useReaderEntityFollow";
import FollowErrorBubble from "~~/components/FollowErrorBubble.vue";

defineOptions({ name: "AuthorFollowButton" });

const props = defineProps<{
	authorId: number;
	authorName: string;
}>();

const { t } = useLang();
const { isAuthenticated: signedIn } = useReaderAuth();

const {
	following: followsAuthor,
	busy: followBusy,
	followError,
	sessionExpired,
	load: loadFollowState,
	toggleFollow,
	reset: resetFollowState,
} = useReaderEntityFollow(
	() => props.authorId,
	{
		getFollows: getReaderAuthorFollows,
		follow: followReaderAuthor,
		unfollow: unfollowReaderAuthor,
		entryId: (item) => item.author_id,
	},
	{ signedIn },
);

watch(
	[() => props.authorId, signedIn],
	() => {
		resetFollowState();
		if (signedIn.value) void loadFollowState();
	},
	{ immediate: true },
);
</script>

<template>
	<span class="relative inline-flex">
		<FollowErrorBubble :message="followError ? t('post.followAuthorFailed') : ''" />
		<button
			v-if="signedIn"
			type="button"
			:disabled="followBusy"
			:title="t(followsAuthor ? 'post.followingAuthorTitle' : 'post.followAuthorTitle')"
			:aria-pressed="followsAuthor ? 'true' : 'false'"
			:aria-busy="followBusy"
			class="inline-flex items-center gap-1 text-sm font-medium transition-colors disabled:opacity-60"
			:class="
				followsAuthor
					? 'text-fuchsia-500 hover:text-fuchsia-700'
					: 'text-gray-400 hover:text-blue-500'
			"
			@click="toggleFollow"
		>
			<Icon :icon="followsAuthor ? 'lucide:user-check' : 'lucide:user-plus'" class="w-3.5 h-3.5" />
			{{ t(followsAuthor ? "post.followingAuthor" : "post.followAuthor") }}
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
