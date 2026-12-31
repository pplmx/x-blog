/**
 * CommentItem component tests.
 *
 * The single-comment bubble extracted from CommentList: list avatars share
 * ReaderAvatar (lazy + fallback), and edit actions emit to the owning list.
 */

import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vite-plus/test";

import CommentItem from "~~/components/CommentItem.vue";

const readerComment = {
	id: 2,
	post_id: 1,
	parent_id: 1,
	nickname: "Riki",
	content: "Reply body",
	is_approved: true,
	created_at: "2024-06-01T10:00:00Z",
	reader: { id: 9, display_name: "Riki", avatar_url: "/static/avatars/riki.png" },
};

function mountItem(overrides: Record<string, unknown> = {}) {
	return mount(CommentItem, {
		props: {
			comment: readerComment,
			postId: 1,
			variant: "reply",
			liked: false,
			flagged: false,
			own: false,
			busy: false,
			liking: false,
			flagging: false,
			replyOpen: false,
			editing: false,
			editContent: "",
			...overrides,
		},
		global: {
			stubs: {
				Icon: { template: '<svg class="icon-stub" />' },
				NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
				CommentForm: {
					props: ["replyingTo"],
					template: '<form class="comment-form-stub" :data-replying-to="replyingTo" />',
				},
			},
		},
	});
}

describe("CommentItem", () => {
	it("renders a reply avatar through the shared lazy ReaderAvatar", () => {
		const img = mountItem().find("img");
		expect(img.exists()).toBe(true);
		expect(img.attributes("src")).toBe("/static/avatars/riki.png");
		expect(img.attributes("loading")).toBe("lazy");
		expect(img.attributes("decoding")).toBe("async");
		expect(img.attributes("width")).toBe("20");
		expect(img.attributes("height")).toBe("20");
	});

	it("falls back to the initial letter when the avatar file is gone", async () => {
		const wrapper = mountItem({
			comment: { ...readerComment, reader: { ...readerComment.reader, avatar_url: null } },
		});
		expect(wrapper.find("img").exists()).toBe(false);
		expect(wrapper.text()).toContain("R");
	});

	it("uses the safe fallback author name when a no-name reader is the reply target", () => {
		const wrapper = mountItem({
			replyOpen: true,
			comment: {
				...readerComment,
				nickname: "reader@example.com",
				reader: { id: 9, display_name: null, avatar_url: null },
			},
		});
		const form = wrapper.find(".comment-form-stub");
		expect(form.attributes("data-replying-to")).toBe("读者");
		expect(form.attributes("data-replying-to")).not.toContain("reader@example.com");
	});

	it("emits edit draft updates and cancel requests from the inline editor", async () => {
		const wrapper = mountItem({ own: true, editing: true, editContent: "old body" });
		const textarea = wrapper.find("textarea");
		await textarea.setValue("new body");
		expect(wrapper.emitted("update:edit-content")?.at(-1)).toEqual(["new body"]);
		await textarea.trigger("keydown.esc");
		expect(wrapper.emitted("cancel-edit")).toHaveLength(1);
	});
});
