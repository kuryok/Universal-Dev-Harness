"""Testes focados da fila limitada de jobs (202 Accepted) e feed de eventos (Change 9 T2, C9-02)."""
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.test_guided_ui import _http_req
from tests.test_web_api_hardening import _healthy_fake_probes
from udh.core.domain import CoreError
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.transitions import AuthorizationError, ConflictError, NotFoundError
from udh.core.trust_store import TrustStore, TrustStoreError
from udh.delivery import preview as preview_mod
from udh.delivery.preview import PreviewError
from udh.delivery.smoke import SmokeCheck
from udh.execution.handoff import HandoffError
from udh.execution.runtime import RuntimeIsolationError
from udh.web.jobs import (
    GENERIC_JOB_FAILURE_MESSAGE,
    JobCancelledError,
    JobManager,
    JobManagerClosedError,
    JobNotFoundError,
    JobQueueFullError,
    TERMINAL_JOB_STATES,
)
from udh.web.server import GuidedWebServer

WRONG_HYPHEN_UUID = '111111111111-1111-1111-1111111111111'  # 36 chars of [0-9a-f-]


def _wait_terminal_http(server: GuidedWebServer, hdr: dict, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    with server.job_manager._cond:
        def _done():
            rec = server.job_manager._jobs.get(job_id)
            return rec is not None and rec.status in TERMINAL_JOB_STATES

        if not server.job_manager._cond.wait_for(_done, timeout=max(0.1, deadline - time.monotonic())):
            raise AssertionError(f'Job {job_id} não atingiu estado terminal dentro de {timeout}s.')
    st, _, raw = _http_req(server.port, 'GET', f'/api/jobs/{job_id}', headers=hdr)
    assert st == 200, raw.decode()
    return json.loads(raw.decode())['job']


class JobManagerUnitTests(unittest.TestCase):
    def test_constructor_limits_and_request_id_fail_closed(self):
        for kwargs in (
            {'max_workers': True},
            {'max_workers': 0},
            {'max_workers': 9},
            {'max_queued': False},
            {'max_queued': 0},
            {'max_queued': 129},
            {'max_retained_jobs': 0},
            {'max_retained_jobs': 501},
            {'max_events': 15},
            {'max_events': 5001},
            {'redact_tokens': 'not-a-seq'},
            {'redact_tokens': [123]},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(CoreError):
                    JobManager(**kwargs)

        jm = JobManager(max_workers=1, max_queued=1, max_retained_jobs=1, max_events=16)
        try:
            for bad_req in ('', '   ', 'a' * 257, 'bad\nid', 'bad\rid', 'bad\x00id'):
                with self.subTest(bad_req=repr(bad_req)):
                    with self.assertRaises(CoreError):
                        jm.submit(
                            kind='DOCTOR_CONFORMANCE',
                            request_id=bad_req,
                            fingerprint_payload={'adapters': ['pi'], 'include_db': True},
                            task_fn=lambda _ev: {'ok': True},
                        )
            with self.assertRaises(CoreError):
                jm.shutdown(timeout=True)
            with self.assertRaises(CoreError):
                jm.shutdown(timeout=-1)
        finally:
            jm.shutdown()

    def test_bounded_concurrency_queue_full_and_replay_on_full_queue(self):
        jm = JobManager(max_workers=2, max_queued=1, max_retained_jobs=16, max_events=64)
        entered = threading.Event()
        release = threading.Event()
        counter_lock = threading.Lock()
        active = 0
        max_active_seen = 0
        started_count = 0

        def blocking_task(_cancel):
            nonlocal active, max_active_seen, started_count
            with counter_lock:
                active += 1
                started_count += 1
                if active > max_active_seen:
                    max_active_seen = active
                if started_count == 2:
                    entered.set()
            release.wait(timeout=5.0)
            with counter_lock:
                active -= 1
            return {'done': True}

        try:
            r1 = str(uuid4())
            r2 = str(uuid4())
            r3 = str(uuid4())
            r4 = str(uuid4())

            j1 = jm.submit(kind='VERIFY_RUN', request_id='q-1', run_id=r1, fingerprint_payload={'n': 1}, task_fn=blocking_task)
            j2 = jm.submit(kind='VERIFY_RUN', request_id='q-2', run_id=r2, fingerprint_payload={'n': 2}, task_fn=blocking_task)
            self.assertTrue(entered.wait(timeout=5.0))

            # Terceiro item ocupa o único slot da fila (max_workers=2 + max_queued=1 -> ativo = 3)
            j3 = jm.submit(kind='VERIFY_RUN', request_id='q-3', run_id=r3, fingerprint_payload={'n': 3}, task_fn=blocking_task)
            self.assertEqual(j3['status'], 'QUEUED')

            # Replay idêntico com fila cheia NÃO consome vaga e devolve o job existente
            replay = jm.submit(kind='VERIFY_RUN', request_id='q-1', run_id=r1, fingerprint_payload={'n': 1}, task_fn=blocking_task)
            self.assertEqual(replay['job_id'], j1['job_id'])

            # Mesmo request_id com payload divergente -> ConflictError (409)
            with self.assertRaises(ConflictError):
                jm.submit(kind='VERIFY_RUN', request_id='q-1', run_id=r1, fingerprint_payload={'n': 99}, task_fn=blocking_task)

            # Nova submissão distinta com fila cheia -> JobQueueFullError (503)
            with self.assertRaises(JobQueueFullError):
                jm.submit(kind='VERIFY_RUN', request_id='q-4', run_id=r4, fingerprint_payload={'n': 4}, task_fn=blocking_task)

            release.set()
            with jm._cond:
                self.assertTrue(
                    jm._cond.wait_for(lambda: jm._running == 0 and len(jm._queue) == 0, timeout=5.0)
                )
            self.assertLessEqual(max_active_seen, 2)
            self.assertEqual(jm.get_job(j2['job_id'])['status'], 'SUCCEEDED')
            self.assertEqual(jm.get_job(j3['job_id'])['status'], 'SUCCEEDED')
        finally:
            release.set()
            jm.shutdown()

    def test_fifo_terminal_eviction_preserves_active_jobs(self):
        jm = JobManager(max_workers=1, max_queued=4, max_retained_jobs=2, max_events=64)
        entered = threading.Event()
        release = threading.Event()
        try:
            t1 = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='t1', fingerprint_payload={'k': 1}, task_fn=lambda _ev: {'k': 1})
            t2 = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='t2', fingerprint_payload={'k': 2}, task_fn=lambda _ev: {'k': 2})
            t3 = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='t3', fingerprint_payload={'k': 3}, task_fn=lambda _ev: {'k': 3})
            with jm._cond:
                self.assertTrue(jm._cond.wait_for(lambda: jm._jobs[t3['job_id']].status == 'SUCCEEDED', timeout=5.0))

            # Retenção = 2 terminais: t1 despejado; t2 e t3 mantidos
            with self.assertRaises(JobNotFoundError):
                jm.get_job(t1['job_id'])
            self.assertEqual(jm.get_job(t2['job_id'])['status'], 'SUCCEEDED')
            self.assertEqual(jm.get_job(t3['job_id'])['status'], 'SUCCEEDED')

            def hold(_ev):
                entered.set()
                release.wait(timeout=5.0)
                return {'held': True}

            active_job = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='active', fingerprint_payload={'k': 'a'}, task_fn=hold)
            self.assertTrue(entered.wait(timeout=5.0))
            queued_job = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='queued', fingerprint_payload={'k': 'q'}, task_fn=lambda _ev: {'q': True})
            # Ativos jamais são despejados
            self.assertEqual(jm.get_job(active_job['job_id'])['status'], 'RUNNING')
            self.assertEqual(jm.get_job(queued_job['job_id'])['status'], 'QUEUED')
        finally:
            release.set()
            jm.shutdown()

    def test_error_classification_redaction_and_strict_json_result(self):
        secret = 'super-secret-ui-token-xyz'
        jm = JobManager(max_workers=1, max_queued=8, max_retained_jobs=16, max_events=64, redact_tokens=(secret,))
        try:
            cases = [
                ('e-prev', PreviewError(f'falha\npreview {secret}', reason_code='PREVIEW_BAD_UPSTREAM'), 'PREVIEW_BAD_UPSTREAM', 'POLICY_VIOLATION', None),
                ('e-nf', NotFoundError('run ausente'), 'RUN_NOT_FOUND', 'FUNCTIONAL_FAILURE', None),
                ('e-conf', ConflictError('revisao divergente'), 'STATE_CONFLICT', 'FUNCTIONAL_FAILURE', None),
                ('e-auth', AuthorizationError('negado'), 'AUTHORIZATION_DENIED', 'POLICY_VIOLATION', None),
                ('e-core', CoreError('contrato invalido'), 'CORE_CONTRACT_ERROR', 'FUNCTIONAL_FAILURE', None),
                ('e-ts', TrustStoreError('sha invalido'), 'CORE_CONTRACT_ERROR', 'FUNCTIONAL_FAILURE', None),
                ('e-rt', RuntimeIsolationError('podman falhou'), 'CORE_CONTRACT_ERROR', 'FUNCTIONAL_FAILURE', None),
                ('e-unexp', RuntimeError(f'Traceback secreto={secret}'), 'JOB_EXECUTION_ERROR', 'FUNCTIONAL_FAILURE', GENERIC_JOB_FAILURE_MESSAGE),
            ]
            job_ids = {}
            for req_id, exc, expected_code, expected_cat, fixed_msg in cases:
                def make_raiser(err):
                    def _fn(_ev):
                        raise err
                    return _fn
                job = jm.submit(
                    kind='DOCTOR_CONFORMANCE', request_id=req_id,
                    fingerprint_payload={'case': req_id}, task_fn=make_raiser(exc),
                )
                job_ids[req_id] = (job['job_id'], expected_code, expected_cat, fixed_msg)

            with jm._cond:
                self.assertTrue(jm._cond.wait_for(
                    lambda: all(jm._jobs[jid].status in TERMINAL_JOB_STATES for jid, *_ in job_ids.values()),
                    timeout=5.0,
                ))
            nan_job = jm.submit(
                kind='DOCTOR_CONFORMANCE', request_id='bad-nan',
                fingerprint_payload={'case': 'bad-nan'}, task_fn=lambda _ev: {'val': float('nan')},
            )
            non_dict = jm.submit(
                kind='DOCTOR_CONFORMANCE', request_id='non-dict',
                fingerprint_payload={'case': 'non-dict'}, task_fn=lambda _ev: ['not-a-dict'],  # type: ignore[return-value]
            )
            with jm._cond:
                self.assertTrue(
                    jm._cond.wait_for(lambda: jm._jobs[non_dict['job_id']].status in TERMINAL_JOB_STATES, timeout=5.0)
                )

            for req_id, (jid, expected_code, expected_cat, fixed_msg) in job_ids.items():
                got = jm.get_job(jid)
                self.assertEqual(got['status'], 'FAILED', req_id)
                self.assertEqual(got['error']['reason_code'], expected_code)
                self.assertEqual(got['error']['explanation']['category'], expected_cat)
                self.assertNotIn(secret, json.dumps(got))
                self.assertNotIn('\n', got['error']['error'])
                if fixed_msg is not None:
                    self.assertEqual(got['error']['error'], fixed_msg)

            for jid in (nan_job['job_id'], non_dict['job_id']):
                got = jm.get_job(jid)
                self.assertEqual(got['status'], 'FAILED')
                self.assertEqual(got['error']['reason_code'], 'JOB_EXECUTION_ERROR')

            events = jm.list_events(since_seq=0, limit=100)['events']
            serialized_events = json.dumps(events)
            self.assertNotIn(secret, serialized_events)
            self.assertNotIn('Traceback', serialized_events)
        finally:
            jm.shutdown()

    def test_handoff_error_classification_busy_and_redacted_messages(self):
        secret = 'super-secret-handoff-token-987'
        private_path = '/tmp/udh-host-secret-git-dir'
        jm = JobManager(max_workers=1, max_queued=16, max_retained_jobs=32, max_events=64, redact_tokens=(secret,))
        try:
            def raise_busy(_ev):
                try:
                    raise BlockingIOError(11, 'Resource temporarily unavailable')
                except BlockingIOError as err:
                    raise HandoffError(f'lock ocupado em {private_path} {secret}') from err

            def raise_known(_ev):
                raise HandoffError(
                    f'falha git stderr em {private_path} {secret}',
                    reason_code='HANDOFF_EVIDENCE_MISMATCH',
                )

            jobs = [
                (
                    jm.submit(
                        kind='PLAN_RUN_NEXT', request_id='h-busy',
                        fingerprint_payload={'case': 'busy'}, task_fn=raise_busy,
                    )['job_id'],
                    'WORKSPACE_BUSY',
                ),
                (
                    jm.submit(
                        kind='PLAN_RUN_NEXT', request_id='h-known',
                        fingerprint_payload={'case': 'known'}, task_fn=raise_known,
                    )['job_id'],
                    'HANDOFF_EVIDENCE_MISMATCH',
                ),
            ]
            for idx, bad_code in enumerate(('invalid code', 'lower', '', '1ABC', 'A' * 97, None)):
                def make_bad(code):
                    def _fn(_ev):
                        raise HandoffError(f'stderr em {private_path} {secret}', reason_code=code)
                    return _fn

                jobs.append((
                    jm.submit(
                        kind='DOCTOR_CONFORMANCE', request_id=f'h-bad-{idx}',
                        fingerprint_payload={'case': f'bad-{idx}'}, task_fn=make_bad(bad_code),
                    )['job_id'],
                    'HANDOFF_INTEGRITY_VIOLATION',
                ))

            with jm._cond:
                self.assertTrue(jm._cond.wait_for(
                    lambda: all(jm._jobs[jid].status in TERMINAL_JOB_STATES for jid, _ in jobs),
                    timeout=5.0,
                ))

            for jid, expected_code in jobs:
                got = jm.get_job(jid)
                self.assertEqual(got['status'], 'FAILED')
                self.assertEqual(got['error']['reason_code'], expected_code)
                self.assertEqual(got['error']['explanation']['category'], 'FUNCTIONAL_FAILURE')
                serialized = json.dumps(got)
                self.assertNotIn(private_path, serialized)
                self.assertNotIn(secret, serialized)
                self.assertNotIn('stderr', serialized)

            serialized_events = json.dumps(jm.list_events(since_seq=0, limit=100)['events'])
            self.assertNotIn(private_path, serialized_events)
            self.assertNotIn(secret, serialized_events)
        finally:
            jm.shutdown()

    def test_cancellation_modes_and_events_truncation(self):
        jm = JobManager(max_workers=1, max_queued=8, max_retained_jobs=32, max_events=16)
        started = threading.Event()
        proceed = threading.Event()
        ran_queued = False
        try:
            def slow_fail(_ev):
                started.set()
                proceed.wait(timeout=5.0)
                raise RuntimeError('falhou mesmo apos cancel_requested')

            j_running = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='run-fail-after-cancel', fingerprint_payload={'n': 1}, task_fn=slow_fail)
            self.assertTrue(started.wait(timeout=5.0))

            def should_not_run(_ev):
                nonlocal ran_queued
                ran_queued = True
                return {'ok': True}

            j_queued = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='queued-cancel', fingerprint_payload={'n': 2}, task_fn=should_not_run)
            cancelled_q = jm.cancel_job(j_queued['job_id'])
            self.assertEqual(cancelled_q['status'], 'CANCELLED')
            self.assertTrue(cancelled_q['cancel_requested'])

            # Cancelamento repetido em RUNNING é idempotente sem duplicar JOB_CANCEL_REQUESTED
            c1 = jm.cancel_job(j_running['job_id'])
            c2 = jm.cancel_job(j_running['job_id'])
            self.assertEqual(c1['status'], 'RUNNING')
            self.assertTrue(c1['cancel_requested'])
            self.assertTrue(c2['cancel_requested'])
            proceed.set()

            with jm._cond:
                self.assertTrue(
                    jm._cond.wait_for(lambda: jm._jobs[j_running['job_id']].status in TERMINAL_JOB_STATES, timeout=5.0)
                )
            self.assertFalse(ran_queued)
            got_fail = jm.get_job(j_running['job_id'])
            self.assertEqual(got_fail['status'], 'FAILED')
            self.assertTrue(got_fail['cancel_requested'])
            self.assertEqual(got_fail['error']['reason_code'], 'JOB_EXECUTION_ERROR')

            # JobCancelledError levantado cooperativamente transiciona a CANCELLED
            s_coop = threading.Event()
            def coop_task(ev):
                s_coop.set()
                ev.wait(timeout=5.0)
                raise JobCancelledError('cancelado cooperativamente')
            j_coop = jm.submit(kind='DOCTOR_CONFORMANCE', request_id='coop', fingerprint_payload={'n': 3}, task_fn=coop_task)
            self.assertTrue(s_coop.wait(timeout=5.0))
            jm.cancel_job(j_coop['job_id'])
            with jm._cond:
                self.assertTrue(
                    jm._cond.wait_for(lambda: jm._jobs[j_coop['job_id']].status == 'CANCELLED', timeout=5.0)
                )

            # Encher mais de max_events=16 para testar oldest_seq e truncated exato
            for i in range(12):
                j = jm.submit(kind='DOCTOR_CONFORMANCE', request_id=f'ev-{i}', fingerprint_payload={'ev': i}, task_fn=lambda _ev: {'i': True})
                with jm._cond:
                    self.assertTrue(jm._cond.wait_for(lambda jid=j['job_id']: jm._jobs[jid].status == 'SUCCEEDED', timeout=5.0))

            full = jm.list_events(since_seq=0, limit=50)
            self.assertEqual(len(full['events']), 16)
            oldest = full['oldest_seq']
            self.assertGreater(oldest, 1)
            self.assertTrue(full['truncated'])

            exact_prev = jm.list_events(since_seq=oldest - 1, limit=50)
            self.assertFalse(exact_prev['truncated'])
            self.assertEqual(len(exact_prev['events']), 16)
            self.assertEqual(exact_prev['events'][0]['seq'], oldest)

            paged = jm.list_events(since_seq=oldest - 1, limit=5)
            self.assertTrue(paged['has_more'])
            self.assertEqual(len(paged['events']), 5)
        finally:
            proceed.set()
            jm.shutdown()


class WebJobsHTTPAndSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='udh-c9-t2-')
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'state.db'
        self.trust = TrustStore(self.root / 'trust_store')
        self.core = CoreService(SQLiteStore(self.db_path))
        self.core.initialize(schema_version=13)

        at_src = self.root / 'at_src'
        at_src.mkdir()
        (at_src / 'test_ok.py').write_text(
            'import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n',
            encoding='utf-8',
        )
        self.at_version = self.trust.seal_at_suite(at_src)['at_version']

        self.app_src = self.root / 'app_src'
        self.app_src.mkdir()
        (self.app_src / 'udh_app.json').write_text(
            json.dumps({'schema_version': 1, 'app_type': 'web', 'entrypoint': 'app.py', 'ready_path': '/'}),
            encoding='utf-8',
        )
        (self.app_src / 'app.py').write_text('print("ok")\n', encoding='utf-8')

        self.token = 'c9-t2-token-0123456789abcdef'
        self.server = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            session_token=self.token,
            default_at_version=self.at_version,
            trusted_smoke_checks=(SmokeCheck(name='home', method='GET', path='/', expected_status=200),),
            doctor_env_probes=_healthy_fake_probes(),
            require_isolated_netns=False,
            job_max_workers=2,
            job_max_queued=4,
            job_max_retained=32,
            job_max_events=200,
        )
        self.server.start()
        self.hdr = {
            'X-UDH-Token': self.token,
            'Origin': f'http://127.0.0.1:{self.server.port}',
            'Sec-Fetch-Site': 'same-origin',
        }

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def _create_in_progress_promoted_run(self, suffix: str) -> tuple[str, str]:
        run = self.core.create('spec-t2', '1.0', f'create-{suffix}')
        self.core.start(run.run_id, 0, f'start-{suffix}')
        promo = self.core.promote_run_artifact(
            run.run_id, f'promo-{suffix}', self.app_src, trust_store=self.trust,
        )
        return run.run_id, promo['artifact_manifest']['artifact_digest']

    def test_doctor_conformance_async_and_validation(self):
        st, _, raw = _http_req(
            self.server.port, 'POST', '/api/doctor/conformance', headers=self.hdr,
            body=json.dumps({'request_id': 'doc-all'}).encode(),
        )
        self.assertEqual(st, 202, raw.decode())
        job = json.loads(raw.decode())['job']
        self.assertEqual(job['kind'], 'DOCTOR_CONFORMANCE')
        self.assertIsNone(job['run_id'])

        done = _wait_terminal_http(self.server, self.hdr, job['job_id'])
        self.assertEqual(done['status'], 'SUCCEEDED')
        self.assertIn('raw', done['result'])
        self.assertIn('health', done['result'])

        # Cross-endpoint idempotência: POST /api/jobs com DOCTOR_CONFORMANCE + defaults == adapter='all'
        st_rep, _, raw_rep = _http_req(
            self.server.port, 'POST', '/api/jobs', headers=self.hdr,
            body=json.dumps({'kind': 'DOCTOR_CONFORMANCE', 'request_id': 'doc-all', 'payload': {}}).encode(),
        )
        self.assertEqual(st_rep, 202, raw_rep.decode())
        self.assertEqual(json.loads(raw_rep.decode())['job']['job_id'], job['job_id'])

        for adapter in ('pi', 'opencode'):
            st_a, _, raw_a = _http_req(
                self.server.port, 'POST', '/api/doctor/conformance', headers=self.hdr,
                body=json.dumps({'request_id': f'doc-{adapter}', 'adapter': adapter, 'include_db': False}).encode(),
            )
            self.assertEqual(st_a, 202)
            done_a = _wait_terminal_http(self.server, self.hdr, json.loads(raw_a.decode())['job']['job_id'])
            self.assertEqual(done_a['status'], 'SUCCEEDED')

        for bad_body in (
            {},
            {'request_id': 'x', 'adapter': 'codex'},
            {'request_id': 'x', 'include_db': 'true'},
            {'request_id': 'x', 'extra': 1},
        ):
            st_bad, _, _ = _http_req(
                self.server.port, 'POST', '/api/doctor/conformance', headers=self.hdr,
                body=json.dumps(bad_body).encode(),
            )
            self.assertEqual(st_bad, 400, bad_body)

    def test_verify_smoke_preview_retrocompat_and_async_opt_in(self):
        run_id, digest = self._create_in_progress_promoted_run('retro')

        def fake_verify_run(rid, *, request_id, artifact_digest, at_version, use_artifact_image=True):
            return self.server.executor._persist_report({
                'schema_version': 1, 'run_id': rid, 'request_id': request_id,
                'kind': 'AT_RESULT', 'verdict': 'PASS',
                'artifact_digest': artifact_digest, 'at_version': at_version, 'commit_sha': None,
            })

        def fake_run_smoke(rid, *, request_id, artifact_digest, smoke_checks):
            return self.server.smoke_runner._persist_report({
                'schema_version': 1, 'run_id': rid, 'request_id': request_id,
                'kind': 'SMOKE_RESULT', 'verdict': 'PASS',
                'artifact_digest': artifact_digest,
                'environment_verified': 'linux-x86_64-podman-rootless-offline',
                'restart_verified': True, 'commit_sha': None,
            })

        class FakeProc:
            def stop(self):
                return True

        with (
            patch.object(self.server.executor, 'verify_run', side_effect=fake_verify_run),
            patch.object(self.server.smoke_runner, 'run_smoke', side_effect=fake_run_smoke),
            patch.object(self.server.preview_manager.runtime_manager, 'start_artifact_preview', return_value=FakeProc()),
            patch.object(preview_mod, 'uds_http_request', return_value=SimpleNamespace(status=200, reason='OK', headers=[], body=b'ok')),
        ):
            # Modo síncrono preservado quando "async" omitido ou False (inclusive preview sem request_id)
            st_vs, _, b_vs = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/verify', headers=self.hdr,
                body=json.dumps({'request_id': 'sync-ver'}).encode(),
            )
            self.assertEqual(st_vs, 200, b_vs.decode())
            self.assertIn('evidence', json.loads(b_vs.decode()))

            st_ss, _, _ = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/smoke', headers=self.hdr,
                body=json.dumps({'request_id': 'sync-smk', 'async': False}).encode(),
            )
            self.assertEqual(st_ss, 200)

            st_ps, _, b_ps = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/preview/start', headers=self.hdr,
                body=json.dumps({'embed_mode': 'tab'}).encode(),
            )
            self.assertEqual(st_ps, 200)
            sync_pid = json.loads(b_ps.decode())['preview_id']
            _http_req(self.server.port, 'POST', f'/api/previews/{sync_pid}/stop', headers=self.hdr, body=b'{}')

            # async não booleano e preview async sem request_id -> 400
            for bad_async in (None, 1, 'true'):
                st_ba, _, _ = _http_req(
                    self.server.port, 'POST', f'/api/runs/{run_id}/verify', headers=self.hdr,
                    body=json.dumps({'request_id': 'bad-flag', 'async': bad_async}).encode(),
                )
                self.assertEqual(st_ba, 400)
            st_no_req, _, _ = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/preview/start', headers=self.hdr,
                body=json.dumps({'async': True, 'embed_mode': 'tab'}).encode(),
            )
            self.assertEqual(st_no_req, 400)

            # Opt-in "async": true -> 202 Accepted + conclusão + cross-idempotência com POST /api/jobs
            st_va, _, b_va = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/verify', headers=self.hdr,
                body=json.dumps({'request_id': 'async-ver', 'async': True}).encode(),
            )
            self.assertEqual(st_va, 202, b_va.decode())
            v_job = json.loads(b_va.decode())['job']
            st_va_dup, _, b_va_dup = _http_req(
                self.server.port, 'POST', '/api/jobs', headers=self.hdr,
                body=json.dumps({'kind': 'VERIFY_RUN', 'request_id': 'async-ver', 'run_id': run_id}).encode(),
            )
            self.assertEqual(st_va_dup, 202)
            self.assertEqual(json.loads(b_va_dup.decode())['job']['job_id'], v_job['job_id'])
            self.assertEqual(_wait_terminal_http(self.server, self.hdr, v_job['job_id'])['status'], 'SUCCEEDED')

            st_sa, _, b_sa = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/smoke', headers=self.hdr,
                body=json.dumps({'request_id': 'async-smk', 'async': True}).encode(),
            )
            self.assertEqual(st_sa, 202)
            self.assertEqual(
                _wait_terminal_http(self.server, self.hdr, json.loads(b_sa.decode())['job']['job_id'])['status'],
                'SUCCEEDED',
            )

            st_pa, _, b_pa = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/preview/start', headers=self.hdr,
                body=json.dumps({'request_id': 'async-prv', 'async': True, 'artifact_digest': digest}).encode(),
            )
            self.assertEqual(st_pa, 202)
            done_p = _wait_terminal_http(self.server, self.hdr, json.loads(b_pa.decode())['job']['job_id'])
            self.assertEqual(done_p['status'], 'SUCCEEDED')
            self.assertIn('launch_url', done_p['result'])
            self.assertTrue(done_p['result']['launch_url'].startswith(f"http://{done_p['result']['hostname']}:{self.server.port}/"))

    def test_preview_start_cancel_mid_flight_triggers_rollback_no_leak(self):
        run_id, _ = self._create_in_progress_promoted_run('prev-cancel')
        started = threading.Event()
        release = threading.Event()

        class FakeProc:
            def __init__(self):
                self.stopped = False
            def stop(self):
                self.stopped = True
                return True

        fake_proc = FakeProc()

        def slow_preview(*_args, **_kwargs):
            started.set()
            release.wait(timeout=5.0)
            return fake_proc

        with (
            patch.object(self.server.preview_manager.runtime_manager, 'start_artifact_preview', side_effect=slow_preview),
            patch.object(preview_mod, 'uds_http_request', return_value=SimpleNamespace(status=200, reason='OK', headers=[], body=b'ok')),
        ):
            st, _, raw = _http_req(
                self.server.port, 'POST', '/api/jobs', headers=self.hdr,
                body=json.dumps({
                    'kind': 'PREVIEW_START', 'request_id': 'prv-abort', 'run_id': run_id,
                    'payload': {'embed_mode': 'tab'},
                }).encode(),
            )
            self.assertEqual(st, 202, raw.decode())
            job_id = json.loads(raw.decode())['job']['job_id']
            self.assertTrue(started.wait(timeout=5.0))

            st_c, _, raw_c = _http_req(
                self.server.port, 'POST', f'/api/jobs/{job_id}/cancel', headers=self.hdr, body=b'{}',
            )
            self.assertEqual(st_c, 200, raw_c.decode())
            self.assertTrue(json.loads(raw_c.decode())['job']['cancel_requested'])
            release.set()

            done = _wait_terminal_http(self.server, self.hdr, job_id)
            self.assertEqual(done['status'], 'CANCELLED')
            self.assertIsNone(done['result'])
            self.assertTrue(fake_proc.stopped)
            self.assertEqual(self.server.preview_manager.list_sessions_for_run(run_id), [])

        # Cancelar job já terminal -> 409 STATE_CONFLICT
        st_again, _, raw_again = _http_req(
            self.server.port, 'POST', f'/api/jobs/{job_id}/cancel', headers=self.hdr, body=b'',
        )
        self.assertEqual(st_again, 409)
        self.assertEqual(json.loads(raw_again.decode())['reason_code'], 'STATE_CONFLICT')

    def test_verify_cancel_after_completion_preserves_succeeded_and_cleanup_failure(self):
        run_id, _ = self._create_in_progress_promoted_run('ver-cancel')
        started = threading.Event()
        release = threading.Event()

        def slow_verify(rid, *, request_id, artifact_digest, at_version, use_artifact_image=True):
            started.set()
            release.wait(timeout=5.0)
            return self.server.executor._persist_report({
                'schema_version': 1, 'run_id': rid, 'request_id': request_id,
                'kind': 'AT_RESULT', 'verdict': 'PASS',
                'artifact_digest': artifact_digest, 'at_version': at_version, 'commit_sha': None,
            })

        with patch.object(self.server.executor, 'verify_run', side_effect=slow_verify):
            st, _, raw = _http_req(
                self.server.port, 'POST', f'/api/runs/{run_id}/verify', headers=self.hdr,
                body=json.dumps({'request_id': 'ver-race', 'async': True}).encode(),
            )
            self.assertEqual(st, 202)
            job_id = json.loads(raw.decode())['job']['job_id']
            self.assertTrue(started.wait(timeout=5.0))
            _http_req(self.server.port, 'POST', f'/api/jobs/{job_id}/cancel', headers=self.hdr, body=b'{}')
            release.set()
            done = _wait_terminal_http(self.server, self.hdr, job_id)
            self.assertEqual(done['status'], 'SUCCEEDED')
            self.assertTrue(done['cancel_requested'])
            self.assertIsNotNone(done['result'])

        # Testar falha no rollback de preview -> FAILED (JOB_CANCEL_CLEANUP_FAILED)
        jm = JobManager(max_workers=1, max_queued=2)
        s_cl = threading.Event()
        r_cl = threading.Event()
        try:
            def run_prv(_ev):
                s_cl.set()
                r_cl.wait(timeout=5.0)
                return {'preview_id': '0' * 24}

            def bad_cleanup(_res):
                raise RuntimeError('cleanup boom')

            j = jm.submit(
                kind='PREVIEW_START', request_id='bad-clean', run_id=run_id,
                fingerprint_payload={'n': 1}, task_fn=run_prv, on_cancel_cleanup=bad_cleanup,
            )
            self.assertTrue(s_cl.wait(timeout=5.0))
            jm.cancel_job(j['job_id'])
            r_cl.set()
            with jm._cond:
                self.assertTrue(jm._cond.wait_for(lambda: jm._jobs[j['job_id']].status in TERMINAL_JOB_STATES, timeout=5.0))
            got = jm.get_job(j['job_id'])
            self.assertEqual(got['status'], 'FAILED')
            self.assertEqual(got['error']['reason_code'], 'JOB_CANCEL_CLEANUP_FAILED')
        finally:
            r_cl.set()
            jm.shutdown()

    def test_http_routes_queries_errors_b17_and_shutdown_503(self):
        run_id, _ = self._create_in_progress_promoted_run('queries')

        for idx in range(3):
            st, _, raw = _http_req(
                self.server.port, 'POST', '/api/doctor/conformance', headers=self.hdr,
                body=json.dumps({'request_id': f'list-{idx}'}).encode(),
            )
            self.assertEqual(st, 202)
            _wait_terminal_http(self.server, self.hdr, json.loads(raw.decode())['job']['job_id'])

        st_l, _, b_l = _http_req(
            self.server.port, 'GET', '/api/jobs?kind=DOCTOR_CONFORMANCE&status=SUCCEEDED&limit=2&offset=0', headers=self.hdr,
        )
        self.assertEqual(st_l, 200)
        page = json.loads(b_l.decode())
        self.assertEqual(len(page['jobs']), 2)
        self.assertEqual(page['total'], 3)
        self.assertTrue(page['has_more'])
        # Ordem created_seq DESC
        self.assertEqual(page['jobs'][0]['request_id'], 'list-2')

        # Erros de /api/jobs, /api/jobs/{id}, /api/jobs/{id}/cancel, /api/events
        self.assertEqual(_http_req(self.server.port, 'GET', f'/api/jobs/{uuid4()}', headers=self.hdr)[0], 404)
        self.assertEqual(_http_req(self.server.port, 'GET', f'/api/jobs/{WRONG_HYPHEN_UUID}', headers=self.hdr)[0], 400)
        self.assertEqual(_http_req(self.server.port, 'GET', '/api/jobs/not-a-uuid', headers=self.hdr)[0], 404)
        self.assertEqual(_http_req(self.server.port, 'POST', f'/api/jobs/{uuid4()}/cancel', headers=self.hdr, body=b'{"x":1}')[0], 400)
        self.assertEqual(_http_req(self.server.port, 'POST', f'/api/jobs/{uuid4()}/cancel', headers=self.hdr, body=b'{}')[0], 404)

        for bad_q in (
            '/api/jobs?unknown=1',
            '/api/jobs?status=UNKNOWN',
            '/api/jobs?kind=OTHER',
            '/api/jobs?run_id=not-uuid',
            '/api/jobs?limit=0',
            '/api/jobs?limit=201',
            '/api/jobs?limit=' + '9' * 4,
            '/api/jobs?offset=-1',
            '/api/jobs?offset=9223372036854775808',
            '/api/events?since_seq=-1',
            '/api/events?since_seq=' + '9' * 20,
            '/api/events?since_seq=9223372036854775808',
            '/api/events?limit=0',
            '/api/events?limit=501',
            '/api/events?limit=' + '9' * 4,
            '/api/events?foo=bar',
        ):
            st_q, _, raw_q = _http_req(self.server.port, 'GET', bad_q, headers=self.hdr)
            self.assertEqual(st_q, 400, bad_q)
            self.assertEqual(json.loads(raw_q.decode())['reason_code'], 'INVALID_QUERY', bad_q)

        # POST /api/jobs validações de payload fechado e run_id
        for bad_create in (
            {'kind': 'DOCTOR_CONFORMANCE', 'request_id': 'x', 'run_id': run_id},
            {'kind': 'DOCTOR_CONFORMANCE', 'request_id': 'x', 'payload': None},
            {'kind': 'DOCTOR_CONFORMANCE', 'request_id': 'x', 'payload': []},
            {'kind': 'DOCTOR_CONFORMANCE', 'request_id': 'x', 'payload': {'adapter': 'all', 'unknown': 1}},
            {'kind': 'VERIFY_RUN', 'request_id': 'x', 'run_id': run_id, 'payload': {'async': True}},
            {'kind': 'VERIFY_RUN', 'request_id': 'x', 'run_id': run_id, 'payload': {'request_id': 'dup'}},
            {'kind': 'SMOKE_RUN', 'request_id': 'x'},
            {'kind': 'INVALID_KIND', 'request_id': 'x'},
        ):
            st_c, _, _ = _http_req(
                self.server.port, 'POST', '/api/jobs', headers=self.hdr,
                body=json.dumps(bad_create).encode(),
            )
            self.assertEqual(st_c, 400, bad_create)

        # Segurança B1.7 e métodos nas novas rotas
        for method, path in (
            ('POST', '/api/doctor/conformance'),
            ('GET', '/api/jobs'),
            ('POST', '/api/jobs'),
            ('GET', f'/api/jobs/{uuid4()}'),
            ('POST', f'/api/jobs/{uuid4()}/cancel'),
            ('GET', '/api/events'),
        ):
            self.assertEqual(_http_req(self.server.port, method, path)[0], 401, f'{method} {path}')
            self.assertEqual(
                _http_req(self.server.port, method, path, headers={'X-UDH-Token': 'wrong-token-0123456'})[0],
                403, f'{method} {path}',
            )
            self.assertEqual(
                _http_req(
                    self.server.port, method, path,
                    headers={'X-UDH-Token': self.token, 'Origin': 'http://evil.example'},
                )[0],
                403, f'{method} {path}',
            )
            self.assertEqual(
                _http_req(
                    self.server.port, method, path, host='evil.example:9999', headers=self.hdr,
                )[0],
                421, f'{method} {path}',
            )

        self.assertEqual(_http_req(self.server.port, 'GET', '/api/doctor/conformance', headers=self.hdr)[0], 405)
        self.assertEqual(_http_req(self.server.port, 'DELETE', '/api/jobs', headers=self.hdr)[0], 405)
        self.assertEqual(_http_req(self.server.port, 'POST', f'/api/jobs/{uuid4()}', headers=self.hdr, body=b'{}')[0], 405)
        self.assertEqual(_http_req(self.server.port, 'GET', f'/api/jobs/{uuid4()}/cancel', headers=self.hdr)[0], 405)
        self.assertEqual(_http_req(self.server.port, 'POST', '/api/events', headers=self.hdr, body=b'{}')[0], 405)

        # JSON com chave duplicada -> 400 INVALID_JSON
        st_dup, _, raw_dup = _http_req(
            self.server.port, 'POST', '/api/doctor/conformance', headers=self.hdr,
            body=b'{"request_id":"a","request_id":"b"}',
        )
        self.assertEqual(st_dup, 400)
        self.assertEqual(json.loads(raw_dup.decode())['reason_code'], 'INVALID_JSON')

        # Shutdown fecha submissões com 503 JOB_MANAGER_STOPPING
        self.server.job_manager.shutdown()
        st_sd, _, raw_sd = _http_req(
            self.server.port, 'POST', '/api/doctor/conformance', headers=self.hdr,
            body=json.dumps({'request_id': 'after-stop'}).encode(),
        )
        self.assertEqual(st_sd, 503)
        self.assertEqual(json.loads(raw_sd.decode())['reason_code'], 'JOB_MANAGER_STOPPING')
        with self.assertRaises(JobManagerClosedError):
            self.server.job_manager.submit(
                kind='DOCTOR_CONFORMANCE', request_id='direct-after-stop',
                fingerprint_payload={'x': 1}, task_fn=lambda _ev: {},
            )

    def test_server_stop_cleanly_shuts_down_active_queued_jobs_and_previews(self):
        run_id, digest = self._create_in_progress_promoted_run('srv-stop')
        srv = GuidedWebServer(
            core_service=self.core,
            trust_store=self.trust,
            session_token='c9-stop-token-0123456789abcdef',
            default_at_version=self.at_version,
            trusted_smoke_checks=(SmokeCheck(name='home', method='GET', path='/', expected_status=200),),
            doctor_env_probes=_healthy_fake_probes(),
            require_isolated_netns=False,
            job_max_workers=1,
            job_max_queued=4,
        )
        srv.start()
        hdr = {
            'X-UDH-Token': 'c9-stop-token-0123456789abcdef',
            'Origin': f'http://127.0.0.1:{srv.port}',
            'Sec-Fetch-Site': 'same-origin',
        }
        entered = threading.Event()

        class FakeProc:
            def __init__(self):
                self.stopped = False
            def stop(self):
                self.stopped = True
                return True

        fake_proc = FakeProc()
        try:
            with (
                patch.object(srv.preview_manager.runtime_manager, 'start_artifact_preview', return_value=fake_proc),
                patch.object(preview_mod, 'uds_http_request', return_value=SimpleNamespace(status=200, reason='OK', headers=[], body=b'ok')),
            ):
                st_p, _, _ = _http_req(
                    srv.port, 'POST', f'/api/runs/{run_id}/preview/start', headers=hdr,
                    body=json.dumps({'embed_mode': 'tab', 'artifact_digest': digest}).encode(),
                )
                self.assertEqual(st_p, 200)

            def blocking_worker(cancel_ev):
                entered.set()
                cancel_ev.wait(timeout=5.0)
                raise JobCancelledError('server stopping')

            j_run = srv.job_manager.submit(
                kind='DOCTOR_CONFORMANCE', request_id='stop-run',
                fingerprint_payload={'n': 1}, task_fn=blocking_worker,
            )
            self.assertTrue(entered.wait(timeout=5.0))

            st_q, _, raw_q = _http_req(
                srv.port, 'POST', '/api/doctor/conformance', headers=hdr,
                body=json.dumps({'request_id': 'stop-queued'}).encode(),
            )
            self.assertEqual(st_q, 202)
            j_queued = json.loads(raw_q.decode())['job']

            srv.stop()
            self.assertTrue(srv.job_manager.closed)
            self.assertTrue(fake_proc.stopped)
            self.assertEqual(srv.preview_manager.list_sessions_for_run(run_id), [])
            self.assertEqual(srv.job_manager.get_job(j_run['job_id'])['status'], 'CANCELLED')
            self.assertEqual(srv.job_manager.get_job(j_queued['job_id'])['status'], 'CANCELLED')
        finally:
            srv.stop()


