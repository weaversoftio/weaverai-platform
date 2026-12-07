/** Fixed-text lead-ins the backend uses when it has to give up on a turn
 * because the model backend/gateway itself is unreachable or erroring — as
 * opposed to a normal reply. See backend/app/services/assistant_service.py
 * (_GATEWAY_UNAVAILABLE_TEXT) and backend/app/services/litellm_client.py
 * (the error chunks it synthesizes on a non-2xx gateway response). Matched
 * by prefix, not exact string, since the litellm_client.py cases append
 * dynamic detail (HTTP status / exception text) after the fixed lead-in.
 *
 * Deliberately excludes the MAX_ROUND_TRIPS message ("I've reached the
 * maximum of N tool-calling steps...") — that's a graceful, working-as-
 * intended stop, not a failure, and flagging it as an error would mislead.
 *
 * If backend wording ever changes, the only consequence of missing an
 * update here is a lost cosmetic flag — never broken rendering.
 */
export const ASSISTANT_ERROR_CONTENT_PREFIXES = [
  "I can't reach the platform's LiteLLM gateway right now",
  'The model backend returned an error (HTTP',
  "Couldn't reach the model backend:",
] as const

export function isAssistantErrorContent(
  content: string | null | undefined,
): boolean {
  if (!content) return false
  return ASSISTANT_ERROR_CONTENT_PREFIXES.some((prefix) =>
    content.startsWith(prefix),
  )
}
