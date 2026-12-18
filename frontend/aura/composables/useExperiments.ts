import { computed } from "vue";
import { EXPERIMENT_FLAG_KEYS, experimentEnabled, type ExperimentName } from "~~/utils/experiments";

/** Read a runtime-config experiment flag (defaults off). */
export function useExperimentFlag(name: ExperimentName) {
	const config = useRuntimeConfig();
	return computed(() =>
		experimentEnabled((config.public as Record<string, unknown>)[EXPERIMENT_FLAG_KEYS[name]]),
	);
}
