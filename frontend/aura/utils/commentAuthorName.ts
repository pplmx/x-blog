/** Public author name: display_name for verified readers (never email), caller label if absent, nickname for guests. */
export function commentAuthorName(
	comment: { reader?: { display_name?: string | null } | null; nickname: string },
	readerNoNameLabel: string,
): string {
	if (comment.reader?.display_name) return comment.reader.display_name;
	if (comment.reader) return readerNoNameLabel;
	return comment.nickname;
}
