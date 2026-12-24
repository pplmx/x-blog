import { expect, it, vi } from "vite-plus/test";

vi.stubGlobal("defineEventHandler", (fn: (event: unknown) => unknown) => fn);

it("answers ok without caching and without calling the backend", async () => {
	const mockSetResponseHeader = vi.fn();
	vi.stubGlobal("setResponseHeader", mockSetResponseHeader);
	const fetchMock = vi.fn();
	vi.stubGlobal("fetch", fetchMock);

	// Dynamic import is required: the route calls Nuxt's auto-imported
	// defineEventHandler at module evaluation time, so the globals above must
	// be stubbed first.
	const { default: handler } = await import("~~/server/routes/healthz.ts");
	const event = {};
	expect(handler(event as never)).toBe("ok");
	expect(mockSetResponseHeader).toHaveBeenCalledWith(event, "Cache-Control", "no-store");
	expect(fetchMock).not.toHaveBeenCalled();
});
