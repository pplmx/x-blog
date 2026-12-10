/**
 * Lazily loaded highlight.js core and the language grammars this blog uses.
 *
 * Kept separate from useCodeHighlight.ts so Vite puts the grammars in a lazy
 * chunk: the static import graph of a post page must not pull highlight.js in
 * before a code block approaches the viewport.
 */

import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import css from "highlight.js/lib/languages/css";
import dockerfile from "highlight.js/lib/languages/dockerfile";
import graphql from "highlight.js/lib/languages/graphql";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import lua from "highlight.js/lib/languages/lua";
import markdown from "highlight.js/lib/languages/markdown";
import nginx from "highlight.js/lib/languages/nginx";
import python from "highlight.js/lib/languages/python";
import rust from "highlight.js/lib/languages/rust";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";

const LANGUAGES = {
	bash,
	css,
	dockerfile,
	graphql,
	javascript,
	json,
	lua,
	markdown,
	nginx,
	python,
	rust,
	sql,
	typescript,
	xml,
	yaml,
};
for (const [name, grammar] of Object.entries(LANGUAGES)) {
	hljs.registerLanguage(name, grammar);
}

export default hljs;
