/** Capture the browser's deferred install prompt during client boot. */
import { initPwaInstall } from "~~/composables/usePwaInstall";

export default defineNuxtPlugin(() => {
	initPwaInstall();
});
