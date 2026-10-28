import unittest
from types import SimpleNamespace
from unittest.mock import patch

from httpx import Request, Response
from openai import PermissionDeniedError, RateLimitError

from backend.app.services import llm
from backend.app.routers.chat import (
    _PROVIDER_PERMISSION_ERROR,
    _RATE_LIMIT_ERROR,
    _UPSTREAM_ERROR,
    _upstream_error_message,
)


class ChatUpstreamErrorTests(unittest.TestCase):
    def test_rate_limit_error_returns_actionable_message(self):
        response = Response(429, request=Request("POST", "https://example.test"))
        error = RateLimitError(
            "quota exceeded",
            response=response,
            body={"error": {"message": "quota exceeded"}},
        )

        self.assertEqual(_upstream_error_message(error), _RATE_LIMIT_ERROR)

    def test_permission_error_returns_actionable_message(self):
        response = Response(403, request=Request("POST", "https://example.test"))
        error = PermissionDeniedError(
            "request not permitted",
            response=response,
            body={"error": {"message": "request not permitted"}},
        )

        self.assertEqual(
            _upstream_error_message(error), _PROVIDER_PERMISSION_ERROR
        )

    def test_other_provider_errors_keep_generic_message(self):
        self.assertEqual(
            _upstream_error_message(RuntimeError("provider failed")),
            _UPSTREAM_ERROR,
        )

    def test_custom_provider_does_not_receive_reasoning_effort(self):
        settings = SimpleNamespace(llm_base_url="https://llm.0xidized.xyz/v1")
        with patch.object(llm, "get_settings", return_value=settings):
            self.assertEqual(llm._extra_body("low"), {})

    def test_openrouter_effort_none_disables_reasoning(self):
        settings = SimpleNamespace(llm_base_url="https://openrouter.ai/api/v1")
        with patch.object(llm, "get_settings", return_value=settings):
            self.assertEqual(llm._extra_body("none")["reasoning"], {"enabled": False})
            self.assertEqual(llm._extra_body("low")["reasoning"], {"effort": "low"})
            self.assertNotIn("reasoning", llm._extra_body(None))

    def test_gemini_endpoint_receives_reasoning_effort(self):
        settings = SimpleNamespace(
            llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/"
        )
        with patch.object(llm, "get_settings", return_value=settings):
            self.assertEqual(
                llm._extra_body("low"), {"reasoning_effort": "low"}
            )


if __name__ == "__main__":
    unittest.main()
