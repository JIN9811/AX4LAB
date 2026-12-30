import contextlib
import http.client
import io
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from rebot_tasks import cli
from rebot_tasks.client import ConnectorClient
from rebot_tasks.runs import RunController
from rebot_tasks.server import make_server
from rebot_tasks.store import TaskStore
from test_model import task
from test_runs import Runtime


class TaskLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.tmp.name))
        self.store.save('demo', task(), None)
        self.runtime = Runtime()
        self.runs = RunController(self.store, self.runtime)
        self.server = make_server(('127.0.0.1', 0), self.store, self.runs, self.runtime, Path(self.tmp.name))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.base_url = 'http://127.0.0.1:' + str(self.port)
        self.token = self.req('GET', '/api/session')[1]['token']

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def req(self, method, path, data=None):
        headers = {'X-Rebot-Token': self.token} if hasattr(self, 'token') else {}
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        connection.request(method, path, json.dumps(data) if data is not None else None, headers)
        response = connection.getresponse()
        payload = json.loads(response.read())
        connection.close()
        return response.status, payload

    def test_old_files_read_as_active_without_rewriting_them(self):
        path = self.store.tasks / 'demo.json'
        legacy = json.loads(path.read_text())
        legacy.pop('archived_at', None)
        path.write_text(json.dumps(legacy))
        before = path.read_bytes()
        code, saved = self.req('GET', '/api/tasks/demo')
        self.assertEqual(code, 200)
        self.assertIn('archived_at', saved)
        self.assertIsNone(saved['archived_at'])
        self.assertEqual(self.req('GET', '/api/tasks')[1]['tasks'][0]['archived_at'], None)
        self.assertEqual(path.read_bytes(), before)

    def test_projects_share_the_task_catalog_without_editing_execution_files(self):
        def edit(revision, action, **changes):
            return self.req('POST', '/api/tasks/projects', dict(revision=revision, action=action, **changes))
        def projects():
            return self.req('GET', '/api/tasks?archived=all')[1]['projects']
        path = self.store.tasks / 'demo.json'
        original = path.read_bytes()
        self.assertEqual(projects()['revision'], 0)
        code, created = edit(0, 'create', name='  XYZ  ', task_ids=['demo'])
        self.assertEqual(code, 200)
        folder = created['folders'][0]['id']
        self.assertEqual(created['folders'][0]['name'], 'XYZ')
        self.assertEqual(created['assignments'], {'demo': folder})
        self.assertEqual(edit(0, 'delete', project_id=folder)[0], 409)
        self.assertEqual(edit(1, 'create', name='xyz')[0], 400)
        self.assertEqual(edit(1, 'move', project_id=None, task_ids=['demo', 'missing'])[0], 404)
        self.assertEqual(projects(), created)
        self.assertEqual(edit(1, 'rename', project_id=folder, name='Compression')[0], 200)
        self.assertEqual(edit(2, 'move', project_id=None, task_ids=['demo'])[1]['assignments'], {})
        second = dict(task(), id='second')
        self.assertEqual(self.req('PUT', '/api/tasks/second', dict(task=second, revision=None, project_id=folder))[0], 200)
        self.assertEqual(projects()['assignments'], {'second': folder})
        self.assertEqual(edit(4, 'move', project_id=folder, task_ids=['demo', 'second'])[0], 200)
        self.assertEqual(self.req('POST', '/api/tasks/second/archive', {'revision': 1})[0], 200)
        self.assertEqual(projects()['assignments'], {'demo': folder, 'second': folder})
        self.assertEqual(self.req('DELETE', '/api/tasks/second?revision=2')[0], 200)
        self.assertEqual(projects()['assignments'], {'demo': folder})
        self.assertEqual(edit(6, 'delete', project_id=folder)[1], {'revision': 7, 'folders': [], 'assignments': {}})
        self.assertEqual(path.read_bytes(), original)

    def test_archive_restore_roundtrip_filters_and_read_only_content(self):
        code, archived = self.req('POST', '/api/tasks/demo/archive', {'revision': 1})
        self.assertEqual(code, 200)
        self.assertEqual(archived['revision'], 2)
        self.assertIsNotNone(datetime.fromisoformat(archived['archived_at']).tzinfo)
        self.assertEqual(archived['task'], task())
        self.assertEqual(self.req('GET', '/api/tasks')[1]['tasks'], [])
        self.assertEqual(self.req('GET', '/api/tasks?archived=false')[1]['tasks'], [])
        for query in ('true', 'all'):
            listed = self.req('GET', '/api/tasks?archived=' + query)[1]['tasks']
            self.assertEqual([item['id'] for item in listed], ['demo'])
            self.assertEqual(listed[0]['archived_at'], archived['archived_at'])
        self.assertEqual(self.req('GET', '/api/tasks/demo')[1], archived)
        self.assertEqual(self.req('PUT', '/api/tasks/demo', {'task': task(), 'revision': 2})[0], 409)
        self.assertEqual(self.req('POST', '/api/runs', {'task_id': 'demo', 'revision': 2, 'mode': 'simulation'})[0], 409)
        self.assertEqual(self.runs.list(), [])
        code, restored = self.req('POST', '/api/tasks/demo/restore', {'revision': 2})
        self.assertEqual(code, 200)
        self.assertEqual(restored['revision'], 3)
        self.assertIsNone(restored['archived_at'])
        self.assertEqual(restored['task'], task())
        self.assertEqual(self.req('GET', '/api/tasks?archived=true')[1]['tasks'], [])
        self.assertEqual(self.req('GET', '/api/tasks')[1]['tasks'][0]['revision'], 3)
        self.assertEqual(self.req('PUT', '/api/tasks/demo', {'task': task(), 'revision': 3})[1]['revision'], 4)

    def test_lifecycle_revisions_are_strict_and_failed_changes_leave_storage_intact(self):
        for revision in (None, True, '1', 0, 2):
            with self.subTest(revision=revision):
                self.assertEqual(self.req('POST', '/api/tasks/demo/archive', {'revision': revision})[0], 409)
                self.assertEqual(self.store.get('demo')['revision'], 1)
        self.assertEqual(self.req('POST', '/api/tasks/demo/archive', {})[0], 400)
        self.assertEqual(self.req('POST', '/api/tasks/missing/archive', {'revision': 1})[0], 404)
        self.assertEqual(self.req('POST', '/api/tasks/demo/archive', {'revision': 1})[0], 200)
        self.assertEqual(self.req('POST', '/api/tasks/demo/restore', {'revision': 1})[0], 409)
        self.assertEqual(self.store.get('demo')['revision'], 2)
        self.assertEqual(self.req('GET', '/api/tasks?archived=invalid')[0], 400)
        self.assertEqual(self.req('GET', '/api/tasks?archived=true&archived=false')[0], 400)

    def test_concurrent_archive_requests_accept_only_one_revision(self):
        barrier = threading.Barrier(2)
        def archive():
            barrier.wait(timeout=3)
            return self.req('POST', '/api/tasks/demo/archive', {'revision': 1})[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(archive) for _ in range(2)]
            self.assertEqual(sorted(future.result(timeout=5) for future in futures), [200, 409])
        self.assertEqual(self.store.get('demo')['revision'], 2)

    def test_running_and_unknown_tasks_reject_lifecycle_changes(self):
        run = self.runs.start('demo', 1, 'simulation')
        self.runtime.accepted(True, '')
        for status in ('RUNNING', 'UNKNOWN'):
            if status == 'UNKNOWN':
                self.runs._done(run['id'], 'UNKNOWN', 'Runtime connection lost')
            for action in ('archive', 'restore', 'delete'):
                with self.subTest(status=status, action=action):
                    method, path, body = ('DELETE', '/api/tasks/demo?revision=1', {}) if action == 'delete' else ('POST', '/api/tasks/demo/' + action, {'revision': 1})
                    self.assertEqual(self.req(method, path, body)[0], 409)
                    self.assertEqual(self.store.get('demo')['revision'], 1)
                    self.assertEqual(self.runs.get(run['id'])['status'], status)

    def test_task_mutation_waits_for_run_start_before_deciding(self):
        read_started, release_read = threading.Event(), threading.Event()
        original_get = self.store.get
        first_read = True
        def paused_get(ident):
            nonlocal first_read
            saved = original_get(ident)
            if first_read:
                first_read = False
                read_started.set()
                if not release_read.wait(3):
                    raise RuntimeError('Test failed to release the paused task read')
            return saved
        with patch.object(self.store, 'get', side_effect=paused_get), ThreadPoolExecutor(max_workers=2) as pool:
            starting = pool.submit(self.runs.start, 'demo', 1, 'simulation')
            self.assertTrue(read_started.wait(3))
            deleting = pool.submit(self.req, 'DELETE', '/api/tasks/demo?revision=1', {})
            try:
                with self.assertRaises(TimeoutError):
                    deleting.result(timeout=.1)
            finally:
                release_read.set()
            run = starting.result(timeout=3)
            self.assertEqual(deleting.result(timeout=3)[0], 409)
        self.assertEqual(self.store.get('demo')['revision'], 1)
        self.assertEqual(self.runs.current()['id'], run['id'])

    def test_completed_run_history_survives_archive_and_delete(self):
        run = self.runs.start('demo', 1, 'simulation')
        self.runtime.accepted(True, '')
        self.runtime.done('SUCCEEDED', 'Completed')
        history_path = self.runs.path / (run['id'] + '.json')
        before = history_path.read_bytes()
        self.assertEqual(self.req('POST', '/api/tasks/demo/archive', {'revision': 1})[0], 200)
        self.assertEqual(self.req('DELETE', '/api/tasks/demo?revision=1', {})[0], 409)
        self.assertEqual(self.req('DELETE', '/api/tasks/demo?revision=2', {}), (200, {'deleted': True}))
        self.assertEqual(self.req('GET', '/api/tasks/demo')[0], 404)
        self.assertEqual(self.req('GET', '/api/runs/' + run['id'])[1]['status'], 'SUCCEEDED')
        self.assertEqual(history_path.read_bytes(), before)
        restored_runs = RunController(TaskStore(Path(self.tmp.name)), Runtime())
        self.assertEqual(restored_runs.list()[0]['task_name'], 'Demo')

    def test_client_and_cli_lifecycle_commands_use_revisioned_api(self):
        client = ConnectorClient(self.base_url)
        archived = client.archive_task('demo', 1)
        self.assertEqual(archived['revision'], 2)
        self.assertEqual(client.tasks()['tasks'], [])
        self.assertEqual(client.tasks(archived=True)['tasks'][0]['id'], 'demo')
        self.assertEqual(client.tasks(archived='all')['tasks'][0]['revision'], 2)
        self.assertEqual(client.restore_task('demo', 2)['revision'], 3)
        def command(*arguments):
            output = io.StringIO()
            with patch.object(cli, 'URL', self.base_url), patch('sys.argv', ['rebot-tasks', *arguments]), contextlib.redirect_stdout(output):
                cli.main()
            return json.loads(output.getvalue())
        self.assertEqual(command('task', 'archive', 'demo', '--revision', '3')['revision'], 4)
        self.assertEqual(command('task', 'list')['tasks'], [])
        self.assertEqual(command('task', 'list', '--archived')['tasks'][0]['id'], 'demo')
        self.assertEqual(command('task', 'list', '--all')['tasks'][0]['revision'], 4)
        self.assertIsNone(command('task', 'restore', 'demo', '--revision', '4')['archived_at'])


if __name__ == '__main__':
    unittest.main()
