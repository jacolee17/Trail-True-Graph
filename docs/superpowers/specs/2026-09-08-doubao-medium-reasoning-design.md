# Doubao Medium Reasoning

Date: 2026-09-08

## Goal

Every request sent to `doubao-seed-2-1-pro-260628` must explicitly enable
deep thinking and use medium reasoning effort.

## Request Contract

Doubao Responses API payloads include:

```json
{
  "thinking": {
    "type": "enabled"
  },
  "reasoning": {
    "effort": "medium"
  }
}
```

Ark's Responses API rejects the Chat/Managed-Agent-style top-level
`reasoning_effort` field. The Responses request shape is
`reasoning.effort`; this was verified against the live endpoint.

This applies to:

- initial web search;
- sparse-result supplemental search;
- web-text risk inference;
- place-node-to-mileage mapping;
- editorial risk inference;
- second-pass JSON synthesis.

No Doubao request may contain:

```json
{
  "thinking": {
    "type": "disabled"
  }
}
```

## Provider Boundary

`DeepSeekClient._thinking_fields(low=...)` keeps its existing behavior:

- normal requests use `reasoning.effort = medium`;
- explicitly low-cost requests use `reasoning.effort = low`.

`DoubaoClient` overrides this policy. The legacy `low=True` call-site hint is
ignored for Doubao because the selected product policy requires medium
reasoning throughout the analysis pipeline.

This provider override avoids editing every inference call site and prevents a
future shared call path from accidentally disabling Doubao reasoning.

## Observability

AI request logs expose non-secret inference settings:

```json
{
  "thinking": "enabled",
  "reasoning_effort": "medium"
}
```

Prompt text, API keys, and raw reasoning content remain redacted.

## Tests

- `_thinking_fields()` returns enabled/medium for Doubao with both
  `low=False` and `low=True`.
- DeepSeek low/medium behavior remains unchanged.
- Search, place mapping, editorial risk, and JSON synthesis payloads all use
  enabled/medium for Doubao.
- A regression scan fails if any captured Doubao request contains disabled
  thinking or a reasoning effort other than medium.
- A real Ark request verifies the accepted payload contract and successful
  response.
