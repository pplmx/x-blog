/** Extract the backend `{error.message}` envelope, then a client-side Error message, then the localized fallback. */
export function apiErrorMessage(error: unknown, fallback: string): string {
	const envelope = (error as { data?: { error?: { message?: string } } } | undefined)?.data?.error
		?.message;
	if (typeof envelope === "string" && envelope.length > 0) return envelope;
	const message = (error as { message?: unknown } | undefined)?.message;
	const isHttpError =
		typeof (error as { status?: unknown } | undefined)?.status === "number" ||
		typeof (error as { statusCode?: unknown } | undefined)?.statusCode === "number";
	if (!isHttpError && typeof message === "string" && message.length > 0) return message;
	return fallback;
}
