import { type MaybeRefOrGetter, toValue } from "vue";
import type { Schema } from "../generated";
import { query } from "../transport";

export type PodcastEpisode = Schema<"PodcastEpisode">;
export type PodcastListResponse = Schema<"PodcastListResponse">;

/** Paginated public podcast episodes (GET /api/podcast). */
export function usePodcastEpisodes(page: MaybeRefOrGetter<number> = 1, limit = 12) {
	return query<PodcastListResponse>(() => `/api/podcast?page=${toValue(page)}&limit=${limit}`);
}
