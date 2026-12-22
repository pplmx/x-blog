/** Clipboard write with the hidden-textarea fallback for non-secure contexts. */

export function fallbackCopyText(text: string): boolean {
	if (typeof document === "undefined") return false;
	const textarea = document.createElement("textarea");
	try {
		if (typeof document.execCommand !== "function") return false;
		textarea.value = text;
		textarea.style.position = "fixed";
		textarea.style.opacity = "0";
		document.body.appendChild(textarea);
		textarea.focus();
		textarea.select();
		return document.execCommand("copy");
	} catch {
		return false;
	} finally {
		// Never leak the hidden (tabbable!) textarea into the DOM.
		if (textarea.parentNode === document.body) document.body.removeChild(textarea);
	}
}

export async function copyToClipboard(text: string): Promise<boolean> {
	if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
		try {
			await navigator.clipboard.writeText(text);
			return true;
		} catch {
			// Denied permission / insecure context: try the legacy fallback.
		}
	}
	return fallbackCopyText(text);
}
