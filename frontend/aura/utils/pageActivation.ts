/**
 * Run side effects only when a document is actually active.
 *
 * Speculation Rules prerendering can execute page JavaScript before the reader
 * navigates. The Chrome prerenderingchange event fires when a prerendered page
 * becomes the active document; if the reader never activates it, the callback
 * never runs (so view counters and reading history stay accurate).
 */
interface PrerenderingDocument extends Document {
	prerendering?: boolean;
}

export function isDocumentPrerendering(): boolean {
	if (typeof document === "undefined") return false;
	return (document as PrerenderingDocument).prerendering === true;
}

export function whenPageActive(callback: () => void): () => void {
	if (typeof document === "undefined") return () => {};
	const doc = document as PrerenderingDocument;
	if (doc.prerendering !== true) {
		callback();
		return () => {};
	}
	let cancelled = false;
	const onPrerenderingChange = () => {
		if (cancelled) return;
		if (doc.prerendering === true) return;
		cancelled = true;
		doc.removeEventListener("prerenderingchange", onPrerenderingChange);
		callback();
	};
	doc.addEventListener("prerenderingchange", onPrerenderingChange);
	return () => {
		cancelled = true;
		doc.removeEventListener("prerenderingchange", onPrerenderingChange);
	};
}
