/**
 * Read-only MCP proxy for local Nuxt dev (production Caddy routes /mcp
 * directly to the backend). Streams nothing: the backend answers stateless
 * JSON-RPC with application/json, so forwarding the raw body preserves it.
 */
import {
	assertBodyWithinLimit,
	backendTarget,
	responseHeaderValue,
} from "~~/server/utils/backendProxy";

const MAX_MCP_BODY = 1024 * 1024; // 1 MB is generous for read-only JSON-RPC tool calls.

export default defineEventHandler(async (event): Promise<unknown> => {
	if (getMethod(event) !== "POST") {
		setResponseHeader(event, "Allow", "POST");
		throw createError({ statusCode: 405, statusMessage: "Method Not Allowed" });
	}
	assertBodyWithinLimit(event, MAX_MCP_BODY);
	const apiUrl = backendTarget();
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
		const responseContentType = responseHeaderValue(response.headers, "content-type");
		if (responseContentType) setResponseHeader(event, "content-type", responseContentType);
		const negotiated = responseHeaderValue(response.headers, "mcp-protocol-version");
		if (negotiated) setResponseHeader(event, "mcp-protocol-version", negotiated);
		return response._data;
	} catch (error) {
		console.error("[mcp-proxy] backend unavailable:", error);
		throw createError({ statusCode: 502, statusMessage: "Backend unavailable" });
	}
});
