import { command } from "../transport";
import type { Schema } from "../generated";

export type PublicReaderHighlight = Schema<"PublicReaderHighlight">;

/**
 * Anonymous read-only share payload for an explicitly public highlight.
 * Private/absent ids (and highlights on hidden posts) all return 404.
 */
export function getPublicHighlight(highlightId: number): Promise<PublicReaderHighlight> {
	return command<PublicReaderHighlight>(`/api/highlights/${highlightId}`);
}
