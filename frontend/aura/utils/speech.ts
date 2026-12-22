/** Turn article Markdown into speakable plain text and safe utterance chunks. */

import { marked, type Token, type Tokens } from "marked";

export const SPEECH_CHUNK_LIMIT = 180;

function clean(text: string): string {
	return text.replace(/\s+/g, " ").trim();
}

function inlineSpeech(tokens: Token[] | undefined, fallback: string): string {
	if (!tokens?.length) return clean(fallback);
	return clean(
		tokens
			.map((token) => {
				if (token.type === "image") return (token as Tokens.Image).text || "";
				if (token.type === "html") return "";
				if (token.type === "br") return " ";
				if ("tokens" in token && Array.isArray(token.tokens)) {
					const raw = "text" in token && typeof token.text === "string" ? token.text : "";
					return inlineSpeech(token.tokens as Token[], raw);
				}
				if ("text" in token && typeof token.text === "string") return token.text;
				return "";
			})
			.join(""),
	);
}

function collectBlocks(tokens: Token[] | undefined, blocks: string[]): void {
	for (const token of tokens ?? []) {
		switch (token.type) {
			case "paragraph":
			case "heading":
			case "text": {
				const text = inlineSpeech(
					"tokens" in token && Array.isArray(token.tokens) ? (token.tokens as Token[]) : undefined,
					"text" in token && typeof token.text === "string" ? token.text : "",
				);
				if (text) blocks.push(text);
				break;
			}
			case "blockquote":
				collectBlocks((token as Tokens.Blockquote).tokens, blocks);
				break;
			case "list": {
				for (const item of (token as Tokens.List).items) {
					collectBlocks(item.tokens, blocks);
				}
				break;
			}
			case "table": {
				const table = token as Tokens.Table;
				for (const row of [table.header, ...table.rows]) {
					const line = row
						.map((cell) => inlineSpeech(cell.tokens, cell.text))
						.filter(Boolean)
						.join(", ");
					if (line) blocks.push(line);
				}
				break;
			}
			case "code":
			case "space":
			case "hr":
			case "def":
				break;
			default:
				if ("tokens" in token && Array.isArray(token.tokens)) {
					collectBlocks(token.tokens as Token[], blocks);
				}
		}
	}
}

/** Convert Markdown body to plain speakable text, dropping code fences and HTML. */
export function markdownToSpeechText(markdown: string): string {
	if (!markdown.trim()) return "";
	let tokens: Token[];
	try {
		tokens = marked.lexer(markdown);
	} catch {
		return "";
	}
	const blocks: string[] = [];
	collectBlocks(tokens, blocks);
	return blocks.join("\n");
}

/**
 * Split text into speakable chunks under the platform utterance limit.
 * Splits at sentence punctuation first, then commas/spaces for long sentences.
 */
export function chunkSpeechText(text: string, maxLength = SPEECH_CHUNK_LIMIT): string[] {
	const normalized = clean(text);
	if (!normalized) return [];
	const max = Math.max(40, Math.floor(maxLength));
	const sentences = normalized.split(/(?<=[。！？.!?])\s*/).filter(Boolean);
	const pieces: string[] = [];
	for (const sentence of sentences) {
		if (sentence.length <= max) {
			pieces.push(sentence);
			continue;
		}
		for (const part of sentence.split(/(?<=[，,；;：:])\s*|\s+/).filter(Boolean)) {
			if (part.length <= max) {
				pieces.push(part);
				continue;
			}
			for (let start = 0; start < part.length; start += max) {
				pieces.push(part.slice(start, start + max));
			}
		}
	}
	const chunks: string[] = [];
	let current = "";
	for (const piece of pieces) {
		if (!current) {
			current = piece;
		} else if (current.length + 1 + piece.length <= max) {
			current = `${current} ${piece}`;
		} else {
			chunks.push(current);
			current = piece;
		}
	}
	if (current) chunks.push(current);
	return chunks;
}

/** Map short article language codes to BCP-47 speech tags. */
export function speechLanguageTag(language?: string): string {
	const normalized = (language ?? "").trim().toLowerCase();
	if (normalized.startsWith("zh")) return "zh-CN";
	if (normalized.startsWith("en")) return "en-US";
	if (normalized.startsWith("ja")) return "ja-JP";
	return normalized || "zh-CN";
}
