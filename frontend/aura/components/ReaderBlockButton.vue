<script setup lang="ts">
/** Inline Block/Unblock toggle on a public reader profile; block confirms first, unblock is one click. */
import { computed, ref, watch } from "vue";

import { blockReader, unblockReader } from "~~/api/reader/blocks";
import { useFollowSessionGuard } from "~~/composables/useFollowSessionGuard";
import { useLang } from "~~/composables/useLang";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useTransientError } from "~~/composables/useTransientError";
import FollowErrorBubble from "~~/components/FollowErrorBubble.vue";

defineOptions({ name: "ReaderBlockButton" });

const props = defineProps<{
	readerId: number;
	/** The caller's own stance from the profile payload (false for guests). */
	initialBlocked: boolean;
}>();

const { t } = useLang();
const { sessionExpired, guardFollowFailure } = useFollowSessionGuard();
const { isAuthenticated: signedIn, reader } = useReaderAuth();

// A reader viewing their OWN profile: blocking yourself is rejected server-side
// and the control is noise — hide it (mirrors the self-follow rule).
const isSelf = computed(() => signedIn.value && reader.value?.id === props.readerId);

const blocked = ref(props.initialBlocked);
const blockBusy = ref(false);
let blockSeq = 0;

watch(
	() => [props.readerId, props.initialBlocked] as const,
	([id, isBlocked]) => {
		// Reset to the profile's freshest state on SPA nav to another reader or
		// a profile reload (mirrors ReaderFollowButton's seq-owned resets).
		blockSeq += 1;
		blocked.value = id === props.readerId ? isBlocked : false;
		blockBusy.value = false;
	},
);

const { error: blockError, trigger: noteBlockError } = useTransientError();

async function applyBlock(nowBlocked: boolean) {
	if (blockBusy.value) return;
	blockBusy.value = true;
	const targetId = props.readerId;
	const seq = ++blockSeq;
	try {
		if (nowBlocked) {
			await blockReader(targetId);
			if (seq !== blockSeq || props.readerId !== targetId) return;
			blocked.value = true;
		} else {
			await unblockReader(targetId);
			if (seq !== blockSeq || props.readerId !== targetId) return;
			blocked.value = false;
		}
	} catch (cause) {
		if (seq !== blockSeq || props.readerId !== targetId) return;
		if (guardFollowFailure(cause)) return;
		// best-effort — keep current state on failure, but say so (the same
		// no-silent-noop rule as the follow button).
		noteBlockError();
	} finally {
		if (seq === blockSeq) blockBusy.value = false;
	}
}

async function toggleBlock() {
	// Blocking is a safety action; confirm the irreversible-ish step one-click
	// to avoid accidental blocks. Unblock restores immediately, no confirm.
	if (!blocked.value && !window.confirm(t("readerProfile.blockConfirm"))) return;
	await applyBlock(!blocked.value);
}
</script>

<template>
	<span class="relative inline-flex items-center">
		<FollowErrorBubble :message="blockError ? t('readerProfile.blockFailed') : ''" />
		<button
			v-if="signedIn && !isSelf"
			type="button"
			:disabled="blockBusy"
			:aria-pressed="blocked ? 'true' : 'false'"
			:aria-busy="blockBusy"
			:title="t(blocked ? 'readerProfile.blockedTitle' : 'readerProfile.blockTitle')"
			class="inline-flex items-center gap-1 text-sm font-medium transition-colors disabled:opacity-60"
			:class="
				blocked
					? 'text-amber-600 dark:text-amber-400 hover:text-amber-700 dark:hover:text-amber-300'
					: 'text-gray-400 dark:text-gray-500 hover:text-red-600 dark:hover:text-red-400'
			"
			@click="toggleBlock"
		>
			<Icon :icon="blocked ? 'lucide:user-x' : 'lucide:user-minus'" class="w-4 h-4" />
			{{ t(blocked ? "readerProfile.blocked" : "readerProfile.blockAction") }}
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
