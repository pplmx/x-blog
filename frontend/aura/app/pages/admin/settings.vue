<!--
  Admin Settings page.
  Lets the operator flip runtime site settings without a redeploy and manage
  the comment spam blocklist (normalized keyword/domain rules that hold public
  comments for moderation).
-->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
	createCommentBlockRule,
	deleteCommentBlockRule,
	listCommentBlockRules,
	type CommentBlockRule,
	type CommentBlockRuleKind,
} from "~~/api/admin/comment-block-rules";
import { getSiteSetting, updateSiteSetting } from "~~/api/admin/settings";
import { apiErrorMessage } from "~~/api/errors";
import { useAdminTitle } from "~~/composables/useSeo";

definePageMeta({ layout: "admin" });

const { t } = useLang();
useAdminTitle("admin.settings.title");

const SETTING_KEY = "auto_approve_reader_comments";

const enabled = ref(false);
const loading = ref(true);
const loadingFailed = ref(false);
const saving = ref(false);
const saved = ref(false);
const error = ref<string | null>(null);

const rules = ref<CommentBlockRule[]>([]);
const rulesLoading = ref(true);
const rulesLoadFailed = ref(false);
const rulesError = ref<string | null>(null);
const ruleActionError = ref<string | null>(null);
const ruleKind = ref<CommentBlockRuleKind>("keyword");
const ruleValue = ref("");
const addingRule = ref(false);
const deletingIds = ref<Set<number>>(new Set());

async function load() {
	loading.value = true;
	loadingFailed.value = false;
	error.value = null;
	try {
		// Imperative read: the admin shell mounts client-only, where
		// `await useFetch` resolves before the data ref arrives (a stale
		// unchecked toggle on reload). getSiteSetting awaits the real response.
		const setting = await getSiteSetting(SETTING_KEY);
		enabled.value = setting.value === "true";
	} catch {
		loadingFailed.value = true;
		error.value = t("admin.settings.loadFailed");
	} finally {
		loading.value = false;
	}
}

async function save() {
	if (saving.value) return;
	saving.value = true;
	saved.value = false;
	error.value = null;
	// The exact value this request persists. The "Saved" flash must describe
	// persisted state relative to the CURRENT control: if the toggle moved
	// while the request was in flight (persisted X, control now shows !X), the
	// last flip was never sent and showing "Saved" next to the opposite value
	// is a lie — the watch already cleared the banner, the completion must not
	// resurrect it.
	const persistedValue = enabled.value;
	try {
		await updateSiteSetting(SETTING_KEY, persistedValue ? "true" : "false");
		saved.value = enabled.value === persistedValue;
	} catch {
		error.value = t("admin.settings.saveFailed");
	} finally {
		saving.value = false;
	}
}

function sortRules(items: CommentBlockRule[]): CommentBlockRule[] {
	return [...items].sort((a, b) => a.kind.localeCompare(b.kind) || a.value.localeCompare(b.value));
}

function kindLabel(kind: CommentBlockRuleKind): string {
	return t(
		kind === "keyword"
			? "admin.settings.blocklist.kindKeyword"
			: "admin.settings.blocklist.kindDomain",
	);
}

async function loadRules() {
	rulesLoading.value = true;
	rulesLoadFailed.value = false;
	rulesError.value = null;
	try {
		const result = await listCommentBlockRules();
		rules.value = sortRules(result.items ?? []);
	} catch {
		rulesLoadFailed.value = true;
		rulesError.value = t("admin.settings.blocklist.loadFailed");
	} finally {
		rulesLoading.value = false;
	}
}

async function addRule() {
	if (addingRule.value) return;
	const value = ruleValue.value.trim();
	ruleActionError.value = null;
	if (!value) {
		ruleActionError.value = t("admin.settings.blocklist.emptyError");
		return;
	}
	addingRule.value = true;
	try {
		const created = await createCommentBlockRule(ruleKind.value, value);
		rules.value = sortRules([...rules.value.filter((rule) => rule.id !== created.id), created]);
		ruleValue.value = "";
	} catch (e) {
		ruleActionError.value = apiErrorMessage(e, t("admin.settings.blocklist.addFailed"));
	} finally {
		addingRule.value = false;
	}
}

async function removeRule(rule: CommentBlockRule) {
	if (deletingIds.value.has(rule.id)) return;
	deletingIds.value.add(rule.id);
	ruleActionError.value = null;
	try {
		await deleteCommentBlockRule(rule.id);
		rules.value = rules.value.filter((item) => item.id !== rule.id);
	} catch (e) {
		ruleActionError.value = apiErrorMessage(e, t("admin.settings.blocklist.deleteFailed"));
	} finally {
		deletingIds.value.delete(rule.id);
	}
}

await Promise.all([load(), loadRules()]);

// The "Saved" confirmation describes persisted state — the instant the toggle
// moves away from what's saved, it's a lie. Clear it on any change so the UI
// never shows "Saved" while an uncommitted value is pending.
watch(enabled, () => {
	saved.value = false;
});
</script>

