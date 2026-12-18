/**
 * Experiment flag convention.
 *
 * Flags default off and are read from runtime config so an experiment can be
 * toggled per deployment without rebuilding and removed cleanly once decided.
 * Truthy env values are "1", "true", "on", "yes" (case-insensitive).
 */
export const EXPERIMENT_FLAG_KEYS = {
	navigation: "experimentsNavigation",
} as const;

export type ExperimentName = keyof typeof EXPERIMENT_FLAG_KEYS;

export function experimentEnabled(raw: unknown): boolean {
	if (typeof raw === "boolean") return raw;
	// Nitro's runtime-config env overlay coerces "1" to the number 1.
	if (typeof raw === "number") return raw === 1;
	if (typeof raw !== "string") return false;
	return ["1", "true", "on", "yes"].includes(raw.trim().toLowerCase());
}
