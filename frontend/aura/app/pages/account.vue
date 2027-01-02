<script setup lang="ts">
import { apiErrorMessage } from "~~/api/errors";
import { formatShortDate } from "~~/composables/apiDate";

/**
 * Reader account settings: edit the display name, switch
 * the sign-in email (current password + new address; the emailed link swaps
 * it), rotate the password (verifying the current one; the
 * fresh token keeps this session alive while the version bump signs other
 * sessions out), and see/revoke the browser push devices bound to the account.
 */

import type { Category } from "~~/api/contracts/shared";
import { getCategories } from "~~/api/public/taxonomy";
import {
	changeReaderPassword,
	deleteReaderAccount,
	getReaderDataExport,
} from "~~/api/reader/account";
import { requestEmailChange } from "~~/api/reader/auth";
import { type BlockedReaderItem, getBlockedReaders, unblockReader } from "~~/api/reader/blocks";
import type {
	FollowedAuthorItem,
	FollowedCategoryItem,
	FollowedReaderItem,
	FollowedSeriesItem,
	FollowedTagItem,
} from "~~/api/reader/follows";
import {
	getReaderAuthorFollows,
	getReaderCategoryFollows,
	getReaderFollows,
	getReaderSeriesFollows,
	getReaderTagFollows,
	setAuthorFollowNotify,
	setCategoryFollowNotify,
	setSeriesFollowNotify,
	setTagFollowNotify,
	unfollowReader,
	unfollowReaderAuthor,
	unfollowReaderCategory,
	unfollowReaderSeries,
	unfollowReaderTag,
} from "~~/api/reader/follows";
import {
	getMyPushSubscriptions,
	type ReaderPushSubscription,
	revokeMyPushSubscription,
	updateMyPushSubscriptionPrefs,
} from "~~/api/reader/notifications";
import {
	getMyPostSubscriptions,
	type SubscribedThreadItem,
	unsubscribeFromPostThread,
} from "~~/api/reader/subscriptions";
import AccountFollowSection from "~~/components/AccountFollowSection.vue";
import AccountPasskeysPanel from "~~/components/AccountPasskeysPanel.vue";
import AccountProfileSection from "~~/components/AccountProfileSection.vue";
import AccountTwoFactorPanel from "~~/components/AccountTwoFactorPanel.vue";
import { useAccountFollowSection } from "~~/composables/useAccountFollowSection";
import { stepUpReaderPasskey } from "~~/composables/useReaderPasskeys";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useReaderStaleSession } from "~~/composables/useReaderStaleSession";
import { useSeo } from "~~/composables/useSeo";
import { useTagFollowStore } from "~~/composables/useTagFollowStore";
import { useHydrated } from "~~/composables/useHydrated";
import { downloadText } from "~~/utils/download";

const { t, locale } = useLang();
const { isAuthenticated, reader, updateToken, logout } = useReaderAuth();
const { handleStaleSession } = useReaderStaleSession();

// The reader token lives in localStorage (client-only): during SSR + the first
// client render auth is simply unknown, so without a hydration gate the
// server-rendered "sign in" prompt would flash at a signed-in reader. Render a
// neutral placeholder until mount, then decide guest vs. account (deep-dive;
// same pattern as CommentForm).
const hydrated = useHydrated();

// Getter form: an in-app language switch re-evaluates the title/og tags
// (static object froze them in the initial language — deep-dive).
useSeo(() => ({
	title: t("account.seoTitle"),
	description: t("account.seoDesc"),
	path: "/account",
	// Account settings are private — never index them.
	noindex: true,
}));

/* Password -------------------------------------------------------------- */
const pw = ref({ current: "", next: "", confirm: "", code: "" });
const passwordState = ref<
	"idle" | "busy" | "success" | "wrong" | "wrongCode" | "mismatch" | "short" | "failed"
>("idle");
// The backend's specific reason on the generic "failed" bucket.
const passwordFailedMessage = ref("");

async function submitPassword() {
	// Re-entry guard: `busy` only disables the button, but Enter in any of the
	// three password inputs fires the form submit regardless. Two rapid submits
	// both use the OLD token; #1 succeeds and bumps the version, #2 then 401s
	// with the auth-dependency detail and isStaleSession signs the reader out —
	// the user who just rotated their password is unexpectedly logged out
	// (deep-dive finding; login.vue guards the same scenario with isPending).
	if (passwordState.value === "busy") return;
	const next = pw.value.next;
	if (next.length < 8) {
		passwordState.value = "short";
		return;
	}
	if (next !== pw.value.confirm) {
		passwordState.value = "mismatch";
		return;
	}
	passwordState.value = "busy";
	try {
		const code = reader.value?.two_factor_enabled ? pw.value.code.trim() : "";
		const body = {
			current_password: pw.value.current,
			new_password: next,
			...(code ? { code } : {}),
		};
		const request = (stepUpToken?: string) =>
			changeReaderPassword(stepUpToken ? { ...body, step_up_token: stepUpToken } : body);
		let session: Awaited<ReturnType<typeof changeReaderPassword>>;
		try {
			session = await request();
		} catch (err) {
			if (
				statusOf(err) === 401 &&
				errorMessageText(err).includes("passkey verification required")
			) {
				const stepUpToken = await stepUpReaderPasskey();
				session = await request(stepUpToken);
			} else {
				throw err;
			}
		}
		// The version bump invalidates the stored token — persist the fresh one
		// so this session stays signed in while other devices are signed out.
		updateToken(session);
		pw.value = { current: "", next: "", confirm: "", code: "" };
		passwordState.value = "success";
	} catch (err) {
		// /me/password 401s twice: an expired/revoked token (auth dependency —
		// a dead session must send the reader back to sign-in, NOT claim their
		// current password was wrong) and an incorrect current password (a
		// form-level error). isStaleSession distinguishes them by detail.
		if (handleStaleSession(err)) return;
		const text = errorMessageText(err);
		passwordState.value =
			statusOf(err) === 401
				? text.includes("authentication code")
					? "wrongCode"
					: "wrong"
				: "failed";
		// Surface the backend's reason (e.g. a rate-limit wait) on the generic
		// failed bucket instead of the fallback alone.
		passwordFailedMessage.value = apiErrorMessage(err, t("account.password.failed"));
	}
}

