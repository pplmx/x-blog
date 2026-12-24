/**
 * Trust-aware client IP resolution for frontend rate limiters. Mirrors
 * backend `client_rate_key`: use the leftmost X-Forwarded-For entry only when
 * the peer is a trusted proxy and the value is a valid IP literal; otherwise
 * use the socket peer.
 */
import { BlockList, isIP } from "node:net";
import type { H3Event } from "h3";

/**
 * Canonicalize a well-formed IP literal to the stable, bounded form the
 * rate-limit bucket keys on (mirrors ``str(ipaddress.ip_address(...))``:
 * IPv4 leading zeros collapse to their decimal value; IPv6 is lowercased).
 * Non-IP input returns ``null`` so the caller can fall back to the peer.
 */
function canonicalIp(token: string): string | null {
	const kind = isIP(token);
	if (kind === 4) {
		return token
			.split(".")
			.map((octet) => String(Number(octet)))
			.join(".");
	}
	if (kind === 6) {
		return token.toLowerCase();
	}
	return null;
}

/**
 * The original client IP from an X-Forwarded-For entry, or `null`.
 *
 * Mirror of the backend's ``_xff_client`` (app/limiter.py): take the leftmost
 * (client-supplied) node, and only trust it when it is a genuinely well-formed
 * IP literal. RFC 7239 nodes may carry a port (``203.0.113.9:8080``,
 * ``[2001:db8::1]:443``) — nginx adds the client port when the client connected
 * over a distinct source port — so strip it before validation. A garbage
 * entry (non-IP, overlong, or a spoofed string) returns `null` and the caller
 * falls back to the peer instead of minting an attacker-chosen bucket.
 */
function xffClient(xff: string): string | null {
	// TS 6 noUncheckedIndexedAccess: split(",")[0] is possibly undefined; on a
	// non-empty header the first element is always present, but a guard keeps
	// the type honest and a blank first node falls back to the peer.
	const first = xff.split(",")[0];
	if (!first) return null;
	const token = first.trim();
	if (!token) return null;
	const candidates = [token];
	if (token.startsWith("[")) {
		// [IPv6] or [IPv6]:port — the bracketed form can hold the bare address.
		const end = token.indexOf("]");
		if (end === -1) return null;
		candidates.push(token.slice(1, end));
	} else {
		// A trailing :port (valid only for an unbraced v4; a bare IPv6 has
		// colons throughout and validates on the first candidate).
		const sep = token.lastIndexOf(":");
		if (sep !== -1) candidates.push(token.slice(0, sep));
	}
	for (const cand of candidates) {
		const ip = canonicalIp(cand);
		if (ip !== null) return ip;
	}
	return null;
}

/**
 * True when the peer is an exact IP or falls inside a configured CIDR.
 *
 * Node's BlockList handles both address families and subnet arithmetic; an
 * invalid entry is skipped (safe fallback to the peer) instead of making the
 * request fail.
 */
function isTrustedProxy(peer: string, trusted: string): boolean {
	if (trusted === "*") return true;
	const peerFamily = isIP(peer);
	if (peerFamily === 0) return false;
	const block = new BlockList();
	for (const raw of trusted.split(",")) {
		const entry = raw.trim();
		if (!entry) continue;
		const [address, prefixText, ...rest] = entry.split("/");
		if (!address || rest.length > 0) continue;
		const family = isIP(address);
		if (family === 0) continue;
		try {
			if (prefixText === undefined) {
				block.addAddress(address, family === 6 ? "ipv6" : "ipv4");
			} else {
				const prefix = Number(prefixText);
				if (!Number.isInteger(prefix) || prefix < 0 || prefix > (family === 6 ? 128 : 32)) {
					continue;
				}
				block.addSubnet(address, prefix, family === 6 ? "ipv6" : "ipv4");
			}
		} catch {
			// Malformed entry: keep the safe peer-only behavior.
		}
	}
	return block.check(peer, peerFamily === 6 ? "ipv6" : "ipv4");
}

/**
 * Pure resolver: given the socket peer IP, the X-Forwarded-For header value,
 * and the trusted-proxy list, return the real client IP.
 */
export function resolveClientIp(
	peer: string,
	xff: string | null | undefined,
	trusted: string | undefined,
): string {
	const header = (xff || "").trim();
	if (!header) return peer;
	const trustedValue = (trusted || "").trim();
	if (isTrustedProxy(peer, trustedValue)) {
		// TS 6 noUncheckedIndexedAccess: split's first element is possibly
		// undefined; split(",")[0] on the trimmed header is always present.
		const first = header.split(",")[0];
		return first?.trim() ? (xffClient(first.trim()) ?? peer) : peer;
	}
	return peer;
}

interface H3RequestLike {
	socket?: { remoteAddress?: string | null };
	headers?: Record<string, string | string[] | undefined>;
}

interface H3EventLike {
	context?: { clientAddress?: string };
	node?: { req?: H3RequestLike };
}

/** H3-event adapter: real client IP, honoring X-Forwarded-For only from trusted proxies. */
export function clientRateIp(event: H3Event): string {
	// H3's event.req is a deprecated getter for node.req; the platform/socket
	// peer lives on event.context / event.node.req.socket. Use those fields
	// directly (the same shape as getRequestIP(..., { xForwardedFor: false }))
	// and pass the raw header through our own trust-aware resolver.
	const shaped = event as unknown as H3EventLike;
	const peer =
		shaped.context?.clientAddress || shaped.node?.req?.socket?.remoteAddress || "unknown";
	const header = shaped.node?.req?.headers?.["x-forwarded-for"];
	const xff = Array.isArray(header) ? header.join(",") : (header ?? null);
	return resolveClientIp(peer, xff, process.env.FRONTEND_TRUSTED_PROXIES);
}
