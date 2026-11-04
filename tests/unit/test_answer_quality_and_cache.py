import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.app.agent.graph import (
    _build_generate_messages,
    _cache_query,
    _claim_cache_request,
    _detect_partial,
    _history_text,
    _is_cacheable,
    _store_cache_result,
    _stream_agent_pipeline,
    classify_and_decompose,
    generate,
    run_agent,
    stream_agent,
)
from backend.app.services import embeddings, semantic_cache
from qdrant_client.models import PayloadSchemaType


class AnswerQualityAndCacheTests(unittest.TestCase):
    def test_generation_prompt_requests_complete_requirement_lists(self):
        messages = _build_generate_messages(
            {
                "question": "What are the admission requirements?",
                "history": [],
                "relevant": [],
            }
        )
        system_prompt = messages[0]["content"]

        self.assertIn("do not make answers artificially brief", system_prompt)
        self.assertIn("include every relevant item", system_prompt)

    def test_generation_preserves_configured_reasoning_effort(self):
        state = {"question": "Where do I submit the requirements?", "relevant": []}
        with (
            patch(
                "backend.app.agent.graph.get_settings",
                return_value=SimpleNamespace(llm_answer_effort=None),
            ),
            patch("backend.app.agent.graph._build_generate_messages", return_value=[]),
            patch("backend.app.agent.graph.llm.chat", return_value=("At OSAS.", "")) as chat,
        ):
            result = generate(state)

        self.assertEqual(result["answer"], "At OSAS.")
        self.assertIsNone(chat.call_args.kwargs["effort"])

    def test_repeated_exact_query_reuses_cached_embedding(self):
        embeddings.embed_query.cache_clear()
        client = Mock()
        client.embed.return_value = SimpleNamespace(embeddings=[[0.1, 0.2]])
        settings = SimpleNamespace(embed_model="test-model")

        try:
            with (
                patch.object(embeddings, "_client", return_value=client),
                patch.object(embeddings, "get_settings", return_value=settings),
            ):
                first = embeddings.embed_query("admission requirements")
                second = embeddings.embed_query("admission requirements")

            self.assertEqual(first, second)
            client.embed.assert_called_once()
        finally:
            embeddings.embed_query.cache_clear()

    def test_exact_persistent_cache_hit_skips_embedding(self):
        expected = {"answer": "Saved answer", "sources": []}
        point = SimpleNamespace(
            payload={
                "answer_version": semantic_cache._ANSWER_CACHE_VERSION,
                "kb_version": 7,
                "result_json": '{"answer": "Saved answer", "sources": []}',
            }
        )
        client = Mock()
        client.scroll.return_value = ([point], None)
        settings = SimpleNamespace(
            semantic_cache_enabled=True,
            semantic_cache_collection="test-cache",
        )

        with (
            patch.object(semantic_cache, "get_settings", return_value=settings),
            patch.object(semantic_cache, "_client", return_value=client),
            patch.object(semantic_cache, "_read_kb_version", return_value=7),
            patch.object(semantic_cache, "_record_event"),
            patch.object(embeddings, "embed_query") as embed_query,
        ):
            result = semantic_cache.lookup("admission requirements")

        self.assertEqual(result, expected)
        embed_query.assert_not_called()
        client.query_points.assert_not_called()

    def test_verified_exact_answer_survives_knowledge_base_version_change(self):
        expected = {"answer": "Admin-verified answer", "sources": []}
        point = SimpleNamespace(
            payload={
                "answer_version": semantic_cache._ANSWER_CACHE_VERSION - 1,
                "kb_version": 7,
                "verified": True,
                "result_json": '{"answer": "Admin-verified answer", "sources": []}',
            }
        )
        client = Mock()
        client.scroll.return_value = ([point], None)
        settings = SimpleNamespace(
            semantic_cache_enabled=True,
            semantic_cache_collection="test-cache",
        )

        with (
            patch.object(semantic_cache, "get_settings", return_value=settings),
            patch.object(semantic_cache, "_client", return_value=client),
            patch.object(semantic_cache, "_read_kb_version", return_value=8),
            patch.object(semantic_cache, "_record_event"),
            patch.object(embeddings, "embed_query") as embed_query,
        ):
            result = semantic_cache.lookup("admission requirements")

        self.assertEqual(result, expected)
        embed_query.assert_not_called()
        client.query_points.assert_not_called()

    def test_cache_collection_ensures_exact_query_index(self):
        client = Mock()
        client.collection_exists.return_value = True
        settings = SimpleNamespace(
            semantic_cache_enabled=True,
            semantic_cache_collection="test-cache",
        )

        with (
            patch.object(semantic_cache, "get_settings", return_value=settings),
            patch.object(semantic_cache, "_client", return_value=client),
        ):
            semantic_cache.ensure_cache_collection()

        self.assertEqual(
            client.create_payload_index.call_args_list,
            [
                unittest.mock.call(
                    collection_name="test-cache",
                    field_name="query",
                    field_schema=PayloadSchemaType.KEYWORD,
                ),
                unittest.mock.call(
                    collection_name="test-cache",
                    field_name="answer_version",
                    field_schema=PayloadSchemaType.INTEGER,
                ),
                unittest.mock.call(
                    collection_name="test-cache",
                    field_name="verified",
                    field_schema=PayloadSchemaType.BOOL,
                ),
                unittest.mock.call(
                    collection_name="test-cache",
                    field_name="verified_request_id",
                    field_schema=PayloadSchemaType.KEYWORD,
                ),
            ],
        )

    def test_cache_flush_preserves_verified_answers(self):
        client = Mock()
        client.collection_exists.return_value = True
        settings = SimpleNamespace(
            semantic_cache_enabled=True,
            semantic_cache_collection="test-cache",
        )

        with (
            patch.object(semantic_cache, "get_settings", return_value=settings),
            patch.object(semantic_cache, "_client", return_value=client),
        ):
            semantic_cache.flush()

        client.delete.assert_called_once()
        cache_filter = client.delete.call_args.kwargs["points_selector"]
        self.assertEqual(
            cache_filter.must_not[0].key,
            "verified",
        )
        self.assertTrue(cache_filter.must_not[0].match.value)

    def test_standalone_questions_can_use_shared_cache_with_history(self):
        history = [{"role": "user", "content": "Tell me about scholarships."}]

        self.assertTrue(_is_cacheable("admission requirements", history))
        self.assertFalse(_is_cacheable("what about admission requirements?", history))
        self.assertFalse(_is_cacheable("tell me more about it", history))
        self.assertFalse(
            _is_cacheable("yes, I would like to know more about those", history)
        )
        self.assertFalse(_is_cacheable("sige po", history))

    def test_followup_rewrite_is_used_for_shared_cache_lookup(self):
        cached = {"answer": "Submit the scholarship requirements to the office."}
        history = [
            {"role": "user", "content": "What are the scholarship requirements?"},
            {"role": "assistant", "content": "Here are the requirements."},
        ]
        rewrite = {
            "intent": "question",
            "standalone": "Where should I submit the scholarship requirements?",
            "queries": ["scholarship requirements submission"],
        }

        with (
            patch("backend.app.agent.graph._init_graphs"),
            patch("backend.app.agent.graph.llm.chat_json", return_value=rewrite),
            patch("backend.app.agent.graph.cache_lookup", return_value=cached) as lookup,
        ):
            result = run_agent("Saan ipapasa?", history=history)

        lookup.assert_called_once_with(
            "Where should I submit the scholarship requirements?"
        )
        self.assertEqual(result["answer"], cached["answer"])
        self.assertEqual(result["standalone_question"], rewrite["standalone"])

    def test_stream_followup_rewrite_is_used_for_shared_cache_lookup(self):
        cached = {"answer": "Submit the scholarship requirements to the office."}
        history = [
            {"role": "user", "content": "What are the scholarship requirements?"},
            {"role": "assistant", "content": "Here are the requirements."},
        ]
        rewrite = {
            "intent": "question",
            "standalone": "Where should I submit the scholarship requirements?",
            "queries": ["scholarship requirements submission"],
        }

        with (
            patch("backend.app.agent.graph._init_graphs"),
            patch("backend.app.agent.graph.llm.chat_json", return_value=rewrite),
            patch("backend.app.agent.graph.cache_lookup", return_value=cached) as lookup,
        ):
            events = list(stream_agent("Saan ipapasa?", history=history))

        lookup.assert_called_once_with(
            "Where should I submit the scholarship requirements?"
        )
        self.assertEqual(events[-1]["data"]["answer"], cached["answer"])

    def test_cache_miss_rechecks_exact_key_after_lock_without_repeat_semantic_search(self):
        cached = {"answer": "Cached while this request was acquiring its lock."}
        settings = SimpleNamespace(semantic_cache_enabled=True)

        with (
            patch("backend.app.agent.graph._init_graphs"),
            patch("backend.app.agent.graph.get_settings", return_value=settings),
            patch("backend.app.agent.graph.cache_lookup", return_value=None) as lookup,
            patch("backend.app.agent.graph.embed_query", return_value=[0.1, 0.2]),
            patch("backend.app.agent.graph.claim_request_lock", return_value=True),
            patch(
                "backend.app.agent.graph.cache_lookup_exact",
                return_value=cached,
            ) as exact_lookup,
            patch("backend.app.agent.graph.release_request_lock"),
        ):
            result = run_agent("What are the scholarship requirements?")

        self.assertEqual(result["answer"], cached["answer"])
        lookup.assert_called_once_with("scholarship requirements")
        exact_lookup.assert_called_once_with("scholarship requirements")

    def test_stream_cache_miss_rechecks_exact_key_after_lock_without_repeat_search(self):
        cached = {"answer": "Cached while this request was acquiring its lock."}
        settings = SimpleNamespace(semantic_cache_enabled=True)

        with (
            patch("backend.app.agent.graph._init_graphs"),
            patch("backend.app.agent.graph.get_settings", return_value=settings),
            patch("backend.app.agent.graph.cache_lookup", return_value=None) as lookup,
            patch("backend.app.agent.graph.embed_query", return_value=[0.1, 0.2]),
            patch("backend.app.agent.graph.claim_request_lock", return_value=True),
            patch(
                "backend.app.agent.graph.cache_lookup_exact",
                return_value=cached,
            ) as exact_lookup,
            patch("backend.app.agent.graph.release_request_lock"),
        ):
            events = list(stream_agent("What are the scholarship requirements?"))

        self.assertEqual(events[-1]["data"]["answer"], cached["answer"])
        lookup.assert_called_once_with("scholarship requirements")
        exact_lookup.assert_called_once_with("scholarship requirements")

    def test_stream_stores_answer_under_rewritten_cache_query(self):
        state = {
            "question": "Where do I submit it?",
            "intent": "question",
            "standalone_question": "Where do I submit the admission requirements?",
            "history": [],
            "relevant": [],
        }
        cache_query = "Where do I submit the admission requirements?"
        cache_vector = [0.1, 0.2]

        with (
            patch(
                "backend.app.agent.graph.get_settings",
                return_value=SimpleNamespace(llm_answer_effort=None),
            ),
            patch("backend.app.agent.graph._preflight_graph") as preflight,
            patch("backend.app.agent.graph.route", return_value="generate"),
            patch(
                "backend.app.agent.graph._build_sources",
                return_value=[{"document_name": "Admission guide"}],
            ),
            patch("backend.app.agent.graph._build_generate_messages", return_value=[]),
            patch("backend.app.agent.graph.llm.chat_stream", return_value=iter(["Submit it to the Registrar."])) as chat_stream,
            patch("backend.app.agent.graph.cache_store") as cache_store,
        ):
            preflight.invoke.return_value = state
            events = list(
                _stream_agent_pipeline(
                    state,
                    "trace",
                    0.0,
                    True,
                    cache_query,
                    cache_vector,
                )
            )

        cache_store.assert_called_once_with(
            cache_query,
            cache_vector,
            {
                "answer": "Submit it to the Registrar.",
                "reasoning": "",
                "sources": [{"document_name": "Admission guide"}],
                "escalated": False,
                "partial": False,
                "standalone_question": "Where do I submit the admission requirements?",
            },
        )
        self.assertEqual(events[-1]["data"]["answer"], "Submit it to the Registrar.")
        self.assertIsNone(chat_stream.call_args.kwargs["effort"])

    def test_preclassified_state_does_not_repeat_query_rewrite(self):
        state = {
            "question": "Saan ipapasa?",
            "intent": "question",
            "standalone_question": "Where should I submit the scholarship requirements?",
            "sub_queries": ["Where should I submit the scholarship requirements?"],
        }

        with patch("backend.app.agent.graph.llm.chat_json") as chat_json:
            result = classify_and_decompose(state)

        self.assertEqual(result, {})
        chat_json.assert_not_called()

    def test_cache_store_includes_standalone_rewrite_alias(self):
        result = {
            "answer": "Scholarship requirements depend on the type.",
            "standalone_question": "What are the scholarship requirements?",
        }

        with patch("backend.app.agent.graph.cache_store") as cache_store:
            _store_cache_result(
                "ano mga scholarship requirements?",
                [0.1, 0.2],
                result,
            )

        self.assertEqual(cache_store.call_count, 2)
        cache_store.assert_any_call(
            "ano mga scholarship requirements?", [0.1, 0.2], result
        )
        cache_store.assert_any_call(
            "What are the scholarship requirements?", None, result
        )

    def test_common_information_request_phrasings_reuse_canonical_cache_query(self):
        self.assertEqual(
            _cache_query("Do you know admission requirements?", []),
            "admission requirements",
        )
        self.assertEqual(
            _cache_query(
                "how about admission?",
                [
                    {"role": "user", "content": "scholarship requirements?"},
                    {"role": "assistant", "content": "Here they are."},
                ],
            ),
            "admission requirements",
        )
        self.assertEqual(
            _cache_query("Can you tell me the scholarship requirements?", []),
            "scholarship requirements",
        )

    def test_conditional_followup_is_not_rewritten_as_standalone_cache_query(self):
        self.assertEqual(
            _cache_query("Do you know if I qualify?", []),
            "Do you know if I qualify?",
        )

    def test_concurrent_request_waits_for_saved_answer(self):
        cached = {"answer": "Shared answer"}
        with (
            patch(
                "backend.app.agent.graph.claim_request_lock",
                return_value=False,
            ),
            patch(
                "backend.app.agent.graph.cache_lookup_exact",
                return_value=cached,
            ),
            patch("backend.app.agent.graph.sleep"),
        ):
            key, token, result = _claim_cache_request(
                "admission requirements", "trace"
            )

        self.assertIsNotNone(key)
        self.assertIsNone(token)
        self.assertEqual(result, cached)

    def test_long_answer_keeps_closing_offer_for_followup_rewrite(self):
        offer = "Would you like to know more about the retention criteria?"
        history = [
            {"role": "user", "content": "What are the requirements for enrollment?"},
            {"role": "assistant", "content": "- requirement\n" * 300 + offer},
        ]

        transcript = _history_text(history)

        self.assertIn(offer, transcript)
        self.assertLess(len(transcript), 800)

    def test_partial_marker_is_stripped_and_flagged(self):
        self.assertEqual(
            _detect_partial("The office is in Building A.\n[PARTIAL]"),
            ("The office is in Building A.", True),
        )

    def test_answer_opening_with_not_found_is_partial_without_marker(self):
        answer = (
            "I couldn't find the graduation fee in the provided context — it "
            "lists tuition and other fees, but no graduation fee."
        )
        self.assertEqual(_detect_partial(answer), (answer, True))
        self.assertTrue(_detect_partial("Hindi ko nakita ang eksaktong petsa.")[1])

    def test_complete_answer_is_not_partial(self):
        answer = "Submit the dropping form to the Registrar within the first two weeks."
        self.assertEqual(_detect_partial(answer), (answer, False))

    def test_missing_side_detail_late_in_answer_is_not_partial(self):
        answer = "- requirement\n" * 40 + "I couldn't find the office hours."
        self.assertFalse(_detect_partial(answer)[1])

    def test_lock_keys_match_case_and_whitespace_variants(self):
        self.assertEqual(
            semantic_cache.cache_lock_key("Admission   Requirements"),
            semantic_cache.cache_lock_key(" admission requirements "),
        )


if __name__ == "__main__":
    unittest.main()
