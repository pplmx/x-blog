/**
 * Read-only MCP proxy for local Nuxt dev (production Caddy routes /mcp
 * directly to the backend). Streams nothing: the backend answers stateless
 * JSON-RPC with application/json, so forwarding the raw body preserves it.
 */
const MAX_MCP_BODY = 1024 * 1024; // 1 MB is generous for read-only JSON-RPC tool calls.

export default defineEventHandler(async (event): Promise<unknown> => {
	if (getMethod(event) !== "POST") {
		setResponseHeader(event, "Allow", "POST");
		throw createError({ statusCode: 405, statusMessage: "Method Not Allowed" });
	}
	const contentLength = getRequestHeader(event, "content-length");
	if (contentLength && Number.parseInt(contentLength, 10) > MAX_MCP_BODY) {
		throw createError({ statusCode: 413, statusMessage: "Request body too large" });
	}
	if (getRequestHeader(event, "transfer-encoding")?.toLowerCase().includes("chunked")) {
		throw createError({ statusCode: 400, statusMessage: "Chunked request bodies not supported" });
	}
	const apiUrl =
		process.env.NUXT_PROXY_TARGET || process.env.NUXT_API_URL || "http://localhost:18888";
	const headers: Record<string, string> = { "content-type": "application/json" };
	const accept = getRequestHeader(event, "accept");
	if (accept) headers.accept = accept;
	const protocolVersion = getRequestHeader(event, "mcp-protocol-version");
	if (protocolVersion) headers["mcp-protocol-version"] = protocolVersion;
	const body = await readRawBody(event, false);
	try {
		const response = await $fetch.raw(`${apiUrl}/mcp`, {
			method: "POST",
			headers,
			body: body ?? "",
			responseType: "text",
			ignoreResponseError: true,
		});
		setResponseStatus(event, response.status);
		const responseContentType = response.headers.get("content-type");
		if (responseContentType) setResponseHeader(event, "content-type", responseContentType);
		const negotiated = response.headers.get("mcp-protocol-version");
		if (negotiated) setResponseHeader(event, "mcp-protocol-version", negotiated);
		return response._data;
	} catch (error) {
		console.error("[mcp-proxy] backend unavailable:", error);
		throw createError({ statusCode: 502, statusMessage: "Backend unavailable" });
	}
});
