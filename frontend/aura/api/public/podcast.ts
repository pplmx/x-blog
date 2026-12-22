import { type MaybeRefOrGetter, toValue } from "vue";
import type { ContentLanguage } from "../contracts/shared";
import type { Schema } from "../generated";
import { query } from "../transport";

export type PodcastEpisode = Schema<"PodcastEpisode">;
export type PodcastListResponse = Schema<"PodcastListResponse">;

/** Paginated public podcast episodes (GET /api/podcast). */
export function usePodcastEpisodes(
	page: MaybeRefOrGetter<number> = 1,
	limit = 12,
	language?: MaybeRefOrGetter<ContentLanguage | undefined>,
) {
	const path = () => {
		const params = new URLSearchParams({
			page: String(toValue(page)),
			limit: String(limit),
		});
		const lang = toValue(language);
		if (lang) params.set("language", lang);
		return `/api/podcast?${params.toString()}`;
	};
	return query<PodcastListResponse>(path);
}
