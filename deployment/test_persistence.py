"""HTTP and native World Ark regression checks, no network services needed."""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from deployment import world_ark as ark
from deployment.pinned_sources import VENDOR
from deployment.persistence import Refused, Storage
from deployment.supabase_auth import AccessDenied, AuthUnavailable, Supabase
from deployment.test_edge import USER, AUTH, TOKEN


class PersistenceTests(unittest.TestCase):
    def test_startup_scrubs_secret_before_subprocesses(self):
        from deployment.edge import run
        env = {"QSOL_PERSISTENCE_KEY": AUTH.gateway_key,
               "SUPABASE_URL": AUTH.url, "SUPABASE_PUBLISHABLE_KEY": AUTH.publishable_key,
               "RENDER_EXTERNAL_HOSTNAME":"edge.invalid"}
        with patch.dict(os.environ, env), patch("deployment.edge.verify_sources", side_effect=OSError):
            with self.assertRaises(OSError):
                run()
            self.assertNotIn("QSOL_PERSISTENCE_KEY", os.environ)

    def test_proof_only_on_storage_and_preflight(self):
        with patch('deployment.supabase_auth.http.client.HTTPSConnection') as factory:
            conn = factory.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = b'true'
            self.assertTrue(AUTH.ready())
            headers = conn.request.call_args.args[3]
            self.assertNotIn("Authorization",headers)
            self.assertEqual(headers['X-Qsol-Gateway'],AUTH.gateway_key)
            response.read.return_value = b'{"revision":0}'
            AUTH.persist(TOKEN,'workspace.read',{})
            headers = conn.request.call_args.args[3]
            self.assertEqual(headers['X-Qsol-Gateway'],AUTH.gateway_key)
            self.assertEqual(headers['Authorization'],'Bearer '+TOKEN)
            AUTH.logout(TOKEN)
            self.assertNotIn('X-Qsol-Gateway',conn.request.call_args.args[3])
            self.assertNotIn(AUTH.gateway_key,repr(AUTH))
            with self.assertRaises(ValueError):
                Supabase(AUTH.url,AUTH.publishable_key,'')
            for body in (b'null', b'[]', b'1'*1600000):
                response.read.return_value = body
                with self.assertRaises(AuthUnavailable):
                    AUTH.persist(TOKEN,'workspace.read',{})

    def test_client_never_sets_actor_or_audit(self):
        cfg = MagicMock()
        storage = Storage(cfg,TOKEN,MagicMock(operator=False))
        for action in (dict(action='save',notes='',revision=False),
                       dict(action='save',notes='α'*4097,revision=1),
                       dict(action='read',owner_id=USER),
                       dict(action='start',operation='edge.snapshot'),
                       dict(action='history',before='-1')):
            with self.assertRaises(Refused):
                storage.execute('/v1/workspace', action)
        for action in (dict(action='post',kind='bot',body='test'),
                       dict(action='post',kind='ai',body='x'*501),
                       dict(action='post',kind='ai',body=' '),
                       dict(action='join',operator=True)):
            with self.assertRaises(Refused):
                storage.execute('/v1/room',action)
        with self.assertRaises(AccessDenied):
            storage.execute('/v1/arks',dict(action='checkpoint',revision=0))
        cfg.auth.persist.assert_not_called()

    def test_strict_package(self):
        with tempfile.TemporaryDirectory() as d:
            for i,name in enumerate(['../other','/tmp/root','objects/x.json','objects/../bad']):
                files = dict.fromkeys([name,'SHA256SUMS','FORMAT.md','RECOVERY.md'],'')
                with self.assertRaises(ValueError):
                    ark.unpack(ark.encode(dict(protocol=ark.FORMAT,files=files)), Path(d)/str(i))
            self.assertFalse((Path(d)/'other').exists())

    @unittest.skipUnless((VENDOR/'nexus/src').is_dir(), 'requires pinned donor')
    def test_native_ark_recovery_and_tamper(self):
        info, blob = ark.verify(VENDOR,ark.encode({'revision': 1,'notes':'Δ'}),checkpoint=True)
        self.assertEqual(ark.verify(VENDOR,blob),(info,blob))
        self.assertEqual(info['object_count'],1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'native'
            ark.unpack(blob,path)
            self.assertEqual(ark.pack(path),blob)
        package = json.loads(blob)
        key = next(k for k in package['files'] if k.startswith('objects/'))
        package['files'][key] = base64.b64encode(b'{}').decode()
        with self.assertRaises(ValueError):
            ark.verify(VENDOR,ark.encode(package))
        cfg = MagicMock(vendor_root=VENDOR)
        cfg.auth.persist.return_value = dict(ref=info['ark_ref'],head=info['recognized_head_ref'],
                                             sha256='0'*64,payload=base64.b64encode(blob).decode())
        with self.assertRaises(ValueError):
            Storage(cfg,TOKEN,MagicMock(operator=True)).ark('export',dict(ref=info['ark_ref']))
