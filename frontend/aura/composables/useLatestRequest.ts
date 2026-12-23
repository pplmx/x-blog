/**
 * Latest-wins request sequencing for imperative async loaders.
 *
 * Pages that fetch through `$fetch`/API clients (rather than `useFetch`) need
 * a monotonic guard so a slow earlier response cannot overwrite a newer one.
 * `start()` returns a token and invalidates every older request; `isCurrent`
 * tells a resolver whether it may still commit; `invalidate()` drops in-flight
 * requests without starting a new one (e.g. a filter context reset).
 */
export function useLatestRequest() {
	let seq = 0;

	function start(): number {
		seq += 1;
		return seq;
	}

	function isCurrent(token: number): boolean {
		return token === seq;
	}

	function invalidate(): void {
		seq += 1;
	}

	return { start, isCurrent, invalidate };
}
