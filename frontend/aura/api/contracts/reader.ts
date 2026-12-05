/**
 * Admin reader payloads, derived from the backend OpenAPI schema. The list
 * response model was added to the admin route so the generated contract
 * describes what the endpoint actually returns.
 */

import type { Schema } from "../generated";

export type AdminReader = Schema<"AdminReaderSummary">;

export type AdminReadersResponse = Schema<"AdminReaderListResponse">;

export type AdminReaderStatus = Schema<"AdminReaderStatusResponse">;
