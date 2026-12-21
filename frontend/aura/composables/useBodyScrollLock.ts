import { getCurrentScope, onScopeDispose } from "vue";

/**
 * Lock body scrolling while a modal/overlay is open, restoring the previous
 * inline overflow on unlock or component unmount (so navigation away with a
 * dialog open can never strand `overflow: hidden` on the next page).
 */
export function useBodyScrollLock() {
	let previousOverflow = "";
	let locked = false;

	function lock(): void {
		if (locked || typeof document === "undefined") return;
		previousOverflow = document.body.style.overflow;
		document.body.style.overflow = "hidden";
		locked = true;
	}

	function unlock(): void {
		if (!locked || typeof document === "undefined") return;
		document.body.style.overflow = previousOverflow;
		locked = false;
	}

	if (getCurrentScope()) {
		onScopeDispose(unlock);
	}

	return { lock, unlock };
}
