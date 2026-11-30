import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

import app  # noqa: E402
from deepseek_client import AgyOpenAIClient, GeminiClient, _extract_output_text  # noqa: E402


class AgyAndGeminiClientTests(unittest.TestCase):
    def test_agy_client_chat_completions_translation(self):
        with patch.dict(
            "os.environ",
            {
                "AGY_API_URL": "http://127.0.0.1:8045/v1/chat/completions",
                "AGY_API_KEY": "agy-secret",
                "AGY_MODEL": "agy-test-model",
            },
            clear=True,
        ):
            client = AgyOpenAIClient()
        self.assertTrue(client.configured)
        self.assertEqual(client.provider_name, "agy")
        self.assertEqual(client.model, "agy-test-model")
        self.assertEqual(client._thinking_fields(), {})

        fake_body = json.dumps(
            {
                "id": "chatcmpl_123",
                "model": "agy-test-model",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '<think>internal</think>{"candidates":[]}',
                        }
                    }
                ],
                "usage": {"total_tokens": 42},
            }
        ).encode("utf-8")

        with patch("urllib.request.urlopen", return_value=io.BytesIO(fake_body)) as opened:
            result = client._request(
                {
                    "model": client.model,
                    "input": "search trail",
                    "max_output_tokens": 2048,
                    "text": {
                        "format": {
                            "type": "json_schema",
                            "schema": {"type": "object"},
                        }
                    },
                }
            )
        req = opened.call_args.args[0]
        self.assertEqual(req.full_url, "http://127.0.0.1:8045/v1/chat/completions")
        self.assertEqual(req.headers.get("Authorization"), "Bearer agy-secret")
        sent = json.loads(req.data.decode("utf-8"))
        self.assertEqual(sent["model"], "agy-test-model")
        self.assertEqual(sent["max_tokens"], 2048)
        self.assertEqual(sent["messages"][0]["role"], "user")
        self.assertIn("Return only one JSON object", sent["messages"][0]["content"])
        self.assertEqual(json.loads(_extract_output_text(result)), {"candidates": []})

    def test_agy_client_unconfigured_without_url(self):
        with patch.dict("os.environ", {}, clear=True):
            client = AgyOpenAIClient()
        self.assertFalse(client.configured)
        with self.assertRaises(RuntimeError):
            client._request({"input": "hello"})

    def test_gemini_client_search_grounding_and_json_translation(self):
        with patch.dict(
            "os.environ",
            {
                "GEMINI_API_KEY": "gem-secret",
                "GEMINI_MODEL": "gemini-2.5-flash",
            },
            clear=True,
        ):
            client = GeminiClient()
        self.assertTrue(client.configured)
        self.assertEqual(client.provider_name, "gemini")
        self.assertEqual(client.model, "gemini-2.5-flash")

        fake_body = json.dumps(
            {
                "responseId": "gem_resp_1",
                "modelVersion": "gemini-2.5-flash",
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": '{"candidates": []}'}],
                        },
                        "groundingMetadata": {
                            "groundingChunks": [
                                {
                                    "web": {
                                        "uri": "https://www.2bulu.com/track/1",
                                        "title": "两步路轨迹",
                                    }
                                }
                            ]
                        },
                    }
                ],
                "usageMetadata": {"totalTokenCount": 99},
            }
        ).encode("utf-8")

        with patch("urllib.request.urlopen", return_value=io.BytesIO(fake_body)) as opened:
            result = client._request(
                {
                    "model": client.model,
                    "input": "find trail evidence",
                    "tools": [{"type": "web_search"}],
                    "text": {
                        "format": {
                            "type": "json_schema",
                            "schema": {"type": "object"},
                        }
                    },
                }
            )
        req = opened.call_args.args[0]
        self.assertEqual(
            req.full_url,
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
        )
        self.assertEqual(req.headers.get("X-goog-api-key"), "gem-secret")
        sent = json.loads(req.data.decode("utf-8"))
        self.assertEqual(sent["tools"], [{"google_search": {}}])
        self.assertNotIn("responseMimeType", sent["generationConfig"])
        self.assertEqual(json.loads(_extract_output_text(result)), {"candidates": []})
        annotations = result["output"][0]["content"][0]["annotations"]
        self.assertEqual(annotations[0]["url"], "https://www.2bulu.com/track/1")

    def test_app_routing_and_prototype_menu_include_agy_and_gemini(self):
        self.assertIs(app.MODEL_PROVIDERS["agy-custom"], app.AGY)
        self.assertIs(app.MODEL_PROVIDERS["agy"], app.AGY)
        self.assertIs(app.MODEL_PROVIDERS["gemini-2.5-flash"], app.GEMINI)
        self.assertIs(app.MODEL_PROVIDERS["gemini-2.5-pro"], app.GEMINI)
        self.assertIs(app.MODEL_PROVIDERS["gemini"], app.GEMINI)
        self.assertIn("agy-custom", app.PUBLIC_MODEL_ALIASES)
        self.assertIn("gemini-2.5-flash", app.PUBLIC_MODEL_ALIASES)

        html = (
            Path(__file__).resolve().parents[1] / "prototype" / "core-mobile-flow.html"
        ).read_text(encoding="utf-8")
        self.assertIn('data-model="agy-custom"', html)
        self.assertIn('data-model="gemini-2.5-flash"', html)
        self.assertIn('aria-checked="true" data-model="deepseek-v4.1-flash"', html)


if __name__ == "__main__":
    unittest.main()
