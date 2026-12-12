/**
 * Drop Nuxt's deferred `<template data-nuxt-prefetch>` hint block.
 *
 * Without this the client moves ~40 route-chunk prefetches into the head after
 * hydration, competing with the first screen on slow links. Navigation still
 * fetches its route chunk on click; we deliberately trade warm navigation for
 * a quiet initial network.
 */
import { useServerHooks } from "nuxt/server";

export default defineNitroPlugin(() => {
	useServerHooks().hook("render:html", (html) => {
		html.head = html.head.filter((chunk) => !String(chunk).includes("data-nuxt-prefetch"));
	});
});
