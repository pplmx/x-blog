/** Shared "dead reader session → sign out + /login" handling for reader pages
 *  that keep their own guest prompt instead of using useReaderAuthPage. */
import { useReaderAuth } from "./useReaderAuth";

export function useReaderStaleSession() {
	const { logout, isStaleSession } = useReaderAuth();

	function handleStaleSession(cause: unknown): boolean {
		if (!isStaleSession(cause)) return false;
		logout();
		void navigateTo("/login");
		return true;
	}

	function handleFailure(cause: unknown, markFailed: () => void): boolean {
		if (handleStaleSession(cause)) return true;
		markFailed();
		return false;
	}

	return { handleStaleSession, handleFailure };
}
