import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from httpx import Request, Response
from openai import BadRequestError, InternalServerError, PermissionDeniedError, RateLimitError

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

    def _status_error(self, cls, code):
        response = Response(code, request=Request("POST", "https://example.test"))
        return cls("provider error", response=response, body=None)

    def _run_completion(self, side_effect):
        settings = SimpleNamespace(llm_model="main", llm_fallback_models=["backup"])
        client = Mock()
        client.chat.completions.create.side_effect = side_effect
        with (
            patch.object(llm, "get_settings", return_value=settings),
            patch.object(llm, "_client", return_value=client),
            patch.object(llm.time, "sleep"),
        ):
            result = llm._create_completion(None, [], 0.2, {})
        models = [c.kwargs["model"] for c in client.chat.completions.create.call_args_list]
        return result, models

    def test_overloaded_model_is_retried_then_falls_back(self):
        busy = lambda: self._status_error(InternalServerError, 503)
        result, models = self._run_completion([busy(), busy(), "answer"])

        self.assertEqual(result, "answer")
        self.assertEqual(models, ["main", "main", "backup"])

    def test_spent_quota_skips_straight_to_fallback(self):
        result, models = self._run_completion(
            [self._status_error(RateLimitError, 429), "answer"]
        )

        self.assertEqual(result, "answer")
        self.assertEqual(models, ["main", "backup"])

    def test_bad_request_is_raised_without_retry(self):
        with self.assertRaises(BadRequestError):
            self._run_completion([self._status_error(BadRequestError, 400)])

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