<template>
	<div>
		<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100 mb-6">
			{{ t("admin.settings.title") }}
		</h1>

		<div
			class="max-w-2xl rounded-lg border border-gray-200 dark:border-gray-700 p-5 bg-white dark:bg-gray-800"
		>
			<div v-if="loading" class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.settings.loading") }}
			</div>

			<!-- Load failed: never render the editable toggle against a value the
           operator never actually saw — show the error with a retry instead. -->
			<div v-else-if="loadingFailed" class="py-2">
				<p class="text-sm text-red-500">{{ error }}</p>
				<button
					type="button"
					class="mt-3 px-4 py-2 rounded text-sm border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
					@click="load"
				>
					{{ t("admin.settings.loadRetry") }}
				</button>
			</div>

			<template v-else>
				<div class="flex items-start justify-between gap-4">
					<div>
						<h2 class="font-medium text-gray-900 dark:text-gray-100">
							{{ t("admin.settings.autoApproveLabel") }}
						</h2>
						<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
							{{ t("admin.settings.autoApproveDescription") }}
						</p>
					</div>
					<label class="inline-flex items-center cursor-pointer">
						<input
							v-model="enabled"
							type="checkbox"
							class="accent-blue-600 w-5 h-5"
							:aria-label="t('admin.settings.autoApproveLabel')"
						/>
					</label>
				</div>

				<div class="mt-5">
					<button
						type="button"
						class="px-4 py-2 rounded text-sm bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-60 disabled:cursor-not-allowed"
						:disabled="saving"
						@click="save"
					>
						{{ saving ? t("admin.settings.saving") : t("admin.settings.save") }}
					</button>
					<span v-if="saved" class="ml-3 text-sm text-green-600 dark:text-green-400">
						{{ t("admin.settings.saved") }}
					</span>
					<p v-if="error" class="mt-2 text-sm text-red-500">{{ error }}</p>
				</div>
			</template>
		</div>

		<div
			class="mt-6 max-w-2xl rounded-lg border border-gray-200 dark:border-gray-700 p-5 bg-white dark:bg-gray-800"
		>
			<h2 class="font-medium text-gray-900 dark:text-gray-100">
				{{ t("admin.settings.blocklist.title") }}
			</h2>
			<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
				{{ t("admin.settings.blocklist.description") }}
			</p>

			<div v-if="rulesLoading" class="mt-4 text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.settings.blocklist.loading") }}
			</div>

			<div v-else-if="rulesLoadFailed" class="mt-4">
				<p class="text-sm text-red-500" role="alert">{{ rulesError }}</p>
				<button
					type="button"
					class="mt-3 px-4 py-2 rounded text-sm border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
					@click="loadRules"
				>
					{{ t("admin.settings.loadRetry") }}
				</button>
			</div>

			<template v-else>
				<form class="mt-4 flex flex-col sm:flex-row gap-2" @submit.prevent="addRule">
					<select
						v-model="ruleKind"
						:aria-label="t('admin.settings.blocklist.kindLabel')"
						class="px-3 py-2 text-sm rounded border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
					>
						<option value="keyword">
							{{ t("admin.settings.blocklist.kindKeyword") }}
						</option>
						<option value="domain">
							{{ t("admin.settings.blocklist.kindDomain") }}
						</option>
					</select>
					<input
						v-model="ruleValue"
						type="text"
						maxlength="300"
						:aria-label="t('admin.settings.blocklist.valueLabel')"
						:placeholder="t('admin.settings.blocklist.valuePlaceholder')"
						class="flex-1 min-w-0 px-3 py-2 text-sm rounded border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
					/>
					<button
						type="submit"
						:disabled="addingRule"
						class="px-4 py-2 rounded text-sm bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-60 disabled:cursor-not-allowed"
					>
						{{
							addingRule ? t("admin.settings.blocklist.adding") : t("admin.settings.blocklist.add")
						}}
					</button>
				</form>

				<p v-if="ruleActionError" role="alert" class="mt-2 text-sm text-red-500">
					{{ ruleActionError }}
				</p>

				<p v-if="rules.length === 0" class="mt-4 text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.settings.blocklist.empty") }}
				</p>
				<ul v-else class="mt-4 divide-y divide-gray-100 dark:divide-gray-700/60">
					<li
						v-for="rule in rules"
						:key="rule.id"
						class="flex items-center justify-between gap-3 py-2"
					>
						<div class="flex items-center gap-2 min-w-0">
							<span
								class="shrink-0 text-xs px-2 py-0.5 rounded-full bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200"
							>
								{{ kindLabel(rule.kind) }}
							</span>
							<span class="text-sm text-gray-900 dark:text-gray-100 break-all">
								{{ rule.value }}
							</span>
						</div>
						<button
							type="button"
							:disabled="deletingIds.has(rule.id)"
							:aria-label="
								t('admin.settings.blocklist.deleteAria', {
									kind: kindLabel(rule.kind),
									value: rule.value,
								})
							"
							class="shrink-0 text-xs px-3 py-1.5 rounded-lg bg-red-50 dark:bg-red-900/30 text-red-600 dark:text-red-400 hover:bg-red-100 dark:hover:bg-red-900/50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
							@click="removeRule(rule)"
						>
							{{
								deletingIds.has(rule.id)
									? t("admin.settings.blocklist.deleting")
									: t("admin.settings.blocklist.delete")
							}}
						</button>
					</li>
				</ul>
				<p v-if="rules.length > 0" class="mt-3 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.settings.blocklist.count", { count: rules.length }) }}
				</p>
			</template>
		</div>
	</div>
</template>