/* Email change -------------------------------------- */
const em = ref({ newEmail: "", current: "", code: "" });
const emailState = ref<
	"idle" | "busy" | "success" | "wrong" | "wrongCode" | "taken" | "same" | "failed" | "missing"
>("idle");

async function submitEmailChange() {
	// Re-entry guard, mirroring submitPassword: `busy` disables the submit
	// button but Enter in either email-section input fires the form submit
	// regardless. A rapid second submit would repeat the request — harmless
	// (a repeat replaces the pending change) but it mails twice, so drop it.
	if (emailState.value === "busy") return;
	if (!em.value.newEmail.trim() || !em.value.current) {
		emailState.value = "missing";
		return;
	}
	emailState.value = "busy";
	try {
		const code = reader.value?.two_factor_enabled ? em.value.code.trim() : "";
		const body = {
			new_email: em.value.newEmail.trim(),
			current_password: em.value.current,
			...(code ? { code } : {}),
		};
		const request = (stepUpToken?: string) =>
			requestEmailChange(stepUpToken ? { ...body, step_up_token: stepUpToken } : body);
		try {
			await request();
		} catch (err) {
			if (
				statusOf(err) === 401 &&
				errorMessageText(err).includes("passkey verification required")
			) {
				const stepUpToken = await stepUpReaderPasskey();
				await request(stepUpToken);
			} else {
				throw err;
			}
		}
		em.value = { newEmail: "", current: "", code: "" };
		emailState.value = "success";
	} catch (err) {
		// Same dual-401 as the password change: an expired/revoked token (auth
		// dependency — a dead session must send the reader back to sign-in, NOT
		// claim their current password was wrong) and an incorrect current
		// password (a form-level error). isStaleSession tells them apart.
		if (handleStaleSession(err)) return;
		const status = statusOf(err);
		const text = errorMessageText(err);
		if (status === 401) {
			emailState.value = text.includes("authentication code") ? "wrongCode" : "wrong";
		} else if (status === 409) emailState.value = "taken";
		else if (status === 400) emailState.value = "same";
		else emailState.value = "failed";
	}
}

// Clear a stale ERROR as soon as the reader edits either field, so a previous
// "wrong password / taken / same / failed" doesn't nag over a now-fixed input
// (mirrors the display-name section's nameError watch review). Only
// error states are cleared: a freshly-set success must not be wiped by the
// watcher firing on the field-clear that follows the success.
watch(
	() => [em.value.newEmail, em.value.current, em.value.code] as const,
	() => {
		if (
			emailState.value === "wrong" ||
			emailState.value === "wrongCode" ||
			emailState.value === "missing" ||
			emailState.value === "taken" ||
			emailState.value === "same" ||
			emailState.value === "failed"
		) {
			emailState.value = "idle";
		}
	},
);

/* Push devices ---------------------------------------------------------- */
const devices = ref<ReaderPushSubscription[]>([]);
const devicesLoaded = ref(false);
const devicesLoadFailed = ref(false);
// Per-row in-flight marker (deep-dive): a single `revokingId` slot
// let a second row's revoke-overlap clear the first row's marker when IT
// finished — re-enabling the first row's (destructive revoke) button mid-flight,
// the same race closed on bookmarks/comments/readers.
const revokingIds = ref(new Set<number>());
const deviceError = ref(false);

/** Shared catch for the account page's reader-scoped loads: an expired/revoked
 * reader JWT 401s every reader endpoint at once (they share the auth
 * dependency), so without this the whole page sits in per-section "Failed to
 * load" states whose Retry can never succeed while still looking signed-in.
 * Route to sign-in on a stale session (notifications.vue + the password/delete
 * flows already do this); any other failure just marks that section failed. */
function handleLoadFailure(err: unknown, markFailed: () => void): void {
	if (handleStaleSession(err)) return;
	markFailed();
}

async function loadDevices() {
	if (!isAuthenticated.value) return;
	devicesLoadFailed.value = false;
	try {
		const data = await getMyPushSubscriptions();
		devices.value = data.items;
	} catch (err) {
		devices.value = [];
		handleLoadFailure(err, () => {
			devicesLoadFailed.value = true;
		});
	}
	devicesLoaded.value = true;
}

