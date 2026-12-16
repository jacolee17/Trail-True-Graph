import io
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from responses_stream import read_response_stream
from deepseek_client import ArkFlashClient, ArkDeepSeekClient, DoubaoClient


def stream_event(event, newline="\n"):
    return ("data: " + json.dumps(event) + newline * 2).encode()


COMPLETED = {
    "id": "resp_test",
    "status": "completed",
    "output": [
        {"type": "web_search_call", "id": "search_1"},
        {"type": "message", "content": [{"type": "output_text", "text": "hello"}]},
    ],
    "usage": {"total_tokens": 12},
}


class ResponseStreamTests(unittest.TestCase):
    def test_runner_rejects_partial_and_missing_segment_scores(self):
        from scripts.run_flash_analysis import complete_risk_report
        report = {
            "provenance": {"analysis_status": "completed"},
            "place_node_mapping": {"status": "completed"},
            "integrity": {"status": "passed"},
            "segments": [{"id": "seg_01"}, {"id": "seg_02"}],
            "editorial_risk": {
                "status": "completed",
                "segments": [{"segment_id": "seg_01"}, {"segment_id": "seg_02"}],
                "scores": dict(road_condition=8, terrain=8, endurance=8, overall=8),
            },
        }
        self.assertTrue(complete_risk_report(report))
        broken = deepcopy(report)
        broken["provenance"]["analysis_status"] = "partial"
        self.assertFalse(complete_risk_report(broken))
        broken = deepcopy(report)
        broken["editorial_risk"]["segments"] = [{"segment_id": "seg_01"}] * 2
        self.assertFalse(complete_risk_report(broken))
        broken = deepcopy(report)
        broken["editorial_risk"]["scores"]["overall"] = None
        self.assertFalse(complete_risk_report(broken))

    def test_returns_terminal_response_without_duplicate_deltas(self):
        data = stream_event({"type": "response.output_text.delta", "delta": "hello"})
        data += stream_event({"type": "response.completed", "response": COMPLETED})
        data += b"data: [DONE]\n\n"
        self.assertEqual(read_response_stream(io.BytesIO(data)), COMPLETED)

    def test_multiline_crlf_comments_and_event_names(self):
        data = (
            b": keepalive\r\nevent: response.completed\r\n"
            b'data: {"type":"response.completed",\r\n'
            b'data: "response":{"status":"completed","output":[]}}\r\n\r\n'
        )
        self.assertEqual(read_response_stream(io.BytesIO(data))["output"], [])

    def test_eof_after_terminal_event_without_blank_line(self):
        data = stream_event({"type": "response.completed", "response": COMPLETED}).rstrip()
        self.assertEqual(read_response_stream(io.BytesIO(data)), COMPLETED)

    def test_missing_terminal_response_is_not_success(self):
        for data in (b"", b"data: [DONE]\n\n", stream_event(
            {"type": "response.output_text.delta", "delta": "partial"}
        )):
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                read_response_stream(io.BytesIO(data))

    def test_failure_and_incomplete_are_explicit(self):
        for kind in ("error", "response.error", "response.failed", "response.incomplete"):
            with self.subTest(kind=kind), self.assertRaises(RuntimeError):
                read_response_stream(io.BytesIO(stream_event({
                    "type": kind, "code": "upstream_error",
                    "response": {"status": "failed"},
                })))

    def test_malformed_event_and_terminal_response_rejected(self):
        for event in ([], {"type": "response.completed"}, {
            "type": "response.completed", "response": {"status": "incomplete"}
        }, {"type": "response.completed", "response": {"status": "completed"}}):
            with self.subTest(event=event), self.assertRaises(RuntimeError):
                read_response_stream(io.BytesIO(stream_event(event)))
        with self.assertRaises(RuntimeError):
            read_response_stream(io.BytesIO(b"data: not-json\n\n"))

    def test_stream_size_is_bounded(self):
        with self.assertRaises(RuntimeError):
            read_response_stream(io.BytesIO(b":" + b"x" * 200), max_bytes=100)


