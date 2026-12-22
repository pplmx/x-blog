import { onUnmounted, ref } from "vue";

/** Copy text to the clipboard with transient keyed feedback for multi-row UIs. */
export function useClipboardCopy(resetMs = 2000) {
	const copiedKey = ref<string | null>(null);
	let timer: ReturnType<typeof setTimeout> | undefined;

	async function copy(key: string, text: string): Promise<boolean> {
		try {
			if (!navigator.clipboard) throw new Error("clipboard unavailable");
			await navigator.clipboard.writeText(text);
		} catch {
			copiedKey.value = null;
			return false;
		}
		copiedKey.value = key;
		clearTimeout(timer);
		timer = setTimeout(() => {
			copiedKey.value = null;
		}, resetMs);
		return true;
	}

	onUnmounted(() => {
		clearTimeout(timer);
	});

	return { copiedKey, copy };
}