async function revokeDevice(device: ReaderPushSubscription) {
	if (revokingIds.value.has(device.id)) return; // single-flight per row
	if (!confirm(t("account.devices.revokeConfirm"))) return;
	revokingIds.value.add(device.id);
	deviceError.value = false;
	try {
		await revokeMyPushSubscription(device.id);
		await loadDevices();
	} catch (err) {
		// A dead session must send the reader to sign-in, not just red-flag
		// the section (the same invariant as the mount loaders).
		handleLoadFailure(err, () => {
			deviceError.value = true;
		});
	} finally {
		revokingIds.value.delete(device.id);
	}
}

/* New-post notification prefs ------------------------- */
const categories = ref<Category[]>([]);
const savingPrefsId = ref<number | null>(null);
const prefsError = ref(false);

// The public /api/categories list drives the "followed category" options for
// every device. Loaded on mount via $fetch (not useFetch) so setup stays
// synchronous and tests can mock getCategories like any taxonomy helper.
// A failed load must not look like "there are no categories": the device
// follow-category select would silently shrink to just "All new posts" with
// no explanation (survey finding) — flag it and offer a retry.
const categoriesFailed = ref(false);
async function loadCategories() {
	categoriesFailed.value = false;
	try {
		categories.value = await getCategories();
	} catch {
		categories.value = [];
		categoriesFailed.value = true;
	}
}

/** Toggle the device's new-post opt-in (null scope = all new posts). */
async function setDeviceNewPosts(device: ReaderPushSubscription, want: boolean) {
	// The checkbox disables while `savingPrefsId !== null`, but a change already
	// queued in the same tick passes the disabled attribute — the handler guard
	// is what actually single-flights both prefs writes (deep-dive).
	if (savingPrefsId.value !== null) return;
	prefsError.value = false;
	savingPrefsId.value = device.id;
	// Optimistic mirror: the control is `:checked`-bound, so without
	// flipping the model before the round-trip the checkbox visually unsnaps to
	// its old state for the whole flight — a toggle on a slow connection read as
	// "my toggle was rejected" while the row's "…" spinner pulsed beside the old
	// value. Same pattern the /notifications prefs toggle uses; the single-flight
	// guard keeps the rollback race-free (only this write can move the value).
	const prevWant = device.want_new_posts;
	device.want_new_posts = want;
	try {
		await updateMyPushSubscriptionPrefs(device.id, {
			want_new_posts: want,
			new_post_category_id: want ? (device.new_post_category_id ?? null) : null,
		});
	} catch (err) {
		device.want_new_posts = prevWant;
		handleLoadFailure(err, () => {
			prefsError.value = true;
		});
	} finally {
		savingPrefsId.value = null;
	}
}

/** Pin a device's follow to one category (or null for all new posts). */
async function setDeviceFollowCategory(device: ReaderPushSubscription, categoryId: number | null) {
	if (savingPrefsId.value !== null) return; // single-flight, see setDeviceNewPosts
	prefsError.value = false;
	savingPrefsId.value = device.id;
	// Optimistic mirror: same rationale as setDeviceNewPosts — the
	// select is `:value`-bound, so the model must move before the round-trip to
	// keep the visibly-selected option and the follow-pin in sync while saving.
	const prevWant = device.want_new_posts;
	const prevCategory = device.new_post_category_id;
	device.want_new_posts = true;
	device.new_post_category_id = categoryId;
	try {
		await updateMyPushSubscriptionPrefs(device.id, {
			want_new_posts: true,
			new_post_category_id: categoryId,
		});
	} catch (err) {
		device.want_new_posts = prevWant;
		device.new_post_category_id = prevCategory;
		handleLoadFailure(err, () => {
			prefsError.value = true;
		});
	} finally {
		savingPrefsId.value = null;
	}
}

/** Template binding: checkbox change -> new-post opt-in toggle. */
function onDeviceNewPostsChange(device: ReaderPushSubscription, event: Event) {
	const want = (event.target as HTMLInputElement | null)?.checked ?? false;
	return setDeviceNewPosts(device, want);
}

/** Template binding: category select change -> pin/clear the follow scope. */
function onDeviceCategoryChange(device: ReaderPushSubscription, event: Event) {
	const value = (event.target as HTMLSelectElement | null)?.value ?? "";
	return setDeviceFollowCategory(device, value ? Number(value) : null);
}

/* Delete account ---------------------------------- */
// Data export: download the reader's portable JSON bundle.
const exportingData = ref(false);
const exportState = ref<"idle" | "done" | "failed">("idle");

async function downloadMyData() {
	if (exportingData.value) return;
	if (!confirm(t("account.export.confirm"))) return;
	exportingData.value = true;
	exportState.value = "idle";
	try {
		const data = await getReaderDataExport();
		if (!data) throw new Error("empty export");
		downloadText(JSON.stringify(data, null, 2), "xblog-my-data.json", "application/json");
		exportState.value = "done";
	} catch (err) {
		handleLoadFailure(err, () => {
			exportState.value = "failed";
		});
	} finally {
		exportingData.value = false;
	}
}

const deletePassword = ref("");
const deleteCode = ref("");
const deletingAccount = ref(false);
const deleteError = ref<{ code: "wrong" | "wrongCode" | "failed"; message?: string } | null>(null);
const deleteRequiresCode = computed(() => reader.value?.two_factor_enabled ?? false);

