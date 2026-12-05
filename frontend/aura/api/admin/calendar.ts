import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command, withQuery } from "../transport";

/** One post on the editorial calendar, bucketed to a grid day by the backend. */
export type CalendarPost = Schema<"AdminCalendarItem">;

export type AdminCalendarResponse = Schema<"AdminCalendarResponse">;

/** Month-bucketed posts for the admin editorial calendar (auth required). */
export function getAdminCalendar(month: string): Promise<AdminCalendarResponse> {
	return command<AdminCalendarResponse>(withQuery("/api/admin/calendar", { month }), {
		headers: adminAuthHeaders(),
	});
}
