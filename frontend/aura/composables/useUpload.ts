import { computed, ref } from "vue";
import { readStoredValue } from "~~/utils/safeStorage";

export interface UploadedAudio {
	url: string;
	mime_type?: string;
	size_bytes?: number;
}

export function useUpload() {
	// In-flight counter (not a boolean): two overlapping uploads (e.g. pasting
	// a fresh image while a drop upload is still running) share these refs, so
	// whichever call finishes FIRST must not clear the busy flag while the other
	// is still uploading — a shared boolean made the overlay/spinner vanish early
	// .
	const inFlight = ref(0);
	const error = ref<string | null>(null);
	const isUploading = computed(() => inFlight.value > 0);

	async function postUpload(endpoint: string, file: File): Promise<Record<string, unknown> | null> {
		try {
			// The increment is inside the try so the finally can never run without
			// its matching increment — a synchronous throw while preparing the
			// request (e.g. a bad runtime config resolving) would otherwise leave
			// inFlight forever ≥1 and isUploading true.
			inFlight.value += 1;
			error.value = null;

			const config = useRuntimeConfig();
			const apiUrl = config.public.apiUrl;
			const token = readStoredValue("admin_token");

			const formData = new FormData();
			formData.append("file", file);

			const res = await fetch(`${apiUrl}${endpoint}`, {
				method: "POST",
				headers: token ? { Authorization: `Bearer ${token}` } : {},
				body: formData,
			});

			if (!res.ok) {
				// Session-expired/revoked admin token: every other admin command
				// route 401 → /admin/login?next= through transport.ts's
				// flagAdminUnauthorized. A RAW fetch here skipped that, stranding
				// the operator on the editor with a generic "Upload failed (401)"
				// and no path back to re-auth (deep-dive finding).
				if (res.status === 401) {
					useAdminAuth().handleAdminUnauthorized(window.location.pathname);
				}
				const detail = await res.json().catch(() => ({}));
				throw new Error(detail?.detail || `Upload failed (${res.status})`);
			}

			const data = await res.json();
			return data && typeof data === "object" ? (data as Record<string, unknown>) : {};
		} catch (err) {
			error.value = err instanceof Error ? err.message : "Upload failed";
			return null;
		} finally {
			inFlight.value -= 1;
		}
	}

	async function uploadImage(file: File): Promise<string | null> {
		const data = await postUpload("/api/upload", file);
		if (!data) return null;
		const url = typeof data.url === "string" ? data.url : "";
		const width = Number(data.width);
		const height = Number(data.height);
		return url && width > 0 && height > 0 ? `${url}?w=${width}&h=${height}` : url;
	}

	async function uploadAudio(file: File): Promise<UploadedAudio | null> {
		const data = await postUpload("/api/upload/audio", file);
		if (!data || typeof data.url !== "string" || !data.url) return null;
		return {
			url: data.url,
			mime_type: typeof data.mime_type === "string" ? data.mime_type : undefined,
			size_bytes: typeof data.size_bytes === "number" ? data.size_bytes : undefined,
		};
	}

	return { uploadImage, uploadAudio, isUploading, error };
}
