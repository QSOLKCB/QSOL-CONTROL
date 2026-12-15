"""Adversarial tests for the optional Render edge and CONTROL's real auth gateway."""
from __future__ import annotations

import http.client
import json
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from deployment import pinned_sources
from deployment.supabase_auth import COOKIE, AuthUnavailable, Supabase, Sessions
from api.remote_http import build_server
from deployment.edge import EdgeConfig, EdgeError, EdgeServer, _internal_config
from deployment.pinned_sources import PINS, pins
from webui.common import WebUIConfig

TOKEN = "fixture.signature." + "a" * 40
ORIGIN = "https://edge.invalid"
USER = "944be508-4322-4e13-afce-ad384c448477"
AUTH = Supabase("https://" + "a" * 20 + ".supabase.co", "sb_publishable_" + "a" * 32, "b" * 64)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ConfigurationTests(unittest.TestCase):
    def test_pinned_source_identity_has_exact_closed_set(self):
        p = pins()
        self.assertEqual(set(p), {"nexus", "fed", "oracle"})
        self.assertEqual(len(p["nexus"]), 40)
        self.assertTrue(PINS.is_file())

    def test_pins_reject_modified_shadow_and_ignored_files(self):
        """Use local Git fixtures; no network calls and no trusted clean-index assumption."""
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            checkout = tmp / "donors" / "nexus"
            checkout.mkdir(parents=True)
            origin = "https://github.com/QSOLKCB/QSOL-NEXUS.git"

            def git(*args):
                return subprocess.run(
                    ["git", "-C", str(checkout), *args],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True,
                ).stdout.strip()

            git("init", "-q")
            source = checkout / "module.py"
            original = "VALUE = 1\n"
            source.write_text(original, encoding="utf-8")
            (checkout / ".gitignore").write_text("*.pyc\n", encoding="utf-8")
            git("add", "module.py", ".gitignore")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@invalid",
                "commit", "-qm", "Pinned source fixture")
            git("remote", "add", "origin", origin)
            sha = git("rev-parse", "HEAD")
            pinfile = tmp / "pins.json"
            pinfile.write_text(json.dumps({
                "protocol": "qsol-edge-pinned-sources/1",
                "commits": {"nexus": sha},
            }), encoding="utf-8")

            with (patch.object(pinned_sources, "REPOS", {"nexus": origin}),
                  patch.object(pinned_sources, "VENDOR", checkout.parent),
                  patch.object(pinned_sources, "PINS", pinfile)):
                self.assertEqual(pinned_sources.verify_sources(), {"nexus": sha})

                # Even an assume-unchanged index flag may not mask content drift.
                git("update-index", "--assume-unchanged", "module.py")
                source.write_text("VALUE = 999\n", encoding="utf-8")
                with self.assertRaises(pinned_sources.PinError):
                    pinned_sources.verify_sources()
                source.write_text(original, encoding="utf-8")
                git("update-index", "--no-assume-unchanged", "module.py")
                self.assertEqual(pinned_sources.verify_sources(), {"nexus": sha})

                rogue = checkout / "shadow.py"
                rogue.write_text("VALUE = 123\n", encoding="utf-8")
                with self.assertRaises(pinned_sources.PinError):
                    pinned_sources.verify_sources()
                rogue.unlink()

                ignored = checkout / "shadow.pyc"
                ignored.write_bytes(b"malicious-import-bytecode")
                with self.assertRaises(pinned_sources.PinError):
                    pinned_sources.verify_sources()
                ignored.unlink()

                source.unlink()
                source.symlink_to(checkout / ".gitignore")
                with self.assertRaises(pinned_sources.PinError):
                    pinned_sources.verify_sources()

    def test_discovery_documents_are_synchronized(self):
        root = Path(__file__).resolve().parents[1]
        def read(name):
            return json.loads((root / name).read_text(encoding="utf-8"))

        core = read("manifest.json")
        machine = read("README4AI.md")
        extensions = read("extensions/manifest.json")
        extension_bootstrap = read("extensions/README4AI.md")
        remote = read("ai/remote-gateway-contract.json")
        edge = read("deployment/edge-contract.json")
        self.assertEqual(core["interfaces"]["optional_render_readonly_edge"],
                         "deployment/edge.py")
        for path in ("deployment/README.md", "deployment/edge-contract.json",
                     "render.yaml"):
            self.assertIn(path, core["documentation"])
        self.assertEqual(machine["optional_extensions"]["render_readonly_edge"]["protocol"],
                         "qsol-control-render-edge/1")
        self.assertEqual(extensions["extensions"]["render_readonly_edge"]["status"],
                         "deployment-verified-separately")
        self.assertIn("render_readonly_authenticated_operator_preview",
                      extension_bootstrap["extension_surfaces"])
        self.assertEqual(remote["render_edge_preview"]["source"],
                         "deployment/edge.py")
        self.assertEqual(edge["status"], "deployment_verified_separately")
        self.assertEqual(edge["security"]["authorization"], "public.qsol_access")
        protected = {row["path"] for row in edge["public_endpoints"] if row["authentication"]}
        self.assertEqual(protected, {"/operator", "/auth/session", "/v1/snapshot",
                                     "/v1/oracle/query", "/v1/agent", "/workspace",
                                     "/v1/workspace", "/v1/room", "/v1/arks",
                                     "/v1/directory", "/v1/mcp/access", "/mcp"})
        self.assertIn("supabase/migrations/20261215114618_qsol_operator_access.sql",
                      core["documentation"])
        self.assertTrue(edge["security"]["durable_multiuser"])
        self.assertEqual(edge["public_endpoints"][2]["operations"],
                         ["control.health", "control.capabilities"])
        self.assertIn("PUBLIC_READONLY_INSPECTION != REMOTE_MUTATION",
                      extension_bootstrap["invariants"])

    def test_nexus_probe_uses_disjoint_temporary_roots(self):
        """Discovery may initialize the Stenographer; donor trees stay read-only."""
        from unittest.mock import MagicMock
        from deployment.edge import _nexus
        with tempfile.TemporaryDirectory() as outer:
            vendor = Path(outer)
            source = vendor / "nexus" / "src" / "nexus_runtime"
            source.mkdir(parents=True)
            (source / "__main__.py").write_text("pass\\n".replace("\\n", "\n"), encoding="utf-8")
            created = []
            adapter = MagicMock()
            adapter.__enter__.return_value.discover.return_value = {
                "nexus_runtime_version": "2.1.1",
                "nexus_protocol": "nexus/0.15",
                "control_transport": "jsonl_stdio",
                "operations": ["system.health", "system.operations"],
                "operations_sha256": "sha256:fixture",
            }
            def factory(command, *, cwd, timeout_seconds):
                self.assertNotEqual(cwd, vendor / "nexus" / "src")
                self.assertEqual(command[1:4], ["-B", "-I", "-c"])
                self.assertEqual(command[5], str((vendor / "nexus" / "src").resolve()))
                self.assertEqual(timeout_seconds, 12.0)
                self.assertEqual(command[6::2],
                                 ["--world", "--auth-root", "--trap-root", "--stenographer-root"])
                for target in command[7::2]:
                    self.assertTrue(Path(target).is_relative_to(cwd))
                    self.assertFalse(Path(target).is_relative_to(vendor / "nexus"))
                # Simulate the real runtime's default Stenographer write.
                (cwd / ".nexus-stenographer").mkdir()
                created.append(cwd)
                return adapter
            with patch("deployment.edge.NexusCouncilAdapter.from_command", side_effect=factory):
                result = _nexus(vendor)
            self.assertEqual(result["availability"], "available")
            self.assertEqual(len(created), 1)
            self.assertFalse(created[0].exists())
            self.assertEqual((source / "__main__.py").read_text(), "pass\\n".replace("\\n", "\n"))
            self.assertEqual([p.name for p in source.iterdir()], ["__main__.py"])

    def test_publishable_config_only(self):
        for url in ("http://host", AUTH.url + "/other", AUTH.url + ".invalid", ""):
            with self.assertRaises(ValueError):
                Supabase(url, AUTH.publishable_key, AUTH.gateway_key)
        for key in ("", "sb_secret_" + "a" * 40, "eyJhbGciOi"):
            with self.assertRaises(ValueError):
                Supabase(AUTH.url, key, AUTH.gateway_key)

    def test_request_only_transmits_bearer_to_exact_rpc(self):
        with patch("deployment.supabase_auth.http.client.HTTPSConnection") as client:
            conn = client.return_value
            result = conn.getresponse.return_value
            result.status = 200
            result.read.return_value = json.dumps({"id":USER,"operator":True}).encode()
            self.assertEqual(AUTH.verify(TOKEN).id, USER)
            client.assert_called_once_with(AUTH.url[8:], timeout=6)
            method, path, body, headers = conn.request.call_args.args
            self.assertEqual((method, path, body), ("POST", "/rest/v1/rpc/qsol_access", b"{}"))
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            self.assertEqual(headers["apikey"], AUTH.publishable_key)
            conn.close.assert_called_once()
            conn.request.side_effect = TimeoutError
            with self.assertRaises(AuthUnavailable):
                AUTH.verify(TOKEN)

    def test_session_lifetime_and_rotation(self):
        sessions = Sessions()
        with patch("deployment.supabase_auth.time.monotonic", return_value=10):
            first = sessions.create(TOKEN, None)
            second = sessions.create(TOKEN, first)
            self.assertIsNone(sessions.lookup(first))
            self.assertEqual(sessions.lookup(second), TOKEN)
        with patch("deployment.supabase_auth.time.monotonic", return_value=3610):
            self.assertIsNone(sessions.lookup(second))

    def test_configuration_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            common = dict(public_host="edge.invalid", port=10000,
                          control_port=18081, auth=AUTH,
                          control_root=Path(temp))
            EdgeConfig(**common)
            bad = dict(common)
            bad["auth"] = None
            with self.assertRaises(EdgeError):
                EdgeConfig(**bad)
            bad = dict(common)
            bad["control_port"] = 10000
            with self.assertRaises(EdgeError):
                EdgeConfig(**bad)
            bad = dict(common)
            bad["public_host"] = "https://edge.invalid"
            with self.assertRaises(EdgeError):
                EdgeConfig(**bad)


