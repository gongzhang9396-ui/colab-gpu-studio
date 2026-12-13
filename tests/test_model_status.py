import json
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient

from app import config
from app.gateway import GatewayServer
from app.session_manager import SessionManager


class ModelStatusTests(unittest.TestCase):
    def setUp(self):
        storage = patch.multiple(
            config.AppStore, _load_json=staticmethod(lambda path, defaults: defaults), _atomic_write=Mock()
        )
        storage.start()
        self.addCleanup(storage.stop)
        self.store = config.AppStore()
        self.store.config["gateway"]["api_key"] = "local"
        self.bus = Mock()
        self.gateway = GatewayServer(self.store, self.bus)
        self.store.update_session_meta("default", "studio", {
            "endpoint": "first", "hardware": "A100", "model_alias": "q4",
            "service_type": "llama_server", "quant": "Strata", "llama_ok": True,
        })
        self.manual = self.gateway.add_manual_upstream("manual", "https://other.invalid", model_alias="q4")
        self.node = self.gateway.register_session_endpoint(
            "default", "studio", "https://target.invalid", "remote", "q4"
        )

    def test_reused_name_drops_old_model_and_bound_route(self):
        self.store.set_keepalive("default", "studio", {"enabled": True})
        runner = Mock()
        runner.run.return_value = Mock(
            exit_code=0, combined="[studio] second | Hardware: G4 | Shape: Standard | Variant: GPU"
        )
        session, = SessionManager(self.store, runner, self.bus).list_sessions("default")
        self.assertEqual(session["previous_gpu"], "A100")
        self.assertEqual(session["gpu_name"], "G4")
        self.assertFalse(session["model_alias"])
        self.assertFalse(session["llama_ok"])
        self.assertTrue(session["keepalive"]["enabled"])
        self.assertEqual([u["name"] for u in self.store.get_upstreams()], ["manual"])

    def test_qwen4_switch_prefers_compatible_alias_and_skips_stale_tunnel(self):
        self.gateway.register_session_endpoint(
            "default", "studio", "https://target.invalid", "remote", "qwen4-sc117-nvfp4"
        )
        for strategy in ("round_robin", "sticky_least_busy"):
            self.store.config["gateway"]["strategy"] = strategy
            for alias in ("qwen4-sc117-nvfp4", "qwen4-35b-a3b-ud-q4_k_xl"):
                body = json.dumps({"model": alias, "messages": [{"content": "test"}]}).encode()
                ordered = self.gateway._ordered_candidates(body)
                self.assertEqual(ordered[0]["id"], self.node["id"])
                self.assertEqual(len(ordered), 2)
        self.store.update_session_meta("default", "studio", {"openai_base_url": "https://new.invalid/v1"})
        self.assertNotIn(self.node["id"], [u["id"] for u in self.gateway._ordered_candidates(body)])

    def test_status_and_benchmark_never_switch_nodes(self):
        requests = []

        def upstream(req):
            requests.append(req)
            return httpx.Response(200, json={"model": "q4"})

        client = httpx.AsyncClient
        headers = {"X-Studio-Upstream": self.node["id"], "Authorization": "Bearer local"}
        with patch("app.gateway.httpx.AsyncClient", side_effect=lambda **kw: client(
            transport=httpx.MockTransport(upstream), **kw
        )) as factory, TestClient(self.gateway.app, headers=headers) as local:
            factory.assert_called_once()
            self.assertEqual(local.get("/v1/status").status_code, 200)
            self.assertEqual(self.gateway.status()["total_requests"], 0)
            result = local.post("/v1/chat/completions", json={"model": "q4"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(self.gateway.status()["total_requests"], 1)
            self.store.remove_upstream(self.node["id"])
            self.assertEqual(local.get("/v1/status").status_code, 404)
            self.assertEqual(local.post("/v1/chat/completions", json={}).status_code, 404)
        self.assertEqual(len(requests), 2)
        for req in requests:
            self.assertEqual(req.url.host, "target.invalid")
            self.assertEqual(req.headers["authorization"], "Bearer remote")
        self.assertEqual(json.loads(requests[1].content)["model"], "q4")

    def test_stream_reuses_pool_without_sharing_cookies_or_credentials(self):
        requests, clients = [], []
        client = httpx.AsyncClient

        def upstream(req):
            requests.append(req)
            return httpx.Response(200, content=b"data: [DONE]\n\n",
                                  headers={"content-type": "text/event-stream", "set-cookie": "session=private; Path=/"})

        def make_client(**kw):
            clients.append(client(transport=httpx.MockTransport(upstream), **kw))
            return clients[-1]

        with patch("app.gateway.httpx.AsyncClient", side_effect=make_client):
            for _ in range(2):
                with TestClient(self.gateway.app, headers={"x-api-key": "local"}) as local:
                    for node in (self.node["id"], self.node["id"], self.manual["id"]):
                        res = local.post("/v1/messages", headers={"X-Studio-Upstream": node},
                                         json={"stream": True, "model": "q4"})
                        self.assertEqual(res.content, b"data: [DONE]\n\n")
                    self.assertFalse(clients[-1].is_closed)
                    self.assertEqual(self.gateway.status()["active_streams"], 0)
                self.assertTrue(clients[-1].is_closed)
        self.assertEqual(len(clients), 2)
        self.assertEqual([r.headers.get("x-api-key") for r in requests], ["remote", "remote", None] * 2)
        self.assertTrue(all("cookie" not in r.headers for r in requests))
