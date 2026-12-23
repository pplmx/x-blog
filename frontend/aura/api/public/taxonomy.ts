import { unref, type Ref } from "vue";

import type { Category, ContentLanguage, Tag } from "../contracts/shared";
import { command, query, withQuery } from "../transport";

type LanguageInput =
	| ContentLanguage
	| Ref<ContentLanguage | undefined>
	| (() => ContentLanguage | undefined);

function languagePath(base: string, language?: LanguageInput): string | (() => string) {
	if (language === undefined) return base;
	return () => {
		const value = typeof language === "function" ? language() : unref(language);
		return withQuery(base, { language: value });
	};
}

export function useCategories(language?: LanguageInput) {
	return query<Category[]>(languagePath("/api/categories", language));
}

export function getCategories(): Promise<Category[]> {
	return command<Category[]>("/api/categories");
}

export function getTags(): Promise<Tag[]> {
	return command<Tag[]>("/api/tags");
}

export function useTags(language?: LanguageInput) {
	return query<Tag[]>(languagePath("/api/tags", language));
}