async function requestAccountDelete(stepUpToken?: string) {
	const code = deleteRequiresCode.value ? deleteCode.value.trim() : undefined;
	if (stepUpToken) return deleteReaderAccount(deletePassword.value, code, stepUpToken);
	if (code) return deleteReaderAccount(deletePassword.value, code);
	return deleteReaderAccount(deletePassword.value);
}

async function deleteAccount() {
	if (deletingAccount.value) return;
	if (!confirm(t("account.deleteAccount.confirm"))) return;
	if (!deletePassword.value || (deleteRequiresCode.value && !deleteCode.value.trim())) return;
	deletingAccount.value = true;
	deleteError.value = null;
	try {
		try {
			await requestAccountDelete();
		} catch (e) {
			if (statusOf(e) === 401 && errorMessageText(e).includes("passkey verification required")) {
				const stepUpToken = await stepUpReaderPasskey();
				await requestAccountDelete(stepUpToken);
			} else {
				throw e;
			}
		}
		logout();
		navigateTo("/");
	} catch (e) {
		// Same dual-401 as the password change: an expired/revoked token is a
		// dead session, not a wrong password.
		if (handleStaleSession(e)) return;
		const status = statusOf(e);
		const message = errorMessageText(e);
		const code =
			status === 401 ? (message.includes("authentication code") ? "wrongCode" : "wrong") : "failed";
		deleteError.value = {
			code,
			// Surface the backend's reason (rate-limit wait, etc.) over the
			// generic fallback.
			message: apiErrorMessage(e, t("account.deleteAccount.failed")),
		};
	} finally {
		deletingAccount.value = false;
	}
}

/**
 * Extract an HTTP status from a rejected API call whether the error carries
 * ofetch's `.status`/`.statusCode` or the plain response shape. Used to tell a
 * wrong-password 401 (form error) from other failures once isStaleSession has
 * ruled out a dead session.
 */
function statusOf(err: unknown): number | undefined {
	const e = err as { status?: number; statusCode?: number } | undefined;
	return e?.status ?? e?.statusCode;
}

function errorMessageText(err: unknown): string {
	const e = err as
		| {
				data?: { detail?: unknown; error?: { message?: unknown } };
				response?: { _data?: { detail?: unknown; error?: { message?: unknown } } };
		  }
		| undefined;
	return [
		apiErrorMessage(err, ""),
		e?.data?.error?.message,
		e?.data?.detail,
		e?.response?._data?.error?.message,
		e?.response?._data?.detail,
	]
		.filter((value): value is string => typeof value === "string")
		.join(" ")
		.toLowerCase();
}

type FollowSectionState<T extends object> = ReturnType<typeof useAccountFollowSection<T>>;

interface FollowRow {
	key: number;
	label: string;
	to: string | { path: string; query: Record<string, string> };
	kind: "plain" | "reader" | "block";
	avatarUrl?: string | null;
	avatarName?: string | null;
	notify?: boolean;
	notifyLabel?: string;
	notifyTitle?: string;
	notifyHover?: string;
	notifyDisabled?: boolean;
	toggleNotify?: () => void;
	removeLabel: string;
	removeIcon: string;
	removeHover: string;
	removeDisabled: boolean;
	remove: () => void;
}

/**
 * Build one account follow/block list section from its shared composable state
 * plus a row mapper. Sections render through one loop, so loading/error/empty
 * and per-row single-flight behavior stay uniform.
 */
function buildFollowSection<T extends object>(config: {
	id: string;
	wrapperId?: string;
	titleKey: string;
	noteKey: string;
	failedKey: string;
	emptyKey: string;
	state: FollowSectionState<T>;
	toRow: (item: T, state: FollowSectionState<T>) => FollowRow;
}) {
	const rows = computed(() =>
		config.state.items.value.map((item) => config.toRow(item, config.state)),
	);
	return reactive({
		id: config.id,
		wrapperId: config.wrapperId,
		titleKey: config.titleKey,
		noteKey: config.noteKey,
		failedKey: config.failedKey,
		emptyKey: config.emptyKey,
		loaded: config.state.loaded,
		loadFailed: config.state.loadFailed,
		error: config.state.actionError,
		empty: computed(() => rows.value.length === 0),
		rows,
		load: config.state.load,
	});
}

