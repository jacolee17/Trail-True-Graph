"""Read an Ark/OpenAI Responses SSE stream without persisting reasoning deltas."""

import json
import re


class IncompleteResponseError(RuntimeError):
    def __init__(self, reason):
        if reason == "length":
            reason = "max_output_tokens"
        self.reason = reason if reason in {"max_output_tokens", "content_filter"} else "unknown"
        super().__init__("Responses stream incomplete: " + self.reason)


def read_response_stream(stream, max_bytes=32 * 1024 * 1024):
    data_lines = []
    total_bytes = 0

    def dispatch():
        if not data_lines:
            return None
        data = "\n".join(data_lines)
        data_lines.clear()
        if data == "[DONE]":
            raise RuntimeError("Responses stream ended without a completed response")
        try:
            event = json.loads(data)
        except (ValueError, TypeError) as error:
            raise RuntimeError("Invalid JSON in Responses stream") from error
        if not isinstance(event, dict):
            raise RuntimeError("Invalid Responses stream event")
        kind = event.get("type")
        if kind == "response.incomplete":
            response = event.get("response") or {}
            if not isinstance(response, dict):
                raise RuntimeError("Invalid incomplete Responses payload")
            details = response.get("incomplete_details") or {}
            raise IncompleteResponseError(details.get("reason") if isinstance(details, dict) else None)
        if kind in {"error", "response.error", "response.failed", "response.incomplete"}:
            # Do not echo provider messages, which may include request content.
            response = event.get("response")
            details = event.get("error") or (
                response.get("error") if isinstance(response, dict) else None
            ) or event
            code = str(details.get("code") or "unknown") if isinstance(details, dict) else "unknown"
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", code):
                code = "unknown"
            raise RuntimeError("Responses stream unsuccessful: {} ({})".format(kind, code))
        if kind == "response.completed":
            response = event.get("response")
            if (
                not isinstance(response, dict)
                or response.get("status") != "completed"
                or not isinstance(response.get("output"), list)
            ):
                raise RuntimeError("Invalid completed Responses stream payload")
            return response
        return None

    while True:
        raw = stream.readline(max_bytes - total_bytes + 1)
        if not raw:
            result = dispatch()
            if result is not None:
                return result
            raise RuntimeError("Responses stream disconnected before completion")
        total_bytes += len(raw)
        if total_bytes > max_bytes:
            raise RuntimeError("Responses stream exceeded size limit")
        try:
            line = raw.decode("utf-8").rstrip("\r\n")
        except UnicodeDecodeError as error:
            raise RuntimeError("Invalid UTF-8 in Responses stream") from error
        if not line:
            result = dispatch()
            if result is not None:
                return result
        elif line.startswith("data:"):
            value = line[5:]
            data_lines.append(value[1:] if value.startswith(" ") else value)
