<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";

import { removeReaderAvatar, updateReaderProfile, uploadReaderAvatar } from "~~/api/reader/account";
import { apiErrorMessage } from "~~/api/errors";
import { useClipboardCopy } from "~~/composables/useClipboardCopy";
import { useLang } from "~~/composables/useLang";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import { useReaderAuth } from "~~/composables/useReaderAuth";

const { t } = useLang();
const { reader, setProfile } = useReaderAuth();

const displayName = ref(reader.value?.display_name ?? "");
const bio = ref(reader.value?.bio ?? "");
const publicLikes = ref(reader.value?.public_likes ?? false);
const publicBookmarks = ref(reader.value?.public_bookmarks ?? false);
const { copiedKey, copy } = useClipboardCopy();
const savingProfile = ref(false);
const profileSaved = ref(false);
const profileFailed = ref(false);
// The backend's specific reason (e.g. a rate-limit "try again in 60s") shown
// instead of the generic fallback.
const profileFailedMessage = ref("");
// Monotonic profile-save guard so a newer save wins.
const profileSaveRequest = useLatestRequest();

// An empty-name submit still submits via Enter; flag it inline instead of
// swallowing it as a silent no-op.
const nameError = ref(false);
watch(displayName, () => {
	if (displayName.value.trim()) nameError.value = false;
});

async function copyPublicReadingList() {
	const id = reader.value?.id;
	if (!id) return;
	const url = new URL(`/readers/${id}?view=saved`, window.location.origin).toString();
	await copy("reading-list", url);
}

async function saveProfileName() {
	const name = displayName.value.trim();
	if (!name) {
		nameError.value = true;
		return;
	}
	// Re-entry guard + monotonic sequence: a second Enter while the first
	// request is in flight must not double-submit, and a slow first response
	// must not overwrite the reader's newer edit.
	if (savingProfile.value) return;
	const seq = profileSaveRequest.start();
	nameError.value = false;
	savingProfile.value = true;
	profileSaved.value = false;
	profileFailed.value = false;
	profileFailedMessage.value = "";
	try {
		const trimmedBio = bio.value.trim();
		const updated = await updateReaderProfile({
			display_name: name,
			bio: trimmedBio,
			public_likes: publicLikes.value,
			public_bookmarks: publicBookmarks.value,
		});
		if (!profileSaveRequest.isCurrent(seq)) return; // a newer save wins
		setProfile(updated);
		displayName.value = updated.display_name ?? "";
		bio.value = updated.bio ?? "";
		publicLikes.value = updated.public_likes ?? false;
		publicBookmarks.value = updated.public_bookmarks ?? false;
		profileSaved.value = true;
	} catch (err) {
		if (!profileSaveRequest.isCurrent(seq)) return;
		profileFailed.value = true;
		profileFailedMessage.value = apiErrorMessage(err, t("account.profile.saveFailed"));
	} finally {
		if (profileSaveRequest.isCurrent(seq)) savingProfile.value = false;
	}
}

/* Avatar ---------------------------------------------------------------- */
const avatarPreview = ref<string | null>(null);
const avatarInput = ref<HTMLInputElement | null>(null);
const avatarState = ref<"idle" | "busy" | "success" | "error">("idle");
const avatarMessage = ref(false);

function pickAvatar() {
	avatarInput.value?.click();
}

function clearAvatarPreview() {
	if (!avatarPreview.value) return;
	if (typeof URL.revokeObjectURL === "function") {
		URL.revokeObjectURL(avatarPreview.value);
	}
	avatarPreview.value = null;
}

function previewAvatar(event: Event) {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0];
	if (!file) return;
	if (avatarState.value === "busy") {
		input.value = "";
		return;
	}
	// Client-side type hint (server enforces authoritatively).
	if (!file.type.startsWith("image/")) {
		avatarMessage.value = true;
		avatarState.value = "error";
		input.value = "";
		return;
	}
	avatarMessage.value = false;
	clearAvatarPreview();
	avatarPreview.value = URL.createObjectURL(file);
	void uploadAvatar(file);
}

