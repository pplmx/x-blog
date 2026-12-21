/**
 * parseApiDate tests.
 *
 * The backend stores/serializes naive-UTC timestamps without a zone marker;
 * a bare `new Date(str)` parses them as local wall-clock, shifting the
 * rendered instant by the viewer's UTC offset (and, near midnight, the
 * displayed date). parseApiDate appends "Z" when no zone marker is present so
 * the resulting Date is the true UTC instant — verify the ISO output is the
 * same regardless of the host process timezone, and that zone-marked values
 * pass through untouched.
 */
import { describe, expect, it } from "vite-plus/test";
import { formatDateTime, formatShortDate, parseApiDate, toIsoUtc } from "~~/composables/apiDate";

const NAIVE = "2026-08-31T13:52:19";

/** Round-trip a value through parseApiDate to its UTC ISO snapshot. */
function utcSnapshot(value: string | null | undefined): string | null {
	return parseApiDate(value)?.toISOString() ?? null;
}

describe("parseApiDate", () => {
	it("treats a zone-less value as UTC (naive-UTC contract)", () => {
		// Parsed as UTC: the ISO string shows the same wall-clock, in UTC.
		expect(utcSnapshot(NAIVE)).toBe("2026-08-31T13:52:19.000Z");
	});

	it("is timezone-independent: the absolute instant is stable", () => {
		// Round-tripping through UTC must be exact; a local parse would shift.
		const d = parseApiDate(NAIVE);
		expect(d?.getTime()).toBe(Date.parse(`${NAIVE}Z`));
	});

	it("passes zone-marked values through untouched", () => {
		expect(utcSnapshot("2026-08-31T13:52:19Z")).toBe("2026-08-31T13:52:19.000Z");
		expect(utcSnapshot("2026-08-31T21:52:19+08:00")).toBe("2026-08-31T13:52:19.000Z");
		expect(utcSnapshot("2026-08-31T21:52:19+0800")).toBe("2026-08-31T13:52:19.000Z");
	});

	it("returns null for empty, null or invalid input", () => {
		expect(utcSnapshot(null)).toBeNull();
		expect(utcSnapshot(undefined)).toBeNull();
		expect(utcSnapshot("")).toBeNull();
		expect(utcSnapshot("not-a-date")).toBeNull();
	});

	it("accepts an epoch-millisecond number and rejects an invalid one", () => {
		const epoch = Date.UTC(2026, 0, 15, 10, 30, 0);
		expect(parseApiDate(epoch)?.getTime()).toBe(epoch);
		// A numeric timestamp that cannot be a real Date → null.
		expect(parseApiDate(NaN)).toBeNull();
	});

	it("accepts Date values and rejects an invalid Date", () => {
		const d = new Date(2026, 0, 15, 10, 30, 0);
		expect(parseApiDate(d)).toBe(d);
		expect(parseApiDate(new Date("invalid"))).toBeNull();
	});
});

describe("formatShortDate", () => {
	it("formats locale-aware compact dates and honors the fallback", () => {
		expect(formatShortDate("2026-09-22T12:00:00Z", "en")).toBe("Sep 22, 2026");
		expect(formatShortDate("2026-09-22T12:00:00Z", "zh")).toBe("2026年9月22日");
		expect(formatShortDate(null, "en")).toBe("—");
		expect(formatShortDate("not-a-date", "zh", "")).toBe("");
	});
});

describe("formatDateTime", () => {
	it("formats Date values and honors fallback for invalid input", () => {
		const d = new Date(2026, 8, 22, 12, 30, 0);
		expect(formatDateTime(d, "en")).toContain("Sep 22, 2026");
		expect(formatDateTime("not-a-date", "en")).toBe("—");
		expect(formatDateTime("not-a-date", "en", { fallback: "raw" })).toBe("raw");
	});
});

describe("toIsoUtc", () => {
	it("appends Z to a zone-less naive-UTC value", () => {
		expect(toIsoUtc("2026-09-20T23:30:00")).toBe("2026-09-20T23:30:00Z");
	});

	it("passes an already-zone-marked value through untouched", () => {
		expect(toIsoUtc("2026-09-20T23:30:00Z")).toBe("2026-09-20T23:30:00Z");
		expect(toIsoUtc("2026-09-21T07:30:00+08:00")).toBe("2026-09-21T07:30:00+08:00");
		expect(toIsoUtc("2026-09-21T07:30:00+0800")).toBe("2026-09-21T07:30:00+0800");
	});

	it("returns undefined for empty input", () => {
		expect(toIsoUtc(undefined)).toBeUndefined();
		expect(toIsoUtc(null)).toBeUndefined();
		expect(toIsoUtc("")).toBeUndefined();
	});
});
