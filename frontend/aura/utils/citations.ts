/** Format article citations in APA, MLA, and BibTeX styles. */

import { parseApiDate } from "~~/composables/apiDate";

export type CitationStyle = "apa" | "mla" | "bibtex";

export const CITATION_STYLES: CitationStyle[] = ["apa", "mla", "bibtex"];

export interface CitationInput {
	title: string;
	url: string;
	author?: string | null;
	siteName?: string | null;
	publishedAt?: string | null;
	slug?: string | null;
}

const MONTHS = [
	"January",
	"February",
	"March",
	"April",
	"May",
	"June",
	"July",
	"August",
	"September",
	"October",
	"November",
	"December",
];

const MONTHS_SHORT = [
	"Jan.",
	"Feb.",
	"Mar.",
	"Apr.",
	"May",
	"Jun.",
	"Jul.",
	"Aug.",
	"Sep.",
	"Oct.",
	"Nov.",
	"Dec.",
];

function clean(value: string | null | undefined): string {
	return (value ?? "").replace(/\s+/g, " ").trim();
}

function authorOf(input: CitationInput): string {
	return clean(input.author) || clean(input.siteName) || "Anonymous";
}

function dateParts(input: CitationInput): {
	date: Date | null;
	year: string;
	apa: string;
	mla: string;
} {
	const date = parseApiDate(input.publishedAt);
	if (!date) return { date: null, year: "n.d.", apa: "n.d.", mla: "n.d." };
	const year = String(date.getUTCFullYear());
	const monthIndex = date.getUTCMonth();
	const day = date.getUTCDate();
	return {
		date,
		year,
		apa: `${year}, ${MONTHS[monthIndex]} ${day}`,
		mla: `${day} ${MONTHS_SHORT[monthIndex]} ${year}`,
	};
}

function bibKey(input: CitationInput): string {
	const raw = clean(input.slug) || input.url.split("/").filter(Boolean).pop() || "article";
	return (
		raw
			.toLowerCase()
			.replace(/[^a-z0-9_-]+/g, "-")
			.replace(/^-+|-+$/g, "") || "article"
	);
}

function bibText(value: string): string {
	return clean(value).replace(/[{}]/g, "");
}

export function formatCitation(input: CitationInput, style: CitationStyle): string {
	const title = clean(input.title);
	const url = clean(input.url);
	const author = authorOf(input);
	const site = clean(input.siteName);
	const parts = dateParts(input);

	if (style === "apa") {
		const sitePart = site && site.toLowerCase() !== author.toLowerCase() ? ` ${site}.` : "";
		return `${author}. (${parts.apa}). ${title}.${sitePart} ${url}`.trim();
	}

	if (style === "mla") {
		const sitePart = site ? `${site}, ` : "";
		return `${author}. "${title}." ${sitePart}${parts.mla}, ${url}.`;
	}

	const lines = [
		`@misc{${bibKey(input)},`,
		`  author = {${bibText(author)}},`,
		`  title = {${bibText(title)}},`,
	];
	if (parts.date) lines.push(`  year = {${parts.year}},`);
	if (site) lines.push(`  howpublished = {${bibText(site)}},`);
	lines.push(`  url = {${url}}`, "}");
	return lines.join("\n");
}

/** Format a short machine-friendly citation. */
export function formatCitationAll(input: CitationInput): Record<CitationStyle, string> {
	return {
		apa: formatCitation(input, "apa"),
		mla: formatCitation(input, "mla"),
		bibtex: formatCitation(input, "bibtex"),
	};
}
