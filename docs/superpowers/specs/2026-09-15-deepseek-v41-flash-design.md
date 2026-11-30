# DeepSeek V4.1 Flash Integration

## Proposed Scope

- Add an independent `deepseek-v4.1-flash` model choice and make it the
  initial frontend selection. Preserve existing Pro and Doubao choices.
- Route the new choice to Ark `/api/v3/responses` using the exact model
  `deepseek-v4-1-flash-260910`.
- Use the credential supplied in the latest request through `ARK_API_KEY`
  at runtime only. Never persist credentials in source, reports, or logs.
- Use the new model for search, supplementary search, place mapping,
  editorial inference, and structured-output repair.
- Support the supplied streaming Responses contract. Assemble the terminal
  response from SSE events without duplicating text deltas or tool outputs;
  handle API errors and incomplete streams explicitly.
- Apply `web_search.max_keyword=3` to Flash requests that use web search,
  not to mapping or inference requests that need no search.
- Preserve existing per-stage reasoning policy unless the provider rejects
  it. Do not silently fall back to a different model.
- Keep frontend layout, geometry calculations, and evidence integrity rules
  unchanged.

## Alternatives

1. Recommended: independent selectable provider configuration with streamed
   Responses support, preserving accurate model identities in reports.
2. Configuration-only experiment: override the current Pro model environment
   variable and use non-streaming responses. Faster, but the public Pro alias
   would misrepresent Flash and this would not exercise the supplied stream
   contract.

## Verification

- Add provider routing, request payload, SSE completion/error, and model
  isolation regressions.
- Run existing backend tests and syntax/diff checks.
- Run the original reference GPX from Downloads through `_process_job`
  in a bounded local process with fresh search-cache storage.
- Use real Ark calls; no mock evidence, cached-search replay, debug HTTP
  listener, or adb reverse.
- Persist sanitized job events and the resulting report as local JSON.
- Report actual model, stage completion/failure, source counts, admitted
  tracks, editorial status, integrity result, and elapsed time. A valid
  degraded report is not equivalent to successful full inference.
- API access failures or exhausted retries remain explicit; never fabricate
  missing sources or risk scores.

## Review

Scope is limited to the additional model and its end-to-end verification.
No new route acquisition platform, scoring policy, or frontend redesign is
included. User approved implementation.

## Verified Provider Adaptations

- Live Ark returned HTTP 400 for `text.format.type=json_schema`. Flash sends
  the same schema as an output instruction instead; downstream parsing,
  validation, and existing repair attempts remain authoritative.
- Live Flash returned explicit `</think>` delimiters inside `output_text`.
  The Flash adapter removes the explicitly delimited non-final prefix and
  reasoning output items before logging or parsing. Unclosed thinking blocks
  fail explicitly. No arbitrary JSON fragment is selected by this adapter.
- A stream ending with `max_output_tokens` may be retried once with doubled
  output budget (at least 24000). Content filtering, unknown incomplete
  reasons, and disconnected streams are not retried by this policy.
