/**
 * ReaderBlockButton component tests (reader-to-reader block).
 *
 * The profile-header block toggle seeds from the profile payload, confirms
 * blocks, unblocks immediately, and must ignore a response that resolves after
 * the reader navigated to another profile.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { mockUseLang } from "../helpers/useLangMock";

vi.mock("~~/composables/useLang", () => ({
	useLang: () => mockUseLang(),
}));

const { mockBlockReader, mockUnblockReader } = vi.hoisted(() => ({
	mockBlockReader: vi.fn(),
	mockUnblockReader: vi.fn(),
}));
vi.mock("~~/api/reader/blocks", () => ({
	blockReader: mockBlockReader,
	unblockReader: mockUnblockReader,
}));

import ReaderBlockButton from "~~/components/ReaderBlockButton.vue";

const iconStub = {
	name: "Icon",
	template: '<i data-testid="icon" :data-icon="icon"></i>',
	props: ["icon"],
};

const nuxtLinkStub = {
	name: "NuxtLink",
	template: '<a :href="to"><slot /></a>',
	props: ["to"],
};

let wrapper: ReturnType<typeof mount> | undefined;

async function mountButton({
	readerId = 5,
	initialBlocked = false,
}: {
	readerId?: number;
	initialBlocked?: boolean;
} = {}) {
	wrapper = mount(ReaderBlockButton, {
		props: { readerId, initialBlocked },
		global: { stubs: { Icon: iconStub, NuxtLink: nuxtLinkStub } },
	});
	await flushPromises();
	return wrapper;
}

function signIn() {
	localStorage.setItem("reader_token", "reader-jwt");
}

function button(w: ReturnType<typeof mount>, key: string) {
	return w.findAll("button").find((b) => b.text() === key);
}

describe("ReaderBlockButton", () => {
	afterEach(() => {
		wrapper?.unmount();
		wrapper = undefined;
	});

	beforeEach(() => {
		vi.clearAllMocks();
		localStorage.clear();
		vi.unstubAllGlobals();
	});

	it("ignores a block response that resolves after navigating to another reader", async () => {
		signIn();
		vi.stubGlobal("confirm", vi.fn().mockReturnValue(true));
		const { promise: pendingBlock, resolve: resolveBlock } = Promise.withResolvers<unknown>();
		mockBlockReader.mockReturnValue(pendingBlock);
		const w = await mountButton({ readerId: 5, initialBlocked: false });

		await button(w, "readerProfile.blockAction")?.trigger("click");
		await flushPromises();
		expect(mockBlockReader).toHaveBeenCalledWith(5);

		await w.setProps({ readerId: 99, initialBlocked: false });
		await flushPromises();
		resolveBlock({
			reader_id: 5,
			display_name: "Old Profile",
			avatar_url: null,
			blocked_at: "x",
		});
		await flushPromises();

		expect(button(w, "readerProfile.blockAction")).toBeDefined();
		expect(button(w, "readerProfile.blocked")).toBeUndefined();
	});
});
