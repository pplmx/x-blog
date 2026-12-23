import { beforeEach, describe, expect, it, vi } from "vite-plus/test";

import {
	REQUEST_ID_HEADER,
	isValidRequestId,
	redactProxyPath,
	resolveRequestId,
} from "~~/server/utils/requestId";

vi.stubGlobal("defineEventHandler", (fn: (event: any) => any) => fn);

let mockSetResponseHeader: ReturnType<typeof vi.fn>;
let mockGetRequestHeader: ReturnType<typeof vi.fn>;

beforeEach(() => {
	mockSetResponseHeader = vi.fn();
	mockGetRequestHeader = vi.fn();
	vi.stubGlobal("setResponseHeader", mockSetResponseHeader);
	vi.stubGlobal("getRequestHeader", mockGetRequestHeader);
});

describe("request ID utilities", () => {
	it("validates bounded log-safe correlation IDs", () => {
		expect(isValidRequestId("edge-req-12345")).toBe(true);
		expect(isValidRequestId("a".repeat(64))).toBe(true);
		for (const invalid of [undefined, null, "", "short", "bad id", "line\nbreak", "x".repeat(65)]) {
			expect(isValidRequestId(invalid)).toBe(false);
		}
	});

	it("reuses valid inbound IDs and mints fresh 8-character IDs otherwise", () => {
		expect(resolveRequestId("edge-req-12345")).toBe("edge-req-12345");
		expect(resolveRequestId(" edge-req-12345 ")).toBe("edge-req-12345");
		const generated = resolveRequestId("bad id!");
		expect(generated).toMatch(/^[A-Za-z0-9._-]{8}$/);
		expect(generated).not.toBe("bad id!");
	});

	it("redacts preview tokens in proxy log paths", () => {
		expect(redactProxyPath("preview/posts/secret-token")).toBe("preview/posts/<redacted>");
		expect(redactProxyPath("admin/preview/posts/secret-token/comments")).toBe(
			"admin/preview/posts/<redacted>/comments",
		);
		expect(redactProxyPath("preview/pages/secret-token")).toBe("preview/pages/<redacted>");
		expect(redactProxyPath("admin/preview/pages/secret-token")).toBe(
			"admin/preview/pages/<redacted>",
		);
		expect(redactProxyPath("preview/pages/token/extra")).toBe("preview/pages/<redacted>/extra");
		expect(redactProxyPath("admin/posts/1")).toBe("admin/posts/1");
	});
});

describe("request ID edge middleware", () => {
	it("stores a generated ID in the event context and response header", async () => {
		mockGetRequestHeader.mockReturnValue(undefined);
		const handler = (await import("~~/server/middleware/request-id.ts")).default;
		const event = { context: {} } as { context: { requestId?: string } };

		handler(event as never);

		expect(event.context.requestId).toMatch(/^[A-Za-z0-9._-]{8}$/);
		expect(mockSetResponseHeader).toHaveBeenCalledWith(
			event,
			REQUEST_ID_HEADER,
			event.context.requestId,
		);
	});

	it("reuses a valid inbound ID and rejects an invalid one", async () => {
		const handler = (await import("~~/server/middleware/request-id.ts")).default;
		mockGetRequestHeader.mockReturnValue("edge-req-12345");
		const validEvent = { context: {} } as { context: { requestId?: string } };
		handler(validEvent as never);
		expect(validEvent.context.requestId).toBe("edge-req-12345");

		mockGetRequestHeader.mockReturnValue("bad id!");
		const invalidEvent = { context: {} } as { context: { requestId?: string } };
		handler(invalidEvent as never);
		expect(invalidEvent.context.requestId).not.toBe("bad id!");
		expect(invalidEvent.context.requestId).toMatch(/^[A-Za-z0-9._-]{8}$/);
	});
});
