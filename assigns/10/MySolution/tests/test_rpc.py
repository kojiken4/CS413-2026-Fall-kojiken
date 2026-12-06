"""Verify the embedded Assign07 transport and its public limits."""

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from subprocess import TimeoutExpired
from unittest import TestCase
from unittest.mock import patch

from runtime.assign07.MySolution.lambda_rpc import service
from studio_storage.studio import create_app


def call(method, params, request_id="case-1"):
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


class StudioRpcTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.client = create_app(database_path=Path(directory) / "rpc.sqlite3").test_client()

    def test_public_rpc_and_studio_share_one_application(self):
        with self.client.get("/") as studio:
            self.assertEqual(studio.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/health").status_code, 200)
        self.assertEqual(self.client.post("/studio/interpret").status_code, 405)
        response = self.client.post("/rpc", json=call("lambda.interpret", {"source": "6 * 7"}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {
            "jsonrpc": "2.0", "id": "case-1", "result": {"type": "sint", "value": "42"},
        })

    def test_real_language_errors_and_compile_targets(self):
        for source, code in (("if then", -32010), ("1 + true", -32011)):
            with self.subTest(source=source):
                response = self.client.post("/rpc", json=call("lambda.interpret", {"source": source}))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["error"]["code"], code)
        for target in ("python", "javascript"):
            with self.subTest(target=target):
                response = self.client.post(
                    "/rpc", json=call("lambda.compile", {"source": "6 * 7", "target": target}),
                )
                self.assertEqual(response.status_code, 200)
                result = response.json["result"]
                self.assertEqual(result["target"], target)
                self.assertIn("*", result["code"])

    def test_source_limit_counts_utf8_bytes(self):
        accepted = "6" + "\u2003" * 5461
        self.assertEqual(len(accepted.encode("utf-8")), 16_384)
        for source in (accepted, accepted + " "):
            with self.subTest(bytes=len(source.encode("utf-8"))):
                response = self.client.post("/rpc", json=call("lambda.typecheck", {"source": source}))
                self.assertEqual(response.status_code, 200)
                if source == accepted:
                    self.assertEqual(response.json["result"], {"type": "sint"})
                else:
                    self.assertEqual(response.json["error"]["code"], -32602)

    def test_http_body_limit_and_media_type(self):
        body = json.dumps(call("service.health", {})).encode("utf-8").ljust(262_144)
        at_limit = self.client.post("/rpc", data=body, content_type="application/json")
        self.assertEqual(at_limit.json["result"], {"status": "ok", "version": "1.0"})
        too_large = self.client.post("/rpc", data=body + b" ", content_type="application/json")
        self.assertEqual((too_large.status_code, too_large.data), (413, b""))
        streamed = self.client.post("/rpc", content_type="application/json", environ_overrides={
            "CONTENT_LENGTH": "", "wsgi.input": io.BytesIO(body + b" "), "wsgi.input_terminated": True,
        })
        self.assertEqual((streamed.status_code, streamed.data), (413, b""))
        wrong_type = self.client.post("/rpc", data=b"{}", content_type="text/plain")
        self.assertEqual((wrong_type.status_code, wrong_type.data), (415, b""))

    def test_batch_limit_reply_order_and_notifications(self):
        notification = {"jsonrpc": "2.0", "method": "service.health", "params": {}}
        batch = [notification, *(call("service.health", {}, n) for n in range(7))]
        response = self.client.post("/rpc", json=batch)
        self.assertEqual([item["id"] for item in response.json], list(range(7)))
        for payload in ([], batch + [notification]):
            with self.subTest(size=len(payload)):
                response = self.client.post("/rpc", json=payload)
                self.assertEqual(response.json["error"]["code"], -32600)
        no_reply = self.client.post("/rpc", json=[notification])
        self.assertEqual((no_reply.status_code, no_reply.data), (204, b""))

    def test_worker_timeout_is_reported_as_a_rpc_error(self):
        with patch.object(service.subprocess, "run", side_effect=TimeoutExpired("worker", 2)) as run:
            response = self.client.post("/rpc", json=call("lambda.interpret", {"source": "6 * 7"}))
        self.assertEqual(run.call_args.kwargs["timeout"], 2)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["error"], {"code": -32012, "message": "Interpretation timed out"})
