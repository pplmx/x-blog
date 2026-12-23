/** Trigger a browser download for an in-memory Blob. */
export function downloadBlob(blob: Blob, filename: string): void {
	if (typeof document === "undefined") return;
	if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") return;
	const url = URL.createObjectURL(blob);
	const anchor = document.createElement("a");
	anchor.href = url;
	anchor.download = filename;
	anchor.style.display = "none";
	document.body.appendChild(anchor);
	try {
		anchor.click();
	} finally {
		anchor.remove();
		if (typeof URL.revokeObjectURL === "function") {
			URL.revokeObjectURL(url);
		}
	}
}

/** Download text content with an explicit MIME type and filename. */
export function downloadText(content: string, filename: string, type: string): void {
	downloadBlob(new Blob([content], { type }), filename);
}
