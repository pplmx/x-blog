import { type Ref, computed, unref } from "vue";
import type { Schema } from "../generated";
import { command, query, withQuery } from "../transport";
import type { ContentLanguage } from "./posts";

type Getter<T> = () => T;
type MaybeGetter<T> = T | Getter<T> | Ref<T>;

export type SeriesPublic = Schema<"SeriesPublic">;

export type SeriesDetail = Schema<"SeriesDetail">;

export function useSeries() {
	return query<SeriesPublic[]>("/api/series");
}

export function getSeries(): Promise<SeriesPublic[]> {
	return command<SeriesPublic[]>("/api/series");
}

export function useSeriesBySlug(
	slug: string | Getter<string | null | undefined>,
	language?: MaybeGetter<ContentLanguage | undefined>,
) {
	const read = () => (typeof slug === "function" ? slug() : unref(slug));
	const readLanguage = () => (typeof language === "function" ? language() : unref(language));
	// A blank slug (/series/%20) must not become `/api/series/`, which resolves
	// to the LIST endpoint and hands the page a series row where it expects a
	// detail. Skip the request so the page renders its not-found state.
	const hasSlug = computed(() => Boolean(read()?.trim()));
	const path = () => {
		const base = `/api/series/${encodeURIComponent(read() ?? "")}`;
		const selected = readLanguage();
		return selected ? withQuery(base, { language: selected }) : base;
	};
	return query<SeriesDetail>(path, { enabled: hasSlug });
}
