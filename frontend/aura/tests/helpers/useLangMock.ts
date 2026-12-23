/** Shared key-echo useLang mock for tests that assert translation keys directly. */
import { ref } from "vue";

export function mockUseLang(locale: "zh" | "en" = "zh") {
	const localeRef = ref<"zh" | "en">(locale);
	return {
		locale: localeRef,
		setLocale(next: "zh" | "en") {
			localeRef.value = next;
		},
		t: (key: string) => key,
	};
}
