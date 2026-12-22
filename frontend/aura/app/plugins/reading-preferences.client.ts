/** Apply persisted reading preferences on every client boot (all pages). */
import { useReadingPreferences } from "~~/composables/useReadingPreferences";

export default defineNuxtPlugin(() => {
	useReadingPreferences();
});
