import type { H3Event } from "h3";
import { REQUEST_ID_HEADER, resolveRequestId } from "~~/server/utils/requestId";

interface RequestContextWithId {
	requestId?: string;
}

/**
 * Assign every edge request a bounded correlation ID, exposed in the response
 * header and reused by the API proxy/backend slow-request logs.
 */
export default defineEventHandler((event: H3Event) => {
	const incoming = getRequestHeader(event, "x-request-id");
	const requestId = resolveRequestId(typeof incoming === "string" ? incoming : undefined);
	(event.context as RequestContextWithId).requestId = requestId;
	setResponseHeader(event, REQUEST_ID_HEADER, requestId);
});
