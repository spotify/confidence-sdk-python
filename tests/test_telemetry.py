import asyncio
import unittest
from unittest.mock import patch, MagicMock, AsyncMock

import requests

from confidence import telemetry as telemetry_module
from confidence.telemetry import Telemetry, PROTOBUF_AVAILABLE
from confidence.confidence import Confidence, Region

if PROTOBUF_AVAILABLE:
    from confidence.telemetry_pb2 import ProtoLibraryTraces

    ProtoTraceId = ProtoLibraryTraces.ProtoTraceId
    ProtoStatus = ProtoLibraryTraces.ProtoTrace.ProtoRequestTrace.ProtoStatus
else:
    from confidence.telemetry import ProtoTraceId, ProtoStatus

LATENCY = ProtoTraceId.PROTO_TRACE_ID_RESOLVE_LATENCY
SUCCESS = ProtoStatus.PROTO_STATUS_SUCCESS
UPLOAD_URL = "https://resolver.confidence.dev/v1/telemetry:upload"


class SyncThread:
    """Runs a background thread target inline so assertions are deterministic."""

    def __init__(self, target, args=(), daemon=None):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


def resolve_response():
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "resolvedFlags": [
            {
                "flag": "flags/test-flag",
                "variant": "flags/test-flag/variants/on",
                "value": {"enabled": True},
                "flagSchema": {"schema": {"enabled": {"boolSchema": {}}}},
                "reason": "RESOLVE_REASON_MATCH",
            }
        ],
        "resolveToken": "token",
    }
    return response


def telemetry_calls(mock_post):
    return [c for c in mock_post.call_args_list if c.kwargs.get("url") == UPLOAD_URL]


@unittest.skipUnless(PROTOBUF_AVAILABLE, "protobuf not available")
class TestTelemetry(unittest.TestCase):
    def setUp(self):
        Telemetry._instance = None
        Telemetry._initialized = False

    def test_drain_builds_monitoring_payload_and_consumes_traces(self):
        telemetry = Telemetry("1.0.0")
        telemetry.add_trace(LATENCY, 100, SUCCESS)

        payload = telemetry.drain()

        self.assertEqual(payload["platform"], "PROTO_PLATFORM_PYTHON")
        library = payload["libraryTraces"][0]
        self.assertEqual(library["library"], "PROTO_LIBRARY_CONFIDENCE")
        self.assertEqual(library["libraryVersion"], "1.0.0")
        self.assertEqual(
            library["traces"][0]["requestTrace"],
            {"millisecondDuration": "100", "status": "PROTO_STATUS_SUCCESS"},
        )
        self.assertIsNone(telemetry.drain())

    def test_disabled_telemetry_collects_nothing(self):
        telemetry = Telemetry("1.0.0", disabled=True)
        self.assertIsNone(telemetry.add_trace(LATENCY, 100, SUCCESS))
        self.assertIsNone(telemetry.drain())

    def test_flushes_before_trace_that_crosses_cap(self):
        telemetry = Telemetry("1.0.0")
        telemetry.add_trace(LATENCY, 1, SUCCESS)
        trace_bytes = telemetry._buffered_bytes
        with patch.object(telemetry_module, "MAX_UPLOAD_BYTES", trace_bytes * 2):
            self.assertIsNone(telemetry.add_trace(LATENCY, 2, SUCCESS))
            batch = telemetry.add_trace(LATENCY, 3, SUCCESS)

        durations = [
            t["requestTrace"]["millisecondDuration"]
            for t in batch["libraryTraces"][0]["traces"]
        ]
        self.assertEqual(durations, ["1", "2"])
        remaining = telemetry.drain()["libraryTraces"][0]["traces"]
        self.assertEqual(remaining[0]["requestTrace"]["millisecondDuration"], "3")

    @patch("confidence.confidence.threading.Thread", SyncThread)
    @patch("requests.post")
    def test_resolve_uploads_telemetry_without_header(self, mock_post):
        mock_post.return_value = resolve_response()
        confidence = Confidence(client_secret="secret", region=Region.GLOBAL)

        confidence.resolve_boolean_details("test-flag", False)

        resolve_headers = mock_post.call_args_list[0].kwargs["headers"]
        self.assertNotIn("X-CONFIDENCE-TELEMETRY", resolve_headers)
        uploads = telemetry_calls(mock_post)
        self.assertEqual(len(uploads), 1)
        body = uploads[0].kwargs["json"]
        self.assertEqual(body["clientSecret"], "secret")
        self.assertEqual(len(body["monitoring"]["libraryTraces"][0]["traces"]), 1)

    @patch("confidence.confidence.threading.Thread", SyncThread)
    @patch("requests.post")
    def test_upload_failure_does_not_fail_resolve(self, mock_post):
        def post(url, **kwargs):
            if url == UPLOAD_URL:
                raise requests.exceptions.ConnectionError("down")
            return resolve_response()

        mock_post.side_effect = post
        confidence = Confidence(client_secret="secret", region=Region.GLOBAL)

        result = confidence.resolve_boolean_details("test-flag.enabled", False)

        self.assertTrue(result.value)

    @patch("requests.post")
    def test_disabled_telemetry_never_uploads(self, mock_post):
        mock_post.return_value = resolve_response()
        confidence = Confidence(
            client_secret="secret", region=Region.GLOBAL, disable_telemetry=True
        )

        confidence.resolve_boolean_details("test-flag", False)
        confidence.close()

        self.assertEqual(telemetry_calls(mock_post), [])

    @patch("requests.post")
    def test_close_uploads_buffered_traces(self, mock_post):
        confidence = Confidence(client_secret="secret", region=Region.GLOBAL)
        confidence._telemetry.add_trace(LATENCY, 5, SUCCESS)

        confidence.close()

        self.assertEqual(len(telemetry_calls(mock_post)), 1)

    def test_async_resolve_uploads_telemetry(self):
        client = MagicMock()
        client.post = AsyncMock(return_value=resolve_response())
        confidence = Confidence(
            client_secret="secret", region=Region.GLOBAL, async_client=client
        )

        async def run():
            await confidence.resolve_boolean_details_async("test-flag", False)
            await confidence.close_async()

        asyncio.run(run())

        uploads = telemetry_calls(client.post)
        self.assertEqual(len(uploads), 1)
        self.assertEqual(uploads[0].kwargs["json"]["clientSecret"], "secret")


if __name__ == "__main__":
    unittest.main()