class FlashClientTests(unittest.TestCase):
    def test_flash_configuration_is_independent(self):
        with patch.dict("os.environ", {"ARK_API_KEY": "test-key"}, clear=True):
            client = ArkFlashClient()
            pro = ArkDeepSeekClient()
            doubao = DoubaoClient()
        self.assertEqual(client.model, "deepseek-v4-1-flash-261214")
        self.assertEqual(client.text_risk_model, client.model)
        self.assertTrue(client.configured)
        self.assertEqual(client.endpoint, "https://ark.cn-beijing.volces.com/api/v3/responses")
        self.assertEqual(pro.model, "deepseek-v4-pro-ga-260813")
        self.assertNotEqual(doubao.model, client.model)
        self.assertEqual(client._thinking_fields(), {"reasoning": {"effort": "medium"}})
        self.assertEqual(client._thinking_fields(low=True), {"reasoning": {"effort": "low"}})

    def test_transport_prepares_all_flash_requests_without_mutation(self):
        with patch.dict("os.environ", {"ARK_API_KEY": "test-key"}, clear=True):
            client = ArkFlashClient()
        for tools in (None, [], [{"type": "web_search"}]):
            payload = {"model": client.model, "input": "test", **client._thinking_fields()}
            if tools is not None:
                payload["tools"] = tools
            original = deepcopy(payload)
            response = io.BytesIO(stream_event({"type": "response.completed", "response": COMPLETED}))
            with patch("urllib.request.urlopen", return_value=response) as opened:
                self.assertEqual(client._request(payload), COMPLETED)
            sent = json.loads(opened.call_args.args[0].data)
            self.assertTrue(sent["stream"])
            self.assertEqual(sent["model"], client.model)
            self.assertEqual(sent["reasoning"], {"effort": "medium"})
            if tools:
                self.assertEqual(sent["tools"], [{"type": "web_search", "max_keyword": 3}])
            else:
                self.assertNotIn("web_search", json.dumps(sent))
            self.assertEqual(payload, original)

    def test_pro_retains_non_streaming_transport(self):
        with patch.dict("os.environ", {"ARK_API_KEY": "test-key"}, clear=True):
            client = ArkDeepSeekClient()
        response = io.BytesIO(json.dumps(COMPLETED).encode())
        with patch("urllib.request.urlopen", return_value=response) as opened:
            self.assertEqual(client._request({"model": client.model}), COMPLETED)
        self.assertNotIn("stream", json.loads(opened.call_args.args[0].data))

    def test_schema_becomes_instruction_for_string_and_synthesis_input(self):
        client = ArkFlashClient()
        for input_value in ("search", [{"role": "user", "content": "synthesize"}]):
            payload = {
                "model": client.model, "input": input_value,
                "text": {"format": {"type": "json_schema", "schema": {
                    "type": "object", "required": ["candidates"],
                }}},
            }
            original = deepcopy(payload)
            response = io.BytesIO(stream_event({
                "type": "response.completed", "response": COMPLETED,
            }))
            with patch("urllib.request.urlopen", return_value=response) as opened:
                client._request(payload)
            sent = json.loads(opened.call_args.args[0].data)
            self.assertNotIn("text", sent)
            self.assertIn("candidates", json.dumps(sent["input"]))
            self.assertEqual(payload, original)

    def test_model_routing_and_frontend_default(self):
        import app
        self.assertIs(app.MODEL_PROVIDERS["deepseek-v4.1-flash"], app.FLASH)
        self.assertIs(app.MODEL_PROVIDERS["deepseek-v4.1-flash-1214"], app.FLASH)
        self.assertIs(app.MODEL_PROVIDERS["deepseek-v4-1-flash-261214"], app.FLASH)
        self.assertIs(app.MODEL_PROVIDERS["deepseek-v4-1-flash-1214-261214"], app.FLASH)
        self.assertIs(app.MODEL_PROVIDERS["deepseek-v4-1-flash-260910"], app.FLASH)
        self.assertIsNot(app.FLASH, app.DEEPSEEK)
        with patch.object(app.FLASH, "api_key", "flash-only-secret"):
            self.assertEqual(app._safe_ai_payload("flash-only-secret"), "[redacted]")
        html = (Path(__file__).resolve().parents[1] / "prototype/core-mobile-flow.html").read_text()
        self.assertIn('let currentModel = "deepseek-v4.1-flash"', html)
        self.assertIn('aria-checked="true" data-model="deepseek-v4.1-flash"', html)

    def test_explicit_thinking_blocks_are_removed_before_logging_and_parsing(self):
        from deepseek_client import _extract_output_text
        client = ArkFlashClient()
        terminal = deepcopy(COMPLETED)
        terminal["output"] = [
            {"type": "reasoning", "summary": [{"text": "private analysis"}]},
            {"type": "message", "content": [
                {"type": "output_text", "text": "preface with { braces }</think>"},
                {"type": "output_text", "text": '<think>analysis</think>{"candidates":[]}',
                 "annotations": [{"type": "url_citation", "url": "https://example.com"}]},
            ]},
        ]
        response = io.BytesIO(stream_event({"type": "response.completed", "response": terminal}))
        with patch("urllib.request.urlopen", return_value=response):
            result = client._request({"model": client.model})
        self.assertEqual(json.loads(_extract_output_text(result)), {"candidates": []})
        self.assertNotIn("analysis", json.dumps(result))
        self.assertIn("url_citation", json.dumps(result))

    def test_token_limit_retries_once_but_filter_and_disconnect_do_not(self):
        client = ArkFlashClient()
        incomplete = stream_event({"type": "response.incomplete", "response": {
            "incomplete_details": {"reason": "max_output_tokens"},
        }})
        completed = stream_event({"type": "response.completed", "response": COMPLETED})
        with patch("urllib.request.urlopen", side_effect=[
            io.BytesIO(incomplete), io.BytesIO(completed),
        ]) as opened:
            result = client._request({"model": client.model, "max_output_tokens": 12000})
        self.assertEqual(result["adapter_retry"]["attempts"], 2)
        self.assertEqual(json.loads(opened.call_args.args[0].data)["max_output_tokens"], 24000)
        with patch("urllib.request.urlopen", side_effect=[
            io.BytesIO(incomplete), io.BytesIO(incomplete),
        ]) as opened:
            with self.assertRaises(RuntimeError):
                client._request({"model": client.model})
            self.assertEqual(opened.call_count, 2)
        filtered = stream_event({"type": "response.incomplete", "response": {
            "incomplete_details": {"reason": "content_filter"},
        }})
        for data in (filtered, b""):
            with patch("urllib.request.urlopen", return_value=io.BytesIO(data)) as opened:
                with self.assertRaises(RuntimeError):
                    client._request({"model": client.model})
                self.assertEqual(opened.call_count, 1)

    def test_ark_length_reason_triggers_budget_retry(self):
        client = ArkFlashClient()
        incomplete = stream_event({"type": "response.incomplete", "response": {
            "incomplete_details": {"reason": "length"},
            "usage": {"output_tokens": 12000,
                      "output_tokens_details": {"reasoning_tokens": 12000}},
        }})
        completed = stream_event({"type": "response.completed", "response": COMPLETED})
        with patch("urllib.request.urlopen", side_effect=[
            io.BytesIO(incomplete), io.BytesIO(completed),
        ]) as opened:
            result = client._request({"model": client.model, "max_output_tokens": 12000})
        self.assertEqual(opened.call_count, 2)
        self.assertEqual(result["adapter_retry"]["reason"], "max_output_tokens")
        self.assertEqual(json.loads(opened.call_args.args[0].data)["max_output_tokens"], 24000)


if __name__ == "__main__":
    unittest.main()
