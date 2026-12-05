import type { components } from "./schema";

export type { components, operations, paths } from "./schema";

/** A named schema from the backend's generated OpenAPI components. */
export type Schema<T extends keyof components["schemas"]> = components["schemas"][T];