class DependencyJobErrorTests(unittest.TestCase):
    def test_dependency_jobs_preserve_safe_codes_and_hide_untrusted_exception_text(self):
        from udh.dependencies.package_store import DependencyWorkflowError
        from udh.dependencies.dependency_policy import DependencyPolicyError
        from udh.dependencies.package_mediator import PackageMediatorError
        from udh.dependencies.provision import ProvisionError
        cases = (
            (DependencyWorkflowError('RUN_DEPENDENCY_BUSY'), 'RUN_DEPENDENCY_BUSY'),
            (DependencyPolicyError('texto privado /home/operador/segredo',
                                   reason_code='BEGINNER_MODE_SCRIPT_EXCEPTION_FORBIDDEN'),
             'BEGINNER_MODE_SCRIPT_EXCEPTION_FORBIDDEN'),
            (PackageMediatorError(504, 'UPSTREAM_TIMEOUT'), 'UPSTREAM_TIMEOUT'),
            (ProvisionError('NO_SUPPORTED_PACKAGE_SOLUTION'), 'NO_SUPPORTED_PACKAGE_SOLUTION'),
            (RuntimeIsolationError('/home/operador/segredo'), 'DEPENDENCY_RUNTIME_UNAVAILABLE'),
            (DependencyWorkflowError('/home/operador/segredo'), 'DEPENDENCY_OPERATION_FAILED'),
            (RuntimeError('/home/operador/segredo'), 'DEPENDENCY_OPERATION_FAILED'),
        )
        for index, (exception, expected) in enumerate(cases):
            with self.subTest(expected=expected):
                manager = JobManager()
                self.addCleanup(manager.shutdown)

                def fail(cancel, exception=exception):
                    raise exception

                job = manager.submit(kind='DEPENDENCY_BUILD', run_id=str(uuid4()), request_id=f'error-{index}',
                                     fingerprint_payload={}, task_fn=fail)
                with manager._cond:
                    self.assertTrue(manager._cond.wait_for(
                        lambda: manager.get_job(job['job_id'])['status'] == 'FAILED', timeout=5))
                result = manager.get_job(job['job_id'])
                self.assertEqual(result['error']['reason_code'], expected)
                if isinstance(exception, ProvisionError):
                    self.assertEqual(result['error']['explanation'], dict(exception.explanation))
                self.assertNotIn('/home/operador/segredo', json.dumps(result))
                self.assertFalse(result['error']['explanation']['allows_bypass'])


if __name__ == '__main__':
    unittest.main()