async function uploadAvatar(file: File) {
	// Handler-level re-entry guard: buttons are disabled while busy, but a
	// rapid second action queued in the same tick beats Vue patching disabled.
	if (avatarState.value === "busy") return;
	avatarState.value = "busy";
	try {
		const updated = await uploadReaderAvatar(file);
		clearAvatarPreview();
		setProfile(updated);
		avatarState.value = "success";
		avatarMessage.value = true;
	} catch {
		// A rejected upload must not leave its blob masquerading as the saved
		// avatar (or showing a Remove control for a server row that never changed).
		clearAvatarPreview();
		avatarState.value = "error";
		avatarMessage.value = true;
	} finally {
		if (avatarInput.value) avatarInput.value.value = "";
	}
}

async function removeAvatar() {
	if (avatarState.value === "busy") return;
	if (!window.confirm(t("account.profile.avatarRemoveConfirm"))) return;
	avatarState.value = "busy";
	avatarMessage.value = false;
	try {
		const updated = await removeReaderAvatar();
		setProfile(updated);
		avatarState.value = "success";
	} catch {
		avatarState.value = "error";
		avatarMessage.value = true;
	} finally {
		clearAvatarPreview();
	}
}

onMounted(() => {
	// Keep the name/bio inputs in sync if the header "reader" profile loads
	// after us.
	displayName.value = reader.value?.display_name ?? displayName.value;
	bio.value = reader.value?.bio ?? bio.value;
});

onBeforeUnmount(() => {
	clearAvatarPreview();
});
</script>

