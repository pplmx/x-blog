import { afterEach, describe, expect, it } from "vite-plus/test";

import {
	getSafeStorage,
	readStoredValue,
	removeStoredValue,
	writeStoredValue,
} from "~~/utils/safeStorage";

const originalDescriptor = Object.getOwnPropertyDescriptor(globalThis, "localStorage");

afterEach(() => {
	if (originalDescriptor) {
		Object.defineProperty(globalThis, "localStorage", originalDescriptor);
	} else {
		Reflect.deleteProperty(globalThis, "localStorage");
	}
});

function stubLocalStorage(value: unknown): void {
	Object.defineProperty(globalThis, "localStorage", {
		value,
		configurable: true,
		writable: true,
	});
}

describe("safeStorage", () => {
	it("round-trips values through the browser storage", () => {
		stubLocalStorage({
			getItem: (key: string) => (key === "safe-key" ? "value" : null),
			setItem: () => {},
			removeItem: () => {},
		});

		expect(getSafeStorage()).not.toBeNull();
		expect(readStoredValue("safe-key")).toBe("value");
		expect(writeStoredValue("safe-key", "next")).toBe(true);
		expect(() => removeStoredValue("safe-key")).not.toThrow();
	});

	it("degrades to null/no-op when accessing localStorage throws", () => {
		Object.defineProperty(globalThis, "localStorage", {
			get() {
				throw new Error("storage blocked");
			},
			configurable: true,
		});

		expect(getSafeStorage()).toBeNull();
		expect(readStoredValue("key")).toBeNull();
		expect(writeStoredValue("key", "value")).toBe(false);
		expect(() => removeStoredValue("key")).not.toThrow();
	});

	it("reports failed operations when storage methods throw", () => {
		stubLocalStorage({
			getItem() {
				throw new Error("denied");
			},
			setItem() {
				throw new Error("quota");
			},
			removeItem() {
				throw new Error("denied");
			},
		});

		expect(readStoredValue("key")).toBeNull();
		expect(writeStoredValue("key", "value")).toBe(false);
		expect(() => removeStoredValue("key")).not.toThrow();
	});
});
