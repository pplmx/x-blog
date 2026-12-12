/**
 * Measure the JS the browser must fetch for the home first screen: every
 * modulepreload link plus the entry script in the rendered HTML.
 *
 * Usage: pnpm build && pnpm measure:first-screen
 * Prints raw/gzip byte totals for the current build (no network/CDN).
 */
import { spawn } from "node:child_process";
import { gzipSync } from "node:zlib";
import { readFile, stat } from "node:fs/promises";
import { join } from "node:path";

const server = ".output/server/index.mjs";
try {
	await stat(server);
} catch {
	console.error("Build first: pnpm build");
	process.exit(1);
}

const port = 3900 + Math.floor(Math.random() * 90);
const child = spawn(process.execPath, [server], {
	env: { ...process.env, PORT: String(port), HOST: "127.0.0.1" },
	stdio: ["ignore", "pipe", "pipe"],
});

async function waitForHome() {
	for (let attempt = 0; attempt < 50; attempt += 1) {
		try {
			const response = await fetch(`http://127.0.0.1:${port}/`);
			if (response.ok) return await response.text();
		} catch {
			// server still starting
		}
		await new Promise((resolve) => setTimeout(resolve, 100));
	}
	throw new Error("Nuxt server did not answer within 5 s");
}

try {
	const html = await waitForHome();
	const files = new Set();
	for (const tag of html.match(/<link\b[^>]*>/g) ?? []) {
		if (!/\brel="modulepreload"/.test(tag)) continue;
		const href = tag.match(/\bhref="([^"]+)"/)?.[1];
		if (href?.includes("/_nuxt/")) files.add(href.split("/_nuxt/").at(-1));
	}
	for (const tag of html.match(/<script\b[^>]*>/g) ?? []) {
		const src = tag.match(/\bsrc="([^"]+)"/)?.[1];
		if (src?.includes("/_nuxt/")) files.add(src.split("/_nuxt/").at(-1));
	}
	let raw = 0;
	let gzip = 0;
	for (const file of files) {
		const body = await readFile(join(".output/public/_nuxt", file));
		raw += body.byteLength;
		gzip += gzipSync(body).byteLength;
	}
	console.log(JSON.stringify({ files: files.size, rawBytes: raw, gzipBytes: gzip }));
} finally {
	child.kill();
}