<template>
	<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
		<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4">
			{{ t("account.profile.title") }}
		</h2>
		<!-- Profile picture: shown on their profile page and beside their
             comments. A hidden file input uploads straight to
             /api/reader/me/avatar; the preview shows the chosen file before the
             server re-encode round-trip. -->
		<div class="flex items-center gap-4">
			<img
				v-if="avatarPreview ?? reader?.avatar_url"
				:src="avatarPreview ?? reader?.avatar_url ?? ''"
				alt=""
				class="w-14 h-14 rounded-full object-cover border border-gray-200 dark:border-gray-700"
			/>
			<div
				v-else
				class="flex items-center justify-center w-14 h-14 rounded-full bg-gradient-to-br from-blue-500 to-indigo-600 text-white text-xl font-bold"
			>
				{{ (reader?.display_name || "R").charAt(0).toUpperCase() }}
			</div>
			<div class="flex flex-col gap-1.5">
				<div class="flex items-center gap-2">
					<button
						type="button"
						:disabled="avatarState === 'busy'"
						class="px-3 py-1.5 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors disabled:opacity-50"
						@click="pickAvatar"
					>
						{{ t("account.profile.avatarUpload") }}
					</button>
					<button
						v-if="reader?.avatar_url || avatarPreview"
						type="button"
						:disabled="avatarState === 'busy'"
						class="px-3 py-1.5 rounded-lg text-sm font-medium text-red-500 dark:text-red-400 border border-gray-200 dark:border-gray-700 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors disabled:opacity-50"
						@click="removeAvatar"
					>
						{{ t("account.profile.avatarRemove") }}
					</button>
					<span v-if="avatarState === 'busy'" class="text-sm text-gray-500" role="status">
						{{ t("account.profile.avatarUploading") }}
					</span>
				</div>
				<span
					v-if="avatarMessage && avatarState === 'success'"
					class="text-sm text-emerald-600 dark:text-emerald-400"
					role="status"
				>
					{{ t("account.profile.avatarSaved") }}
				</span>
				<span
					v-if="avatarState === 'error'"
					class="text-sm text-red-500 dark:text-red-400"
					role="alert"
				>
					{{ t("account.profile.avatarFailed") }}
				</span>
				<span class="text-xs text-gray-400">{{ t("account.profile.avatarHint") }}</span>
				<input
					ref="avatarInput"
					type="file"
					accept="image/jpeg,image/png,image/gif,image/webp"
					class="hidden"
					@change="previewAvatar"
				/>
			</div>
		</div>

		<!-- A real <form> so Enter in the display-name field saves. -->
		<form class="flex flex-col gap-4" @submit.prevent="saveProfileName">
			<label class="flex flex-col gap-1.5 text-sm">
				<span class="text-gray-600 dark:text-gray-400">{{
					t("account.profile.displayNameLabel")
				}}</span>
				<input
					v-model="displayName"
					type="text"
					maxlength="50"
					class="max-w-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
				/>
				<!-- Save stays enabled on an empty name, so submitting nothing must
                 be explained, not silently swallowed. -->
				<span v-if="nameError" role="alert" class="text-sm text-red-500 dark:text-red-400">
					{{ t("account.profile.nameRequired") }}
				</span>
			</label>
			<label class="flex flex-col gap-1.5 text-sm">
				<span class="text-gray-600 dark:text-gray-400">{{ t("account.profile.bioLabel") }}</span>
				<textarea
					v-model="bio"
					rows="3"
					maxlength="500"
					:placeholder="t('account.profile.bioPlaceholder')"
					class="max-w-md rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500 resize-none"
				/>
				<span class="text-xs text-gray-400">{{ t("account.profile.bioHint") }}</span>
			</label>
			<label class="flex items-start gap-3 text-sm cursor-pointer">
				<input v-model="publicLikes" type="checkbox" class="mt-0.5 w-4 h-4 accent-pink-600" />
				<span class="flex flex-col gap-1">
					<span class="text-gray-700 dark:text-gray-300 font-medium">
						{{ t("account.profile.publicLikesLabel") }}
					</span>
					<span class="text-xs text-gray-400">{{ t("account.profile.publicLikesHint") }}</span>
				</span>
			</label>
			<label class="flex items-start gap-3 text-sm cursor-pointer">
				<input
					v-model="publicBookmarks"
					type="checkbox"
					class="mt-0.5 w-4 h-4 accent-fuchsia-600"
				/>
				<span class="flex flex-col gap-1">
					<span class="text-gray-700 dark:text-gray-300 font-medium">
						{{ t("account.profile.publicBmarksLabel") }}
					</span>
					<span class="text-xs text-gray-400">{{ t("account.profile.publicBmarksHint") }}</span>
				</span>
			</label>
			<div
				v-if="reader?.public_bookmarks"
				data-testid="public-reading-list-link"
				class="flex flex-wrap items-center gap-2 text-xs"
			>
				<NuxtLink
					:to="`/readers/${reader.id}?view=saved`"
					class="inline-flex items-center gap-1 font-medium text-fuchsia-600 hover:underline dark:text-fuchsia-400"
				>
					<Icon icon="lucide:bookmark" class="w-3.5 h-3.5" />
					{{ t("account.profile.publicBmarksLink") }}
				</NuxtLink>
				<button
					type="button"
					class="inline-flex items-center gap-1 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
					@click="copyPublicReadingList"
				>
					<Icon icon="lucide:link" class="w-3.5 h-3.5" />
					{{
						copiedKey === "reading-list"
							? t("account.profile.publicListCopied")
							: t("account.profile.copyPublicList")
					}}
				</button>
			</div>
			<span class="text-xs text-gray-400"
				>{{ t("account.profile.emailNote") }} {{ reader?.email }} —
				{{ t("account.profile.emailChangeHint") }}</span
			>
			<div class="flex items-center gap-3">
				<button
					type="submit"
					:disabled="savingProfile"
					class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors disabled:opacity-50"
				>
					{{ t("account.profile.save") }}
				</button>
				<span v-if="profileSaved" class="text-sm text-emerald-600 dark:text-emerald-400">
					{{ t("account.profile.saved") }}
				</span>
				<span v-if="profileFailed" class="text-sm text-red-500 dark:text-red-400">
					{{ profileFailedMessage || t("account.profile.saveFailed") }}
				</span>
			</div>
		</form>
	</section>
</template>