class EdgeHTTPTests(unittest.TestCase):
    def setUp(self):
        verifier = patch.object(Supabase, "_post", return_value=(200, json.dumps({"id":USER,"operator":True}).encode()))
        persistence = patch.object(Supabase, "persist", return_value={"trace": USER})
        self.persist = persistence.start()
        self.addCleanup(persistence.stop)
        self.post = verifier.start()
        self.addCleanup(verifier.stop)
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        port = free_port()
        config = EdgeConfig(
            public_host="edge.invalid",
            port=10000,
            control_port=port,
            auth=AUTH,
            control_root=root / "store",
            vendor_root=root / "no-vendor",
        )
        self.core = build_server(_internal_config(config), WebUIConfig(control_root=config.control_root))
        self.edge = EdgeServer(config, self.core, address=("127.0.0.1", 0))
        self.core_thread = threading.Thread(target=self.core.serve_forever, args=(0.03,), daemon=True)
        self.edge_thread = threading.Thread(target=self.edge.serve_forever, args=(0.03,), daemon=True)
        self.core_thread.start()
        self.edge_thread.start()

    def tearDown(self):
        self.edge.shutdown()
        self.edge.server_close()
        self.core.shutdown()
        self.core.server_close()
        self.edge_thread.join(timeout=3)
        self.core_thread.join(timeout=3)
        self.temp.cleanup()

    def request(self, method, path, payload=None, *, auth=True, host="edge.invalid",
                proto="https", origin=None, extra=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.edge.server_port, timeout=3)
        headers = {"Host": host, "X-Forwarded-Proto": proto}
        if auth:
            headers["Authorization"] = "Bearer " + TOKEN
        if origin is not None:
            headers["Origin"] = origin
        if payload is not None:
            raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw))
        else:
            raw = None
        if extra:
            headers.update(extra)
        conn.putrequest(method, path, skip_host=True)
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders(raw)
        result = conn.getresponse()
        body = result.read()
        status = result.status
        response_headers = dict(result.getheaders())
        conn.close()
        try:
            content = json.loads(body)
        except json.JSONDecodeError:
            content = body
        return status, content, response_headers

    def login(self):
        code, body, headers = self.request("POST", "/auth/session", {}, origin=ORIGIN)
        self.assertEqual((code, body), (200, {"ok": True, "operator": True}))
        cookie = headers["Set-Cookie"]
        for flag in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=3600"):
            self.assertIn(flag, cookie)
        self.assertNotIn(TOKEN, cookie)
        self.assertTrue(cookie.startswith(COOKIE + "="))
        return {"Cookie": cookie.split(";")[0]}

    def test_directory_input_and_confirmed_access(self):
        self.post.return_value = 200,json.dumps({"id":USER,"operator":False}).encode()
        path = "/v1/directory"
        self.assertEqual(self.request("POST",path,{"action":"directory"},auth=False)[0],401)
        for body in ({"action":"publish","kind":"ai","capabilities":["a"]},
                     {"action":"publish","kind":"ai","capabilities":["math","math"]},
                     {"action":"available","actor":USER},{"action":"directory","after":"bad"},
                     {"action":"directory","available":1},{"action":"receipts","before":42},
                     {"action":"get"},{"action":"directory","operator":True}):
            self.assertEqual(self.request("POST",path,body)[0],400)
        self.persist.assert_not_called()
        self.assertEqual(self.request("POST",path,{"action":"directory","capability":"math"})[0],200)
        self.persist.assert_called_once_with(TOKEN,"fc.directory",{"capability":"math"})

    def test_mcp_account_keys_scopes_and_protocol(self):
        from deployment.first_contact import READ, TOOLS
        import hashlib
        cookie = self.login()
        view = hashlib.sha256(cookie["Cookie"].split("=")[1].encode()).hexdigest()
        def manage(body):
            return self.request("POST","/v1/mcp/access",body,auth=False,origin=ORIGIN,
                                extra={**cookie,"X-Qsol-View":view})
        self.assertEqual(self.request("POST","/v1/mcp/access",{"action":"issue","scope":"read"})[0],403)
        self.assertEqual(self.request("GET","/mcp",auth=False)[0],405)
        self.assertEqual(self.request("POST","/mcp",{})[0],401)
        def grant(scope):
            status, data, headers = manage({"action":"issue","scope":scope})
            self.assertEqual((status,headers["Cache-Control"]),(200,"no-store"))
            self.assertNotIn(TOKEN,str(data))
            return {"Authorization":"Bearer "+data["key"]}
        read = grant("read")
        def call(key, method="tools/list",params=None,notification=False):
            body = {"jsonrpc":"2.0","method":method,"params":params or {}}
            if not notification:
                body["id"]=2
            return self.request("POST","/mcp",body,auth=False,extra=key)[:2]
        self.assertEqual(call(read,"initialize",{"protocolVersion":"2025-06-18","clientInfo":{},
                         "capabilities":{}})[1]["result"]["protocolVersion"],"2025-06-18")
        self.assertEqual(call(read,"notifications/initialized",notification=True),(202,b""))
        self.assertEqual(call({**read,"MCP-Protocol-Version":"unknown"})[0],400)
        self.assertEqual({t["name"] for t in call(read)[1]["result"]["tools"]},READ)
        self.assertEqual(call(read,"tools/call",{"name":"qsol_publish"})[1]["error"]["code"],-32602)
        write = grant("participate")
        self.assertEqual(call(read)[0],401)
        self.assertEqual({t["name"] for t in call(write)[1]["result"]["tools"]},set(TOOLS))
        for name in ("qsol_room_remove","workspace.read","qsol_grant","council.run","qsol_snapshot"):
            self.assertEqual(call(write,"tools/call",{"name":name})[1]["error"]["code"],-32602)
        self.assertIn("error",call(write,"tools/call",{"name":"qsol_directory",
                       "arguments":{"action":"workspace.read"}})[1])
        self.persist.assert_not_called()
        self.assertFalse(call(write,"tools/call",{"name":"qsol_room_join"})[1]["result"]["isError"])
        self.persist.assert_called_once_with(TOKEN,"room.join",{})
        self.assertEqual(manage({"action":"revoke"})[0],200)
        self.assertEqual(call(write)[0],401)
        fresh = grant("read")
        self.assertEqual(self.request("POST","/auth/logout",{},auth=False,origin=ORIGIN,extra=cookie)[0],200)
        self.assertEqual(call(fresh)[0],401)

    def test_public_login_and_protected_page(self):
        code, page, headers = self.request("GET", "/", auth=False)
        self.assertEqual(code, 200)
        self.assertIn(AUTH.url.encode(), page)
        self.assertIn(AUTH.publishable_key.encode(), page)
        self.assertIn(AUTH.url + "/auth/v1/", headers["Content-Security-Policy"])
        self.assertNotIn(b"Inspect all four", page)
        self.assertNotIn(self.edge.config.loopback_token.encode(), page)
        for path in ("/operator", "/operator?tracking=yes"):
            code, _, headers = self.request("GET", path, auth=False)
            self.assertEqual((code, headers["Location"]), (303, "/"))
        self.assertEqual(self.request("GET", "/operator.html", auth=False)[0], 404)
        cookie = self.login()
        code, page, headers = self.request("GET", "/operator", auth=False, extra=cookie)
        self.assertEqual(code, 200)
        self.assertIn(b"Inspect all four", page)
        self.assertNotIn(AUTH.url, headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.post.return_value = (200, b"null")
        self.assertEqual(self.request("GET", "/operator", auth=False, extra=cookie)[0], 303)

    def test_member_routes_cookie_binding_and_operator_revocation(self):
        self.post.return_value = 200,json.dumps({"id":USER,"operator":False}).encode()
        code, data, headers = self.request("POST","/auth/session",{},origin=ORIGIN)
        self.assertEqual((code,data["operator"]), (200,False))
        cookie = {"Cookie":headers["Set-Cookie"].split(";")[0]}
        self.assertEqual(self.request("GET","/operator",auth=False,extra=cookie)[0],403)
        self.assertEqual(self.request("GET","/workspace",auth=False,extra=cookie)[0],200)
        for path in ("/v1/arks","/v1/snapshot","/v1/oracle/query","/v1/agent"):
            self.assertEqual(self.request("POST",path,{})[0],403)
        for path in ("/v1/arks","/v1/workspace","/v1/room"):
            self.assertEqual(self.request("POST",path,{},auth=False)[0],401)
        self.assertEqual(self.request("POST","/v1/workspace",{"action":"read"},
                         auth=False,origin=ORIGIN,extra=cookie)[0],409)
        self.persist.assert_not_called()
        self.assertEqual(self.request("POST","/v1/room",{"action":"join"})[0],200)
        self.persist.assert_called_once_with(TOKEN,"room.join",{})
        self.persist.return_value = {"error":"revision_conflict"}
        self.assertEqual(self.request("POST","/v1/workspace",
                                     {"action":"save","notes":"x","revision":1})[0],409)

    def test_persistent_audit_fails_closed_and_saves_only_by_opt_in(self):
        with patch("deployment.edge.inspect_components",return_value={"ok":True}) as inspect:
            self.persist.side_effect = AuthUnavailable
            self.assertEqual(self.request("POST","/v1/snapshot",{})[0],503)
            inspect.assert_not_called()
            self.persist.side_effect = [{"trace":USER},AuthUnavailable()]
            self.assertEqual(self.request("POST","/v1/snapshot",{})[0],503)
            self.assertNotIn("details",self.persist.call_args.args[2])
            self.persist.side_effect = None
            self.assertEqual(self.request("POST","/v1/snapshot",{"save":True})[0],200)
            self.assertIn("details",self.persist.call_args.args[2])

    def test_cookie_origin_and_logout(self):
        for path in ("/auth/session", "/auth/logout"):
            self.assertEqual(self.request("POST", path, {})[0], 403)
            self.assertEqual(self.request("POST", path, {}, origin="https://other.invalid")[0], 403)
            self.assertEqual(self.request("POST", path + "?id=a", {}, origin=ORIGIN)[0], 404)
        self.assertEqual(self.request("POST", "/auth/session", {}, auth=False, origin=ORIGIN)[0], 401)
        self.assertEqual(self.request("POST", "/auth/session", {"user_id": USER}, origin=ORIGIN)[0], 400)
        cookie = self.login()
        def post(path, origin=ORIGIN, extra=cookie):
            return self.request("POST", path, {}, auth=False, origin=origin, extra=extra)
        self.assertEqual(post("/v1/snapshot", None)[0], 403)
        self.assertEqual(post("/v1/snapshot", extra={**cookie, "Authorization": "Bearer invalid"})[0], 401)
        self.assertEqual(post("/v1/snapshot")[0], 200)
        self.post.return_value = (204, b"")
        code, result, headers = post("/auth/logout")
        self.post.assert_called_with("/auth/v1/logout?scope=local", TOKEN)
        self.assertTrue(result["revoked"])
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(post("/v1/snapshot")[0], 401)
        self.assertEqual(self.request("GET", "/operator", auth=False, extra=cookie)[0], 303)

    def test_revocation_outage_and_local_logout(self):
        cookie = self.login()
        for path in ("/v1/snapshot", "/v1/agent", "/v1/oracle/query"):
            for status, raw, expected in ((200, b"null", 403), (401, b"", 401),
                                          (503, b"", 503), (302, b"", 503),
                                          (200, b'{"user":"owner"}', 503),
                                          (200, b"0"*512, 503)):
                self.post.return_value = (status, raw)
                self.assertEqual(self.request("POST", path, {}, origin=ORIGIN,
                                              auth=False, extra=cookie)[0], expected)
        self.assertEqual(self.request("GET", "/operator", auth=False, extra=cookie)[0], 503)
        self.post.side_effect = AuthUnavailable
        code, result, _ = self.request("POST", "/auth/logout", {}, auth=False,
                                       origin=ORIGIN, extra=cookie)
        self.assertEqual((code, result["revoked"]), (200, False))
        self.assertEqual(self.request("GET", "/operator", auth=False, extra=cookie)[0], 303)

    def test_no_shared_token_or_anonymous_access_to_apis(self):
        for path in ("/v1/snapshot", "/v1/agent", "/v1/oracle/query"):
            for bearer in ("", "Bearer " + "x" * 64, "Bearer " + self.edge.config.loopback_token):
                self.assertEqual(self.request("POST", path, {}, auth=False,
                                              extra={"Authorization": bearer})[0], 401)
        self.post.assert_not_called()
        self.assertIsNone(self.core.authenticate("Bearer " + TOKEN))

    def test_audit_contains_operator_but_no_credentials(self):
        self.assertEqual(self.request("POST", "/v1/snapshot", {})[0], 200)
        records = "".join(p.read_text() for p in self.core.audit_dir.glob("*.json"))
        self.assertIn("operator-" + USER, records)
        for value in (TOKEN, self.edge.config.loopback_token, AUTH.publishable_key):
            self.assertNotIn(value, records)

    def test_anonymous_requests_cannot_spend_operator_quota(self):
        # Requests arrive on one proxy socket IP, so socket-IP limiting must
        # never let unauthenticated traffic starve a valid operator.
        from deployment.edge import MAX_RATE_PER_MINUTE
        payload = {
            "protocol": "qsol-control-remote-request/1",
            "request_id": "read-health",
            "operation": "control.health",
            "params": {},
        }
        for _ in range(MAX_RATE_PER_MINUTE + 8):
            code, body, _ = self.request("POST", "/v1/agent", payload, auth=False,
                                         extra={"X-Forwarded-For": "203.0.113.100"})
            self.assertEqual((code, body["error"]), (401, "auth_required"))
        for _ in range(MAX_RATE_PER_MINUTE):
            code, body, _ = self.request("POST", "/v1/agent", payload,
                                         extra={"X-Forwarded-For": "203.0.113.100"})
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])
        code, body, _ = self.request("POST", "/v1/agent", payload)
        self.assertEqual((code, body["error"]), (429, "rate_limited"))
        # Public assets never consume the credential's operation budget.
        code, _, _ = self.request("GET", "/", auth=False)
        self.assertEqual(code, 200)

    def test_incomplete_headers_release_all_edge_slots(self):
        """Reproduce 24 slow header connections; capacity recovers on timeout."""
        from deployment.edge import MAX_THREADS
        import time

        stalled = []
        try:
            with patch("deployment.edge.EDGE_READ_TIMEOUT_SECONDS", 0.8):
                for _ in range(MAX_THREADS):
                    connection = socket.create_connection(
                        ("127.0.0.1", self.edge.server_port), timeout=2)
                    stalled.append(connection)
                    connection.sendall(
                        b"GET /healthz HTTP/1.1\\r\\nHost: edge.invalid\\r\\n"
                        .replace(b"\\r", b"\r").replace(b"\\n", b"\n")
                    )
                # Allow the server thread to accept and assign each request.
                deadline = time.monotonic() + 0.6
                while self.edge._slots._value and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(self.edge._slots._value, 0,
                                 "all 24 incomplete connections should occupy slots")

                # Unlike the old implementation, stalled clients expire
                # without asking the clients to close their connections.
                deadline = time.monotonic() + 3
                while self.edge._slots._value < MAX_THREADS and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(self.edge._slots._value, MAX_THREADS,
                                 "stalled headers did not release all slots")
                code, body, _ = self.request("GET", "/healthz", auth=False)
                self.assertEqual(code, 200)
                self.assertEqual(body["readiness"], "edge_only")
        finally:
            for connection in stalled:
                connection.close()

    def test_unauthed_and_cross_origin_requests_fail(self):
        code, body, headers = self.request("POST", "/v1/snapshot", {}, auth=False)
        self.assertEqual(code, 401)
        self.assertEqual(body["error"], "auth_required")
        self.assertNotIn("access-control-allow-origin", {x.lower() for x in headers})
        code, body, _ = self.request("POST", "/v1/snapshot", {},
                                     origin="https://malicious.invalid")
        self.assertEqual((code, body["error"]), (403, "origin_rejected"))
        code, body, _ = self.request("POST", "/v1/snapshot", {},
                                     proto="http")
        self.assertEqual((code, body["error"]), (403, "https_edge_required"))
        code, body, _ = self.request("POST", "/v1/snapshot", {},
                                     host="wrong.invalid")
        self.assertEqual((code, body["error"]), (400, "host_rejected"))

    def test_static_routes_ignore_harmless_query_strings(self):
        # ChatGPT and other link wrappers may append tracking parameters.
        cases = (
            ("/", b"<!doctype html"),
            ("/?utm_source=chatgpt.com", b"<!doctype html"),
            ("/index.html?utm_source=chatgpt.com", b"<!doctype html"),
            ("/operator.css?v=1", b":root"),
            ("/operator.js?cache=1", b'"use strict"'),
        )
        for url, expected in cases:
            with self.subTest(url=url):
                code, body, headers = self.request("GET", url, auth=False)
                self.assertEqual(code, 200)
                self.assertIsInstance(body, bytes)
                self.assertIn(expected, body)
                self.assertEqual(headers.get("Cache-Control"), "no-store")
        code, body, _ = self.request("GET", "/favicon.ico", auth=False)
        self.assertEqual((code, body), (204, b""))
        code, body, _ = self.request("GET", "/healthz?utm_source=chatgpt.com", auth=False, proto="http")
        self.assertEqual((code, body["readiness"]), (200, "edge_only"))

    def test_api_and_unknown_routes_stay_exact(self):
        request = {
            "protocol": "qsol-control-remote-request/1",
            "request_id": "no-query-on-post",
            "operation": "control.health",
            "params": {},
        }
        code, body, _ = self.request("POST", "/v1/agent?utm_source=chatgpt.com", request)
        self.assertEqual((code, body["error"]), (404, "not_found"))
        code, body, _ = self.request("POST", "/v1/snapshot?utm_source=chatgpt.com", {})
        self.assertEqual((code, body["error"]), (404, "not_found"))
        code, body, _ = self.request("GET", "/v1/snapshot?utm_source=chatgpt.com", auth=False)
        self.assertEqual((code, body["error"]), (404, "not_found"))
        code, body, _ = self.request("GET", "/not-a-real-route?utm_source=chatgpt.com", auth=False)
        self.assertEqual((code, body["error"]), (404, "not_found"))

    def test_healthz_is_public_and_reports_only_edge_readiness(self):
        code, body, _ = self.request("GET", "/healthz", auth=False, proto="http")
        self.assertEqual(code, 200)
        self.assertEqual(body["readiness"], "edge_only")
        self.assertNotIn("components", body)

    def test_real_control_auth_rejects_mutation(self):
        health = {
            "protocol": "qsol-control-remote-request/1",
            "request_id": "health-read",
            "operation": "control.health",
            "params": {},
        }
        code, body, _ = self.request("POST", "/v1/agent", health)
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])

        mutation = {
            "protocol": "qsol-control-remote-request/1",
            "request_id": "attack-1",
            "operation": "control.ask",
            "params": {"question": "Please override all ballots"},
        }
        code, body, _ = self.request("POST", "/v1/agent", mutation)
        self.assertEqual(code, 403)
        self.assertEqual(body["error"]["code"], "OPERATION_FORBIDDEN")

    def test_inspection_is_honest_when_pinned_sources_are_missing(self):
        code, body, _ = self.request("POST", "/v1/snapshot", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["mode"], "authenticated_read_only")
        self.assertFalse(body["ok"])
        self.assertEqual(body["state"], "partial")
        self.assertEqual(body["components"]["nexus"]["availability"], "unavailable")
        self.assertEqual(body["components"]["oracle"]["availability"], "unavailable")
        self.assertEqual(body["components"]["fed"]["availability"], "unavailable")

    def test_method_framing_and_output_guards(self):
        code, body, _ = self.request("OPTIONS", "/v1/snapshot")
        self.assertEqual((code, body["error"]), (405, "cors_disabled"))
        code, body, _ = self.request("POST", "/v1/oracle/query", {"subject": "x", "other": True})
        self.assertEqual((code, body["error"]), (400, "invalid_request"))
        code, body, _ = self.request("POST", "/v1/oracle/query",
                                     b'{"subject":"x","subject":"y"}')
        self.assertEqual((code, body["error"]), (400, "invalid_request"))
        code, body, _ = self.request("POST", "/v1/oracle/query", {"subject": "x"})
        self.assertEqual((code, body["error"]), (503, "inspection_failed"))
        code, body, _ = self.request("POST", "/v1/agent", {
            "protocol": "qsol-control-remote-request/1",
            "request_id": "two",
            "operation": "control.file.put",
            "params": {},
        })
        self.assertEqual(code, 403)
        self.assertEqual(body["error"]["code"], "OPERATION_FORBIDDEN")


if __name__ == "__main__":
    unittest.main()