const followSections = [
	buildFollowSection({
		id: "threads",
		wrapperId: "followed-discussions",
		titleKey: "account.threads.title",
		noteKey: "account.threads.note",
		failedKey: "account.threads.failed",
		emptyKey: "account.threads.empty",
		state: useAccountFollowSection<SubscribedThreadItem>({
			isAuthenticated,
			load: getMyPostSubscriptions,
			itemKey: (item) => item.id,
			handleFailure: handleLoadFailure,
			remove: unsubscribeFromPostThread,
			confirmRemove: () => t("account.threads.unfollowConfirm"),
		}),
		toRow: (thread, state) => ({
			key: thread.id,
			label: thread.title,
			to: `/posts/${thread.slug}`,
			kind: "plain",
			removeLabel: t("account.threads.unfollow"),
			removeIcon: "lucide:bell-off",
			removeHover: "hover:text-red-500",
			removeDisabled: state.removeIds.value.has(thread.id),
			remove: () => void state.remove(thread),
		}),
	}),
	buildFollowSection({
		id: "series",
		titleKey: "account.series.title",
		noteKey: "account.series.note",
		failedKey: "account.series.failed",
		emptyKey: "account.series.empty",
		state: useAccountFollowSection<FollowedSeriesItem>({
			isAuthenticated,
			load: getReaderSeriesFollows,
			itemKey: (item) => item.id,
			handleFailure: handleLoadFailure,
			remove: unfollowReaderSeries,
			confirmRemove: () => t("account.series.unfollowConfirm"),
			setNotify: setSeriesFollowNotify,
		}),
		toRow: (sf, state) => {
			const notify = !!sf.notify;
			return {
				key: sf.id,
				label: sf.title,
				to: `/series/${sf.slug}`,
				kind: "plain",
				notify,
				notifyLabel: t(notify ? "account.series.notifyOn" : "account.series.notifyOff"),
				notifyTitle: t("account.series.notifyTitle"),
				notifyHover: "hover:text-indigo-600",
				notifyDisabled: state.notifyId.value !== null,
				toggleNotify: () => void state.toggleNotify(sf),
				removeLabel: t("account.series.unfollow"),
				removeIcon: "lucide:x",
				removeHover: "hover:text-red-500",
				removeDisabled: state.removeIds.value.has(sf.id),
				remove: () => void state.remove(sf),
			};
		},
	}),
	buildFollowSection({
		id: "categories",
		titleKey: "account.categories.title",
		noteKey: "account.categories.note",
		failedKey: "account.categories.failed",
		emptyKey: "account.categories.empty",
		state: useAccountFollowSection<FollowedCategoryItem>({
			isAuthenticated,
			load: getReaderCategoryFollows,
			itemKey: (item) => item.id,
			handleFailure: handleLoadFailure,
			remove: unfollowReaderCategory,
			confirmRemove: () => t("account.categories.unfollowConfirm"),
			setNotify: setCategoryFollowNotify,
		}),
		toRow: (cf, state) => {
			const notify = !!cf.notify;
			return {
				key: cf.id,
				label: cf.name,
				to: { path: "/", query: { category_id: String(cf.id) } },
				kind: "plain",
				notify,
				notifyLabel: t(notify ? "account.categories.notifyOn" : "account.categories.notifyOff"),
				notifyTitle: t("account.categories.notifyTitle"),
				notifyHover: "hover:text-emerald-600",
				notifyDisabled: state.notifyId.value !== null,
				toggleNotify: () => void state.toggleNotify(cf),
				removeLabel: t("account.categories.unfollow"),
				removeIcon: "lucide:x",
				removeHover: "hover:text-red-500",
				removeDisabled: state.removeIds.value.has(cf.id),
				remove: () => void state.remove(cf),
			};
		},
	}),
	buildFollowSection({
		id: "authors",
		titleKey: "account.authors.title",
		noteKey: "account.authors.note",
		failedKey: "account.authors.failed",
		emptyKey: "account.authors.empty",
		state: useAccountFollowSection<FollowedAuthorItem>({
			isAuthenticated,
			load: getReaderAuthorFollows,
			itemKey: (item) => item.author_id,
			handleFailure: handleLoadFailure,
			remove: unfollowReaderAuthor,
			confirmRemove: () => t("account.authors.unfollowConfirm"),
			setNotify: setAuthorFollowNotify,
		}),
		toRow: (af, state) => {
			const notify = !!af.notify;
			return {
				key: af.author_id,
				label: af.display_name,
				to: `/authors/${af.author_id}`,
				kind: "plain",
				notify,
				notifyLabel: t(notify ? "account.authors.notifyOn" : "account.authors.notifyOff"),
				notifyTitle: t("account.authors.notifyTitle"),
				notifyHover: "hover:text-emerald-600",
				notifyDisabled: state.notifyId.value !== null,
				toggleNotify: () => void state.toggleNotify(af),
				removeLabel: t("account.authors.unfollow"),
				removeIcon: "lucide:x",
				removeHover: "hover:text-red-500",
				removeDisabled: state.removeIds.value.has(af.author_id),
				remove: () => void state.remove(af),
			};
		},
	}),
	buildFollowSection({
		id: "readers",
		titleKey: "account.readers.title",
		noteKey: "account.readers.note",
		failedKey: "account.readers.failed",
		emptyKey: "account.readers.empty",
		state: useAccountFollowSection<FollowedReaderItem>({
			isAuthenticated,
			load: getReaderFollows,
			itemKey: (item) => item.reader_id,
			handleFailure: handleLoadFailure,
			remove: unfollowReader,
			confirmRemove: () => t("account.readers.unfollowConfirm"),
		}),
		toRow: (rf, state) => ({
			key: rf.reader_id,
			label: rf.display_name || t("readerProfile.anonymousName"),
			to: `/readers/${rf.reader_id}`,
			kind: "reader",
			avatarUrl: rf.avatar_url,
			avatarName: rf.display_name,
			removeLabel: t("account.readers.unfollow"),
			removeIcon: "lucide:x",
			removeHover: "hover:text-red-500",
			removeDisabled: state.removeIds.value.has(rf.reader_id),
			remove: () => void state.remove(rf),
		}),
	}),
	buildFollowSection({
		id: "blocks",
		titleKey: "account.blocks.title",
		noteKey: "account.blocks.note",
		failedKey: "account.blocks.failed",
		emptyKey: "account.blocks.empty",
		state: useAccountFollowSection<BlockedReaderItem>({
			isAuthenticated,
			load: getBlockedReaders,
			itemKey: (item) => item.reader_id,
			handleFailure: handleLoadFailure,
			remove: unblockReader,
		}),
		toRow: (rb, state) => ({
			key: rb.reader_id,
			label: rb.display_name || t("readerProfile.anonymousName"),
			to: `/readers/${rb.reader_id}`,
			kind: "block",
			avatarUrl: rb.avatar_url,
			avatarName: rb.display_name,
			removeLabel: t("account.blocks.unblock"),
			removeIcon: "lucide:user-check",
			removeHover: "hover:text-emerald-500",
			removeDisabled: state.removeIds.value.has(rb.reader_id),
			remove: () => void state.remove(rb),
		}),
	}),
	buildFollowSection({
		id: "tags",
		titleKey: "account.tags.title",
		noteKey: "account.tags.note",
		failedKey: "account.tags.failed",
		emptyKey: "account.tags.empty",
		state: useAccountFollowSection<FollowedTagItem>({
			isAuthenticated,
			load: getReaderTagFollows,
			itemKey: (item) => item.id,
			handleFailure: handleLoadFailure,
			remove: unfollowReaderTag,
			confirmRemove: () => t("account.tags.unfollowConfirm"),
			setNotify: setTagFollowNotify,
			// TagFollowButton chips cache follow state per reader session.
			onChanged: () => useTagFollowStore().invalidate(),
		}),
		toRow: (tf, state) => {
			const notify = !!tf.notify;
			return {
				key: tf.id,
				label: `#${tf.name}`,
				to: { path: "/tags", query: { tag_id: String(tf.id) } },
				kind: "plain",
				notify,
				notifyLabel: t(notify ? "account.tags.notifyOn" : "account.tags.notifyOff"),
				notifyTitle: t("account.tags.notifyTitle"),
				notifyHover: "hover:text-emerald-600",
				notifyDisabled: state.notifyId.value !== null,
				toggleNotify: () => void state.toggleNotify(tf),
				removeLabel: t("account.tags.unfollow"),
				removeIcon: "lucide:x",
				removeHover: "hover:text-red-500",
				removeDisabled: state.removeIds.value.has(tf.id),
				remove: () => void state.remove(tf),
			};
		},
	}),
];

