/** Format an audio duration in seconds as mm:ss or h:mm:ss. */
export function formatAudioDuration(seconds?: number | null): string {
	if (!seconds || !Number.isFinite(seconds) || seconds <= 0) return "";
	const total = Math.floor(seconds);
	const hours = Math.floor(total / 3600);
	const minutes = Math.floor((total % 3600) / 60);
	const secs = total % 60;
	return hours > 0
		? `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
		: `${minutes}:${String(secs).padStart(2, "0")}`;
}
