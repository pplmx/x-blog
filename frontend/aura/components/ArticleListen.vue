<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { chunkSpeechText, markdownToSpeechText, speechLanguageTag } from "~~/utils/speech";

const props = defineProps<{
	markdown: string;
	language?: string;
}>();

const { t } = useLang();

const supported = ref(false);
const status = ref<"idle" | "playing" | "paused">("idle");
const error = ref<string | null>(null);
const chunks = computed(() => chunkSpeechText(markdownToSpeechText(props.markdown)));

let generation = 0;

function getSynth(): SpeechSynthesis | null {
	if (typeof window === "undefined") return null;
	return window.speechSynthesis ?? null;
}

function pickVoice(synth: SpeechSynthesis, lang: string): SpeechSynthesisVoice | undefined {
	try {
		const voices = typeof synth.getVoices === "function" ? synth.getVoices() : [];
		const normalized = lang.toLowerCase();
		return (
			voices.find((voice) => voice.lang?.toLowerCase() === normalized) ??
			voices.find((voice) => voice.lang?.toLowerCase().startsWith(normalized.slice(0, 2)))
		);
	} catch {
		return undefined;
	}
}

function cancelSpeech(): void {
	generation += 1;
	const synth = getSynth();
	if (synth) {
		try {
			synth.cancel();
		} catch {
			// Browser speech implementations can throw after teardown; nothing left to do.
		}
	}
	status.value = "idle";
}

function stop(): void {
	error.value = null;
	cancelSpeech();
}

function failSpeak(): void {
	error.value = t("post.listen.failed");
	cancelSpeech();
}

function speakChunk(index: number, token: number): void {
	if (token !== generation) return;
	if (index >= chunks.value.length) {
		status.value = "idle";
		return;
	}
	const synth = getSynth();
	if (!synth) {
		failSpeak();
		return;
	}
	const utterance = new SpeechSynthesisUtterance(chunks.value[index]);
	const lang = speechLanguageTag(props.language);
	utterance.lang = lang;
	const voice = pickVoice(synth, lang);
	if (voice) utterance.voice = voice;
	utterance.onend = () => {
		if (token !== generation) return;
		speakChunk(index + 1, token);
	};
	utterance.onerror = (event) => {
		if (token !== generation) return;
		if (event.error === "interrupted" || event.error === "canceled") return;
		failSpeak();
	};
	try {
		synth.speak(utterance);
	} catch {
		failSpeak();
	}
}

function start(): void {
	const synth = getSynth();
	if (!synth || !supported.value || !chunks.value.length) return;
	error.value = null;
	cancelSpeech();
	const token = generation;
	status.value = "playing";
	speakChunk(0, token);
}

function toggle(): void {
	if (status.value === "playing") {
		try {
			getSynth()?.pause();
		} catch {
			// ignore unsupported pause; the stop button remains available
		}
		status.value = "paused";
		return;
	}
	if (status.value === "paused") {
		try {
			getSynth()?.resume();
		} catch {
			// ignore unsupported resume; restart below if resume did not stick
		}
		status.value = "playing";
		return;
	}
	start();
}

onMounted(() => {
	supported.value =
		typeof window !== "undefined" &&
		typeof SpeechSynthesisUtterance !== "undefined" &&
		getSynth() !== null;
});

watch(
	() => [props.markdown, props.language] as const,
	() => {
		error.value = null;
		if (status.value !== "idle") stop();
	},
);

onBeforeUnmount(() => {
	generation += 1;
	const synth = getSynth();
	if (synth) {
		try {
			synth.cancel();
		} catch {
			// ignore teardown errors
		}
	}
});
</script>

<template>
	<div
		v-if="supported && chunks.length"
		data-testid="article-listen"
		class="inline-flex flex-col gap-1"
	>
		<div class="inline-flex items-center gap-1.5">
			<button
				type="button"
				data-testid="listen-toggle"
				:aria-label="
					status === 'playing'
						? t('post.listen.pause')
						: status === 'paused'
							? t('post.listen.resume')
							: t('post.listen.start')
				"
				:title="
					status === 'playing'
						? t('post.listen.pause')
						: status === 'paused'
							? t('post.listen.resume')
							: t('post.listen.start')
				"
				class="inline-flex items-center gap-1 text-xs text-gray-600 dark:text-gray-300 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
				@click="toggle"
			>
				<Icon
					:icon="status === 'playing' ? 'lucide:pause' : 'lucide:volume-2'"
					class="w-3.5 h-3.5"
				/>
				{{
					status === "playing"
						? t("post.listen.pause")
						: status === "paused"
							? t("post.listen.resume")
							: t("post.listen.start")
				}}
			</button>
			<button
				v-if="status !== 'idle'"
				type="button"
				data-testid="listen-stop"
				:aria-label="t('post.listen.stop')"
				:title="t('post.listen.stop')"
				class="inline-flex items-center text-gray-500 hover:text-red-600 dark:text-gray-400 dark:hover:text-red-400 transition-colors"
				@click="stop"
			>
				<Icon icon="lucide:square" class="w-3 h-3" />
			</button>
			<span class="sr-only" role="status" aria-live="polite">
				{{
					status === "playing"
						? t("post.listen.reading")
						: status === "paused"
							? t("post.listen.paused")
							: ""
				}}
			</span>
		</div>
		<p v-if="error" role="alert" class="text-xs text-red-600 dark:text-red-400">
			{{ error }}
		</p>
	</div>
</template>