onMounted(() => {
	loadDevices();
	loadCategories();
	for (const section of followSections) void section.load();
});

function shortEndpoint(endpoint: string): string {
	return endpoint.replace(/^https?:\/\//, "").replace(/\/wpush\/v2\/.*$/, "…");
}
</script>

<template>
	<div class="max-w-3xl mx-auto px-4 py-12">
		<h1
			class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent mb-8"
		>
			{{ t("account.title") }}
		</h1>

		<!-- Auth unknown (SSR + pre-hydration): a neutral placeholder so the "sign
         in" prompt never flashes at an already-authenticated reader. -->
		<div
			v-if="!hydrated"
			class="flex items-center justify-center py-12 text-gray-300 dark:text-gray-600"
			aria-hidden="true"
		>
			<Icon icon="lucide:user" class="w-8 h-8" />
		</div>

		<!-- Logged out: reader-scoped page, prompt to sign in -->
		<div
			v-else-if="!isAuthenticated"
			class="text-center py-12 text-gray-500 dark:text-gray-400 border border-dashed border-gray-200 dark:border-gray-700 rounded-xl"
		>
			<p class="mb-3">{{ t("account.signInPrompt") }}</p>
			<NuxtLink
				:to="{ path: '/login', query: { redirect: '/account' } }"
				class="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors"
			>
				<Icon icon="lucide:log-in" class="w-4 h-4" />
				{{ t("account.signInLink") }}
			</NuxtLink>
		</div>

		<div v-else class="space-y-6">
			<!-- Profile -->
			<AccountProfileSection />

			<!-- Sign-in email: changing it is proven by a link mailed to the NEW
           address, mirroring password reset — the old address keeps
           authenticating until the linked confirm page swaps it. -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.email.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.email.note") }}</p>
				<form class="flex flex-col gap-4 max-w-sm" @submit.prevent="submitEmailChange">
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.email.currentEmailLabel")
						}}</span>
						<input
							:value="reader?.email ?? ''"
							type="email"
							readonly
							autocomplete="off"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-900 px-3 py-2 text-gray-500 dark:text-gray-400 cursor-not-allowed"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.email.newEmailLabel")
						}}</span>
						<input
							v-model="em.newEmail"
							type="email"
							autocomplete="email"
							required
							:placeholder="t('account.email.newEmailPlaceholder')"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.email.currentPasswordLabel")
						}}</span>
						<input
							v-model="em.current"
							type="password"
							autocomplete="current-password"
							required
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label v-if="reader?.two_factor_enabled" class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{ t("account.email.codeLabel") }}</span>
						<input
							v-model="em.code"
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<div class="flex items-center gap-3">
						<button
							type="submit"
							:disabled="emailState === 'busy'"
							class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors disabled:opacity-50"
						>
							{{ t("account.email.request") }}
						</button>
						<span
							v-if="emailState === 'success'"
							class="text-sm text-emerald-600 dark:text-emerald-400"
							role="status"
						>
							{{ t("account.email.success") }}
						</span>
					</div>
					<p v-if="emailState === 'wrong'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.wrongPassword") }}
					</p>
					<p v-if="emailState === 'wrongCode'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.wrongCode") }}
					</p>
					<p v-if="emailState === 'taken'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.taken") }}
					</p>
					<p v-if="emailState === 'same'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.same") }}
					</p>
					<p v-if="emailState === 'missing'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.required") }}
					</p>
					<p v-if="emailState === 'failed'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.failed") }}
					</p>
				</form>
			</section>

			<!-- Password -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4">
					{{ t("account.password.title") }}
				</h2>
				<form class="flex flex-col gap-4 max-w-sm" @submit.prevent="submitPassword">
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.password.currentLabel")
						}}</span>
						<input
							v-model="pw.current"
							type="password"
							autocomplete="current-password"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.password.newLabel")
						}}</span>
						<input
							v-model="pw.next"
							type="password"
							autocomplete="new-password"
							maxlength="72"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.password.confirmLabel")
						}}</span>
						<input
							v-model="pw.confirm"
							type="password"
							autocomplete="new-password"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label v-if="reader?.two_factor_enabled" class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.password.codeLabel")
						}}</span>
						<input
							v-model="pw.code"
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<div class="flex items-center gap-3">
						<button
							type="submit"
							:disabled="passwordState === 'busy'"
							class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors disabled:opacity-50"
						>
							{{ t("account.password.change") }}
						</button>
						<span
							v-if="passwordState === 'success'"
							class="text-sm text-emerald-600 dark:text-emerald-400"
						>
							{{ t("account.password.success") }}
						</span>
					</div>
					<p v-if="passwordState === 'wrong'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.password.wrongCurrent") }}
					</p>
					<p v-if="passwordState === 'wrongCode'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.password.wrongCode") }}
					</p>
					<p v-if="passwordState === 'mismatch'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.password.mismatch") }}
					</p>
					<p v-if="passwordState === 'short'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.password.tooShort") }}
					</p>
					<p v-if="passwordState === 'failed'" class="text-sm text-red-500 dark:text-red-400">
						{{ passwordFailedMessage || t("account.password.failed") }}
					</p>
				</form>
			</section>

			<!-- Two-factor authentication -->
			<AccountTwoFactorPanel />

			<!-- Passkeys -->
			<AccountPasskeysPanel :require-code="reader?.two_factor_enabled ?? false" />

			<!-- Push devices -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.devices.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.devices.note") }}</p>

				<p
					v-if="categoriesFailed"
					role="alert"
					class="mb-4 flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400"
				>
					<Icon
						icon="lucide:triangle-alert"
						class="w-4 h-4 shrink-0"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.devices.categoriesLoadFailed") }}
					<button
						type="button"
						class="px-2 py-1 rounded-lg text-xs font-medium border border-amber-300 dark:border-amber-700 text-amber-700 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
						@click="loadCategories"
					>
						{{ t("common.action.retry") }}
					</button>
				</p>

				<p
					v-if="!devicesLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="devicesLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadDevices"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="devices.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.devices.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="device in devices"
						:key="device.id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<div class="min-w-0">
								<p class="truncate text-gray-900 dark:text-gray-100">
									{{ shortEndpoint(device.endpoint) }}
								</p>
								<p class="text-xs text-gray-500 dark:text-gray-400">
									{{ formatShortDate(device.created_at, locale) }}
								</p>
							</div>
							<button
								type="button"
								:disabled="revokingIds.has(device.id)"
								class="shrink-0 inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
								@click="revokeDevice(device)"
							>
								<Icon icon="lucide:trash-2" class="w-3.5 h-3.5" />
								{{ t("account.devices.revoke") }}
							</button>
						</div>

						<!-- New-post notification prefs -->
						<div class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
							<label class="inline-flex items-center gap-2 cursor-pointer">
								<input
									type="checkbox"
									class="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
									:checked="device.want_new_posts"
									:disabled="savingPrefsId !== null"
									@change="onDeviceNewPostsChange(device, $event)"
								/>
								<span class="text-gray-700 dark:text-gray-300">
									{{ t("account.devices.newPosts") }}
								</span>
							</label>
							<label v-if="device.want_new_posts" class="inline-flex items-center gap-2">
								<span class="text-xs text-gray-500 dark:text-gray-400">
									{{ t("account.devices.followCategory") }}
								</span>
								<select
									class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-xs text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
									:value="device.new_post_category_id ?? ''"
									:disabled="savingPrefsId !== null"
									@change="onDeviceCategoryChange(device, $event)"
								>
									<option value="">{{ t("account.devices.allNewPosts") }}</option>
									<option v-for="cat in categories" :key="cat.id" :value="String(cat.id)">
										{{ cat.name }}
									</option>
								</select>
							</label>
							<span
								v-if="savingPrefsId === device.id"
								class="text-xs text-gray-400 animate-pulse"
								aria-hidden="true"
								>…</span
							>
						</div>
					</li>
				</ul>
				<p
					v-if="deviceError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.devices.revokeFailed") }}
				</p>
				<p v-if="prefsError" aria-live="polite" class="mt-2 text-sm text-red-500 dark:text-red-400">
					{{ t("account.devices.prefsFailed") }}
				</p>
			</section>

			<!-- Followed discussions, series, categories, authors, readers,
			     blocked readers, and tags share one config-driven section loop. -->
			<AccountFollowSection
				v-for="section in followSections"
				:id="section.wrapperId"
				:key="section.id"
				:class="section.wrapperId ? 'scroll-mt-24' : undefined"
				:title="t(section.titleKey)"
				:note="t(section.noteKey)"
				:loaded="section.loaded"
				:load-failed="section.loadFailed"
				:error="section.error"
				:error-text="t(section.failedKey)"
				:empty="section.empty"
				:empty-text="t(section.emptyKey)"
				@retry="section.load"
			>
				<li
					v-for="row in section.rows"
					:key="row.key"
					class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
				>
					<div class="flex items-center justify-between gap-3 text-sm">
						<div :class="row.kind === 'plain' ? 'min-w-0' : 'flex min-w-0 items-center gap-3'">
							<ReaderAvatar
								v-if="row.kind !== 'plain'"
								:url="row.avatarUrl"
								:name="row.avatarName"
								size="w-8 h-8 border border-gray-100 dark:border-gray-800"
								glyph="text-sm"
								:width="32"
								:height="32"
							/>
							<NuxtLink
								:to="row.to"
								class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								{{ row.label }}
							</NuxtLink>
						</div>
						<div v-if="row.notifyLabel !== undefined" class="shrink-0 flex items-center gap-3">
							<button
								type="button"
								:disabled="row.notifyDisabled"
								:aria-pressed="row.notify ? 'true' : 'false'"
								:title="row.notifyTitle"
								class="inline-flex items-center gap-1 text-xs text-gray-400 transition-colors disabled:opacity-50"
								:class="row.notifyHover"
								@click="row.toggleNotify?.()"
							>
								<Icon :icon="row.notify ? 'lucide:bell' : 'lucide:bell-off'" class="w-3.5 h-3.5" />
								{{ row.notifyLabel }}
							</button>
							<button
								type="button"
								:disabled="row.removeDisabled"
								class="inline-flex items-center gap-1 text-xs text-gray-400 transition-colors disabled:opacity-50"
								:class="row.removeHover"
								@click="row.remove"
							>
								<Icon :icon="row.removeIcon" class="w-3.5 h-3.5" />
								{{ row.removeLabel }}
							</button>
						</div>
						<button
							v-else
							type="button"
							:disabled="row.removeDisabled"
							class="shrink-0 inline-flex items-center gap-1 text-xs text-gray-400 transition-colors disabled:opacity-50"
							:class="row.removeHover"
							@click="row.remove"
						>
							<Icon :icon="row.removeIcon" class="w-3.5 h-3.5" />
							{{ row.removeLabel }}
						</button>
					</div>
				</li>
			</AccountFollowSection>

			<!-- Data export: portable copy of the reader's data -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.export.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.export.description") }}</p>
				<button
					type="button"
					:disabled="exportingData"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium text-gray-700 dark:text-gray-200 border border-gray-200 dark:border-gray-700 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
					@click="downloadMyData"
				>
					<Icon
						:icon="exportingData ? 'lucide:loader-2' : 'lucide:download'"
						class="w-4 h-4"
						:class="{ 'animate-spin': exportingData }"
					/>
					{{ t("account.export.download") }}
				</button>
				<p
					v-if="exportState === 'done'"
					class="mt-2 text-sm text-emerald-600 dark:text-emerald-400"
				>
					{{ t("account.export.done") }}
				</p>
				<p v-else-if="exportState === 'failed'" class="mt-2 text-sm text-red-500 dark:text-red-400">
					{{ t("account.export.failed") }}
				</p>
			</section>

			<!-- Delete account: self-service account deletion -->
			<section class="border border-red-200 dark:border-red-900/50 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-red-600 dark:text-red-400 mb-1">
					{{ t("account.deleteAccount.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.deleteAccount.description") }}</p>

				<form class="flex flex-col sm:flex-row sm:items-end gap-3" @submit.prevent="deleteAccount">
					<label class="flex-1 min-w-0">
						<span class="text-sm text-gray-600 dark:text-gray-400">{{
							t("account.deleteAccount.passwordLabel")
						}}</span>
						<input
							v-model="deletePassword"
							type="password"
							autocomplete="current-password"
							class="mt-1 w-full rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-red-500"
						/>
					</label>
					<label v-if="deleteRequiresCode" class="flex-1 min-w-0">
						<span class="text-sm text-gray-600 dark:text-gray-400">
							{{ t("account.deleteAccount.codeLabel") }}
						</span>
						<input
							v-model="deleteCode"
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							class="mt-1 w-full rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-red-500"
						/>
					</label>
					<button
						type="submit"
						:disabled="
							deletingAccount || !deletePassword || (deleteRequiresCode && !deleteCode.trim())
						"
						class="shrink-0 px-4 py-2 rounded-lg text-sm font-medium text-white bg-red-600 hover:bg-red-700 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
					>
						{{ t("account.deleteAccount.delete") }}
					</button>
				</form>
				<p v-if="deleteError?.code === 'wrong'" class="mt-2 text-sm text-red-500 dark:text-red-400">
					{{ t("account.deleteAccount.wrongPassword") }}
				</p>
				<p
					v-else-if="deleteError?.code === 'wrongCode'"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.deleteAccount.wrongCode") }}
				</p>
				<p
					v-else-if="deleteError?.code === 'failed'"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ deleteError.message || t("account.deleteAccount.failed") }}
				</p>
			</section>
		</div>
	</div>
</template>
