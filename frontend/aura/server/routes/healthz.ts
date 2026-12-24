/** Lightweight liveness probe for the Nitro container (no backend/DB calls). */
export default defineEventHandler((event) => {
	setResponseHeader(event, "Cache-Control", "no-store");
	return "ok";
});
