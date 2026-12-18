import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { isDocumentPrerendering, whenPageActive } from "~~/utils/pageActivation";

interface PrerenderingDocument extends Document {
	prerendering?: boolean;
}

function setPrerendering(value: boolean | undefined) {
	const doc = document as PrerenderingDocument;
	if (value === undefined) {
		Reflect.deleteProperty(doc, "prerendering");
		return;
	}
	Object.defineProperty(doc, "prerendering", { value, configurable: true, writable: true });
}

afterEach(() => {
	setPrerendering(undefined);
});

describe("page activation guard", () => {
	it("runs the callback immediately for an active document", () => {
		const callback = vi.fn();
		whenPageActive(callback);
		expect(callback).toHaveBeenCalledTimes(1);
		expect(isDocumentPrerendering()).toBe(false);
	});

	it("defers side effects until a prerendered document activates", () => {
		setPrerendering(true);
		const callback = vi.fn();
		const cancel = whenPageActive(callback);
		expect(isDocumentPrerendering()).toBe(true);
		expect(callback).not.toHaveBeenCalled();

		// A stray event while still prerendering does nothing.
		document.dispatchEvent(new Event("prerenderingchange"));
		expect(callback).not.toHaveBeenCalled();

		setPrerendering(false);
		document.dispatchEvent(new Event("prerenderingchange"));
		expect(callback).toHaveBeenCalledTimes(1);

		// Later events must not run the callback again.
		document.dispatchEvent(new Event("prerenderingchange"));
		expect(callback).toHaveBeenCalledTimes(1);
		cancel();
	});

	it("cancels a pending prerender callback", () => {
		setPrerendering(true);
		const callback = vi.fn();
		const cancel = whenPageActive(callback);
		cancel();
		setPrerendering(false);
		document.dispatchEvent(new Event("prerenderingchange"));
		expect(callback).not.toHaveBeenCalled();
	});
});
