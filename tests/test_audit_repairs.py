import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from arizona_sandbox.adapters import Adapters
from arizona_sandbox.comfy_service import ComfyService
from arizona_sandbox.config import load_settings
from arizona_sandbox.dynamic_workflow import DynamicWorkflow
from arizona_sandbox.security import BridgeError

ROOT = Path(__file__).resolve().parents[1]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.settings = load_settings((ROOT / ('config/host.local.json' if (ROOT / 'config/host.local.json').exists() else 'config/host.local.example.json'))).model_copy(update={
            'io_root': root/'io', 'state_root': root/'state', 'comfy_root': root/'comfy',
            'comfy_input': root/'comfy/input', 'comfy_output': root/'comfy/output',
            'registry_file': root/'config/registry.json', 'job_timeout': 0})
        for folder in (root/'io/inbox', root/'state', root/'comfy/input', root/'comfy/output', root/'config'):
            folder.mkdir(parents=True, exist_ok=True)
        (root/'comfy/nodes.py').write_text('# reviewed fixture')
        self.settings.registry_file.write_text('{}')
        policy = json.loads((ROOT/'config/dynamic-nodes.json').read_text(encoding='utf-8'))
        policy['nodes_sha256'] = hashlib.sha256((root/'comfy/nodes.py').read_bytes()).hexdigest()
        (root/'config/dynamic-nodes.json').write_text(json.dumps(policy))
        self.graph = {'1': {'class_type': 'EmptyImage', 'inputs': {'width': 64, 'height': 64, 'batch_size': 1, 'color': 123}},
                      '2': {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0]}}}
        self.dynamic = DynamicWorkflow(self.settings)

    def tearDown(self):
        self.temp.cleanup()


class GraphBoundary(Fixture):
    def test_free_composition_assigns_output_paths(self):
        self.graph['3'] = {'class_type': 'ImageInvert', 'inputs': {'image': ['1', 0]}}
        self.graph['2']['inputs']['images'] = ['3', 0]
        result = self.dynamic.prepare('a'*32, self.graph)
        self.assertEqual(result['2']['inputs']['filename_prefix'], 'ArizonaSandbox/'+'a'*32+'/node_2')
        self.assertNotIn('filename_prefix', self.graph['2']['inputs'])

    def test_arbitrary_nodes_and_extra_execution_fields_rejected(self):
        for kind in ('ExecutePython', 'LoadImageOutput', 'SaveLatent', 'VHS_LoadVideoPath'):
            with self.subTest(kind=kind), self.assertRaises(BridgeError):
                graph = copy.deepcopy(self.graph)
                graph['1']['class_type'] = kind
                self.dynamic.validate(graph)
        self.graph['1']['python_script'] = 'anything'
        with self.assertRaises(BridgeError): self.dynamic.validate(self.graph)

    def test_output_path_override_rejected(self):
        self.graph['2']['inputs']['filename_prefix'] = '../../escape'
        with self.assertRaises(BridgeError): self.dynamic.validate(self.graph)

    def test_sizes_and_scalar_links_cannot_bypass_limits(self):
        for value in (16384, True, ['1', 0], float('inf'), -1, 10**500):
            with self.subTest(value=value), self.assertRaises(BridgeError):
                self.graph['1']['inputs']['width'] = value
                self.dynamic.validate(self.graph)

    def test_cycles_and_disconnected_nodes_rejected(self):
        graph = {'1': {'class_type': 'ImageInvert', 'inputs': {'image': ['2', 0]}},
                 '2': {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0]}}}
        with self.assertRaises(BridgeError): self.dynamic.validate(graph)
        self.graph['3'] = copy.deepcopy(self.graph['1'])
        with self.assertRaises(BridgeError): self.dynamic.validate(self.graph)

    def test_link_type_and_index_rejected(self):
        for link in (['1', -1], ['1', 8], ['missing', 0], ['1', True]):
            self.graph['2']['inputs']['images'] = link
            with self.assertRaises(BridgeError): self.dynamic.validate(self.graph)

    def test_host_file_reads_rejected(self):
        for name in ('../secret.png', 'C:/secret.png', '\\\\server\\share', '/etc/passwd'):
            with self.subTest(name=name), self.assertRaises(BridgeError): self.dynamic.input_image(name)

    def test_image_is_copied_to_generated_location(self):
        Image.new('RGB', (32,32), 'blue').save(self.settings.io_root/'inbox/test.png')
        self.graph['1'] = {'class_type': 'LoadImage', 'inputs': {'image': 'test.png'}}
        result = self.dynamic.prepare('b'*32, self.graph)
        path = self.settings.comfy_input / result['1']['inputs']['image']
        self.assertTrue(path.is_file())
        with Image.open(path) as image:
            self.assertEqual(image.size, (32,32))

    def test_oversized_or_non_image_input_rejected(self):
        (self.settings.io_root/'inbox/code.png').write_text('not an image')
        with self.assertRaises(BridgeError): self.dynamic.input_image('code.png')
        Image.new('RGB', (1600,16)).save(self.settings.io_root/'inbox/wide.png')
        with self.assertRaises(BridgeError): self.dynamic.input_image('wide.png')

    def test_modified_node_installation_fails_closed(self):
        (self.settings.comfy_root/'nodes.py').write_text('# changed')
        with self.assertRaises(BridgeError): self.dynamic.validate(self.graph)

    def test_conditioning_doubling_cannot_exhaust_host_memory(self):
        schemas=self.dynamic.policy()['nodes']
        def choice(kind,field):return schemas[kind]['required'][field][0][0]
        graph={
            '1':{'class_type':'CLIPLoader','inputs':{'clip_name':choice('CLIPLoader','clip_name'),'type':choice('CLIPLoader','type')}},
            '2':{'class_type':'CLIPTextEncode','inputs':{'text':'test','clip':['1',0]}},
            '7':{'class_type':'UNETLoader','inputs':{'unet_name':choice('UNETLoader','unet_name'),'weight_dtype':choice('UNETLoader','weight_dtype')}},
            '8':{'class_type':'EmptyLatentImage','inputs':{'width':64,'height':64,'batch_size':1}},
            '9':{'class_type':'KSampler','inputs':{'model':['7',0],'seed':1,'steps':1,'cfg':1,'sampler_name':'euler','scheduler':'normal','positive':['6',0],'negative':['2',0],'latent_image':['8',0],'denoise':1}},
            '10':{'class_type':'VAELoader','inputs':{'vae_name':choice('VAELoader','vae_name')}},
            '11':{'class_type':'VAEDecode','inputs':{'samples':['9',0],'vae':['10',0]}},
            '12':{'class_type':'SaveImage','inputs':{'images':['11',0]}},
        }
        for key in range(3,7):
            graph[str(key)]={'class_type':'ConditioningCombine','inputs':{'conditioning_1':[str(key-1),0],'conditioning_2':[str(key-1),0]}}
        with self.assertRaises(BridgeError) as error:self.dynamic.validate(graph)
        self.assertEqual(error.exception.code,'workflow_conditioning_expansion_limit')


class ComfyLifecycle(Fixture):
    def client(self, queue=None):
        self.calls = []
        def handle(request):
            self.calls.append((request.method, request.url.path))
            if request.url.path == '/system_stats':
                return httpx.Response(200, json={'system': {'comfyui_version':'test', 'argv': [
                    'main.py','--input-directory',str(self.settings.comfy_input),
                    '--output-directory',str(self.settings.comfy_output)]}})
            if request.url.path == '/queue':
                return httpx.Response(200, json=queue or {'queue_running':[], 'queue_pending':[]})
            return httpx.Response(200, json={})
        return httpx.Client(transport=httpx.MockTransport(handle))

    def test_existing_instance_is_reused_without_process_start(self):
        client = self.client()
        with patch('arizona_sandbox.comfy_service.httpx.Client',return_value=client), patch('subprocess.Popen') as start:
            self.assertEqual(ComfyService(self.settings).ensure_online(), 'reused')
            start.assert_not_called()

    def test_idle_release_never_launches_or_interrupts(self):
        client = self.client()
        with patch('arizona_sandbox.comfy_service.httpx.Client',return_value=client), patch('subprocess.Popen') as start:
            self.assertTrue(ComfyService(self.settings).release_idle()['release_requested'])
            start.assert_not_called()
        self.assertIn(('POST','/free'), self.calls)
        self.assertNotIn(('POST','/interrupt'), self.calls)

    def test_busy_instance_is_never_unloaded(self):
        for name in ('queue_running','queue_pending'):
            queue = {'queue_running':[], 'queue_pending':[]}
            queue[name] = ['another user job']
            client = self.client(queue)
            with patch('arizona_sandbox.comfy_service.httpx.Client',return_value=client):
                self.assertEqual(ComfyService(self.settings).release_idle()['status'], 'busy')
            self.assertNotIn(('POST','/free'), self.calls)

    def test_wrong_directory_instance_rejected(self):
        service = ComfyService(self.settings)
        with self.assertRaises(BridgeError):
            service.verify_directories({'argv':['--base-directory',str(self.settings.state_root)]})

    def test_timeout_does_not_unload_or_interrupt(self):
        adapter = Adapters(self.settings)
        def handle(request):
            if request.url.path == '/queue': return httpx.Response(200,json={'queue_running':[], 'queue_pending':[]})
            if request.url.path == '/prompt': return httpx.Response(200,json={'prompt_id':'a'*32})
            raise AssertionError('Unexpected cleanup after timeout')
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch.object(adapter.comfy_service,'ensure_online'), patch.object(adapter.comfy_service,'release_idle') as cleanup, patch('arizona_sandbox.adapters.httpx.Client',return_value=client):
            with self.assertRaises(BridgeError) as error: adapter.execute_comfy('a'*32,{})
            self.assertIn('may_still_run', error.exception.code)
            cleanup.assert_not_called()

    def test_transient_read_error_retries_and_reuses_without_spawn(self):
        attempts = {'n': 0}
        def handle(request):
            attempts['n'] += 1
            if attempts['n'] == 1:
                raise httpx.ReadError('stalled during vram unload')
            return httpx.Response(200, json={'system': {'comfyui_version': 'test', 'argv': [
                'main.py', '--input-directory', str(self.settings.comfy_input),
                '--output-directory', str(self.settings.comfy_output)]}})
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client), \
             patch('arizona_sandbox.comfy_service.time.sleep'), \
             patch('subprocess.Popen') as start:
            self.assertEqual(ComfyService(self.settings).ensure_online(), 'reused')
            self.assertEqual(attempts['n'], 2)
            start.assert_not_called()

    def test_stalled_loopback_port_never_spawns_duplicate_instance(self):
        def handle(request):
            raise httpx.ConnectError('connect stall')
        client = httpx.Client(transport=httpx.MockTransport(handle))
        fast_settings = self.settings.model_copy(update={'comfy_start_timeout': 10})
        service = ComfyService(fast_settings)
        # Simulate stalled listen backlog (TimeoutError) and immediately elapsed deadline
        t_seq = iter([0.0, 200.0, 200.0])
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client), \
             patch('arizona_sandbox.comfy_service.socket.create_connection', side_effect=TimeoutError('stalled')), \
             patch('arizona_sandbox.comfy_service.time.monotonic', side_effect=lambda: next(t_seq, 200.0)), \
             patch('arizona_sandbox.comfy_service.time.sleep'), \
             patch('subprocess.Popen') as start:
            with self.assertRaises(BridgeError) as err:
                service.ensure_online()
            self.assertEqual(err.exception.code, 'comfyui_port_occupied')
            start.assert_not_called()

    def test_probe_port_state_uses_windows_safe_timeout_on_closed_port(self):
        import socket as _sock
        with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            unused_port = s.getsockname()[1]
        service = ComfyService(self.settings)
        self.assertEqual(service._probe_port_state(unused_port), 'closed')

    def test_release_idle_cache_only_when_unload_models_false(self):
        bodies = []
        def handle(request):
            if request.url.path == '/system_stats':
                return httpx.Response(200, json={'system': {'comfyui_version': 'test', 'argv': [
                    'main.py', '--input-directory', str(self.settings.comfy_input),
                    '--output-directory', str(self.settings.comfy_output)]}})
            if request.url.path == '/queue':
                return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
            if request.url.path == '/free':
                bodies.append(json.loads(request.content.decode('utf-8')))
                return httpx.Response(200, json={})
            return httpx.Response(200, json={})
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client):
            res = ComfyService(self.settings).release_idle(unload_models=False)
        self.assertTrue(res['release_requested'])
        self.assertFalse(res['unload_models'])
        self.assertEqual(bodies, [{'unload_models': False, 'free_memory': True}])

    def test_prompt_post_recovers_existing_client_id_from_queue_after_timeout(self):
        job_id = 'c' * 32
        prompt_id = 'd' * 32
        posts = {'n': 0}
        q_calls = {'n': 0}
        def handle(request):
            if request.url.path == '/queue':
                q_calls['n'] += 1
                if q_calls['n'] == 1:
                    return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
                return httpx.Response(200, json={'queue_running': [[1, prompt_id, {}, {'client_id': job_id}, []]], 'queue_pending': []})
            if request.url.path == '/prompt':
                posts['n'] += 1
                raise httpx.ReadTimeout('slow prompt ack')
            if request.url.path == '/history/' + prompt_id:
                return httpx.Response(200, json={prompt_id: {'status': {'status_str': 'success'}, 'outputs': {}}})
            return httpx.Response(200, json={})
        adapter = Adapters(self.settings.model_copy(update={'job_timeout': 30}))
        adapter.has_queued_jobs = lambda: True
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch.object(adapter.comfy_service, 'ensure_online'), \
             patch.object(adapter.comfy_service, 'release_idle', return_value={'status': 'requested', 'unload_models': False}) as rel, \
             patch.object(adapter, 'collect_comfy_outputs', return_value=[{'relative_path': 'outbox/ok.mp4'}]), \
             patch('arizona_sandbox.adapters.httpx.Client', return_value=client), \
             patch('arizona_sandbox.adapters.time.sleep'):
            res = adapter.execute_comfy(job_id, {})
        self.assertEqual(posts['n'], 1)
        self.assertEqual(res['outputs'], [{'relative_path': 'outbox/ok.mp4'}])
        rel.assert_not_called()
        self.assertEqual(res['memory_cleanup']['status'], 'deferred_batch')

    def test_execute_comfy_unloads_models_when_queue_drains(self):
        job_id = 'b' * 32
        prompt_id = '99999999-aaaa-bbbb-cccc-dddddddddddd'
        def handle(request):
            if request.url.path == '/queue':
                return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
            if request.url.path == '/prompt':
                return httpx.Response(200, json={'prompt_id': prompt_id})
            if request.url.path == f'/history/{prompt_id}':
                return httpx.Response(200, json={prompt_id: {'status': {'status_str': 'success'}, 'outputs': {}}})
            return httpx.Response(200, json={})
        adapter = Adapters(self.settings.model_copy(update={'job_timeout': 30}))
        adapter.has_queued_jobs = lambda: False
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch.object(adapter.comfy_service, 'ensure_online'), \
             patch.object(adapter.comfy_service, 'release_idle', return_value={'status': 'requested', 'unload_models': True}) as rel, \
             patch.object(adapter, 'collect_comfy_outputs', return_value=[{'relative_path': 'outbox/ok.mp4'}]), \
             patch('arizona_sandbox.adapters.httpx.Client', return_value=client), \
             patch('arizona_sandbox.adapters.time.sleep'):
            res = adapter.execute_comfy(job_id, {})
        self.assertEqual(res['outputs'], [{'relative_path': 'outbox/ok.mp4'}])
        rel.assert_called_once_with(unload_models=True, stop_managed_if_idle=True)

    def test_release_idle_stops_managed_process_when_idle_and_requested(self):
        client = self.client()
        service = ComfyService(self.settings)
        service._managed_pid = 424242
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client), \
             patch.object(service, '_stop_managed_process', return_value=True) as stop_mock:
            res = service.release_idle(unload_models=True, stop_managed_if_idle=True)
        self.assertEqual(res['status'], 'stopped_idle')
        self.assertTrue(res['process_stopped'])
        stop_mock.assert_called_once()
        self.assertIn(('POST', '/free'), self.calls)

    def test_release_idle_never_stops_unmanaged_external_instance(self):
        client = self.client()
        service = ComfyService(self.settings)
        self.assertIsNone(service._managed_pid)
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client), \
             patch.object(service, '_stop_managed_process', return_value=True) as stop_mock:
            res = service.release_idle(unload_models=True, stop_managed_if_idle=True)
        self.assertEqual(res['status'], 'requested')
        stop_mock.assert_not_called()

    def test_backlog_refused_bound_port_never_spawns_duplicate_or_clobbers_pid(self):
        import socket as _sock
        with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            bound_port = listener.getsockname()[1]
            settings = self.settings.model_copy(update={
                'comfy_url': f'http://127.0.0.1:{bound_port}',
                'comfy_start_timeout': 10,
            })
            pid_file = settings.state_root / 'comfy.pid'
            pid_file.write_text('11032')
            service = ComfyService(settings)
            service._managed_pid = 11032

            def handle(request):
                raise httpx.ConnectError('backlog saturated RST')

            client = httpx.Client(transport=httpx.MockTransport(handle))
            t_seq = iter([0.0, 200.0, 200.0])
            with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client), \
                 patch('arizona_sandbox.comfy_service.socket.create_connection',
                       side_effect=ConnectionRefusedError('backlog full')), \
                 patch('arizona_sandbox.comfy_service.time.monotonic', side_effect=lambda: next(t_seq, 200.0)), \
                 patch('arizona_sandbox.comfy_service.time.sleep'), \
                 patch('subprocess.Popen') as start:
                self.assertEqual(service._probe_port_state(bound_port), 'stalled')
                with self.assertRaises(BridgeError) as err:
                    service.ensure_online()
                self.assertEqual(err.exception.code, 'comfyui_port_occupied')
                start.assert_not_called()
            self.assertEqual(service._managed_pid, 11032)
            self.assertEqual(pid_file.read_text(), '11032')

    def test_history_poll_survives_backlog_connect_error_when_port_bound(self):
        import socket as _sock
        job_id = 'e' * 32
        prompt_id = 'f' * 32
        with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            bound_port = listener.getsockname()[1]
            settings = self.settings.model_copy(update={
                'comfy_url': f'http://127.0.0.1:{bound_port}',
                'job_timeout': 300,
            })
            history_attempts = {'n': 0}

            def handle(request):
                if request.url.path == '/queue':
                    return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
                if request.url.path == '/prompt':
                    return httpx.Response(200, json={'prompt_id': prompt_id})
                if request.url.path == f'/history/{prompt_id}':
                    history_attempts['n'] += 1
                    if history_attempts['n'] <= 3:
                        raise httpx.ConnectError('backlog full during vae decode')
                    return httpx.Response(200, json={prompt_id: {'status': {'status_str': 'success'}, 'outputs': {}}})
                return httpx.Response(200, json={})

            adapter = Adapters(settings)
            adapter.has_queued_jobs = lambda: True
            client = httpx.Client(transport=httpx.MockTransport(handle))
            clock = {'t': 0.0}

            def fake_monotonic():
                clock['t'] += 20.0
                return clock['t']

            sleeps = []
            with patch.object(adapter.comfy_service, 'ensure_online'), \
                 patch.object(adapter, 'collect_comfy_outputs', return_value=[{'relative_path': 'outbox/ok.mp4'}]), \
                 patch('arizona_sandbox.adapters.httpx.Client', return_value=client), \
                 patch('arizona_sandbox.adapters.time.monotonic', side_effect=fake_monotonic), \
                 patch('arizona_sandbox.adapters.time.sleep', side_effect=sleeps.append):
                res = adapter.execute_comfy(job_id, {})
            self.assertEqual(history_attempts['n'], 4)
            self.assertEqual(sleeps, [2, 4, 6])
            self.assertEqual(res['outputs'], [{'relative_path': 'outbox/ok.mp4'}])

    def test_history_poll_fails_fast_when_comfy_process_exits(self):
        import socket as _sock
        with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            unused_port = s.getsockname()[1]
        job_id = '1' * 32
        prompt_id = '2' * 32
        settings = self.settings.model_copy(update={
            'comfy_url': f'http://127.0.0.1:{unused_port}',
            'job_timeout': 300,
        })

        def handle(request):
            if request.url.path == '/queue':
                return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
            if request.url.path == '/prompt':
                return httpx.Response(200, json={'prompt_id': prompt_id})
            if request.url.path == f'/history/{prompt_id}':
                raise httpx.ConnectError('process exited')
            return httpx.Response(200, json={})

        adapter = Adapters(settings)
        client = httpx.Client(transport=httpx.MockTransport(handle))
        clock = {'t': 0.0}

        def fake_monotonic():
            clock['t'] += 20.0
            return clock['t']

        with patch.object(adapter.comfy_service, 'ensure_online'), \
             patch('arizona_sandbox.adapters.httpx.Client', return_value=client), \
             patch('arizona_sandbox.adapters.time.monotonic', side_effect=fake_monotonic), \
             patch('arizona_sandbox.adapters.time.sleep'):
            with self.assertRaises(BridgeError) as err:
                adapter.execute_comfy(job_id, {})
        self.assertEqual(err.exception.code, 'comfyui_unavailable')

    def test_release_idle_distinguishes_stalled_bound_port_from_offline(self):
        import socket as _sock

        def handle(request):
            raise httpx.ConnectError('refused')

        with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            settings = self.settings.model_copy(update={'comfy_url': f'http://127.0.0.1:{port}'})
            client = httpx.Client(transport=httpx.MockTransport(handle))
            with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client), \
                 patch('arizona_sandbox.comfy_service.time.sleep'):
                with self.assertRaises(BridgeError) as err:
                    ComfyService(settings).release_idle()
            self.assertEqual(err.exception.code, 'comfyui_release_unavailable')

        # Once the listener is closed, the same ConnectError reports offline cleanly.
        client2 = httpx.Client(transport=httpx.MockTransport(handle))
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client2):
            res = ComfyService(settings).release_idle()
        self.assertEqual(res, {'status': 'offline', 'release_requested': False})

    def test_ensure_online_passes_reserve_vram_and_vram_headroom_flags(self):
        import socket as _sock
        with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            free_port = s.getsockname()[1]
        py_exe = self.settings.comfy_root / 'python.exe'
        py_exe.write_text('stub')
        (self.settings.comfy_root / 'main.py').write_text('# stub')
        settings = self.settings.model_copy(update={
            'comfy_url': f'http://127.0.0.1:{free_port}',
            'comfy_python': py_exe,
            'comfy_reserve_vram_gb': 3.5,
            'comfy_vram_headroom_gb': 1.5,
        })
        calls = {'n': 0}

        def handle(request):
            calls['n'] += 1
            if calls['n'] == 1:
                raise httpx.ConnectError('offline')
            return httpx.Response(200, json={'system': {'comfyui_version': 'test', 'argv': [
                'main.py', '--input-directory', str(settings.comfy_input),
                '--output-directory', str(settings.comfy_output),
                '--reserve-vram', '3.5', '--vram-headroom', '1.5']}})

        class DummyProc:
            pid = 77777
            def poll(self):
                return None

        client = httpx.Client(transport=httpx.MockTransport(handle))
        service = ComfyService(settings)
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=client), \
             patch('subprocess.Popen', return_value=DummyProc()) as popen_mock:
            self.assertEqual(service.ensure_online(), 'started')
        cmd = popen_mock.call_args.args[0]
        self.assertIn('--reserve-vram', cmd)
        self.assertEqual(cmd[cmd.index('--reserve-vram') + 1], '3.5')
        self.assertIn('--vram-headroom', cmd)
        self.assertEqual(cmd[cmd.index('--vram-headroom') + 1], '1.5')

    def test_managed_instance_kept_warm_with_idle_timer_and_stops_when_idle(self):
        job_id = 'a' * 32
        prompt_id = '11111111-2222-3333-4444-555555555555'

        def handle(request):
            if request.url.path == '/queue':
                return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
            if request.url.path == '/prompt':
                return httpx.Response(200, json={'prompt_id': prompt_id})
            if request.url.path == f'/history/{prompt_id}':
                return httpx.Response(200, json={prompt_id: {'status': {'status_str': 'success'}, 'outputs': {}}})
            return httpx.Response(200, json={})

        adapter = Adapters(self.settings.model_copy(update={'job_timeout': 30, 'comfy_idle_stop_seconds': 300}))
        adapter.has_queued_jobs = lambda: False
        adapter.comfy_service._managed_pid = 424242
        client = httpx.Client(transport=httpx.MockTransport(handle))
        try:
            with patch.object(adapter.comfy_service, 'ensure_online'), \
                 patch.object(adapter.comfy_service, 'release_idle') as rel, \
                 patch.object(adapter, 'collect_comfy_outputs', return_value=[{'relative_path': 'outbox/ok.mp4'}]), \
                 patch('arizona_sandbox.adapters.httpx.Client', return_value=client):
                res = adapter.execute_comfy(job_id, {})
            self.assertEqual(res['memory_cleanup']['status'], 'kept_warm_idle_timer')
            self.assertEqual(res['memory_cleanup']['idle_stop_seconds'], 300)
            self.assertIsNotNone(adapter.comfy_service._idle_timer)
            rel.assert_not_called()

            # Firing timer while an active job exists must skip stopping
            adapter.comfy_service.has_active_jobs = lambda: True
            with patch.object(adapter.comfy_service, 'release_idle') as rel_busy:
                adapter.comfy_service._idle_timer_fire()
                rel_busy.assert_not_called()

            # Firing timer once truly idle unloads and stops managed process
            adapter.comfy_service.has_active_jobs = lambda: False
            with patch.object(adapter.comfy_service, 'release_idle') as rel_idle:
                adapter.comfy_service._idle_timer_fire()
                rel_idle.assert_called_once_with(unload_models=True, stop_managed_if_idle=True)
        finally:
            adapter.comfy_service.cancel_idle_stop()

    def test_recover_stalled_managed_job_respects_ownership_and_foreign_jobs(self):
        pid = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
        cid = '9' * 32

        # 1) External instance (_managed_pid is None): never killed
        ext = ComfyService(self.settings)
        with patch.object(ext, '_stop_managed_process', return_value=True) as stop_ext:
            self.assertFalse(ext.recover_stalled_managed_job(pid, cid))
            stop_ext.assert_not_called()

        # 2) Managed instance with a foreign pending job: never killed
        svc_foreign = ComfyService(self.settings)
        svc_foreign._managed_pid = 55555
        q_foreign = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
            'queue_running': [[0, pid, {}, {'client_id': cid}, []]],
            'queue_pending': [[1, 'other-prompt', {}, {'client_id': 'other'}, []]],
        })))
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=q_foreign), \
             patch.object(svc_foreign, '_stop_managed_process', return_value=True) as stop_for:
            self.assertFalse(svc_foreign.recover_stalled_managed_job(pid, cid))
            stop_for.assert_not_called()

        # 3) Managed instance exclusively wedged on our own job: stopped cleanly
        svc_own = ComfyService(self.settings)
        svc_own._managed_pid = 55555
        q_own = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
            'queue_running': [[0, pid, {}, {'client_id': cid}, []]],
            'queue_pending': [],
        })))
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=q_own), \
             patch.object(svc_own, '_stop_managed_process', return_value=True) as stop_own:
            self.assertTrue(svc_own.recover_stalled_managed_job(pid, cid))
            stop_own.assert_called_once()

        # 4) Managed instance with completely frozen /queue HTTP loop: stopped cleanly
        svc_hung = ComfyService(self.settings)
        svc_hung._managed_pid = 55555
        def raise_timeout(req):
            raise httpx.ReadTimeout('hung')
        q_hung = httpx.Client(transport=httpx.MockTransport(raise_timeout))
        with patch('arizona_sandbox.comfy_service.httpx.Client', return_value=q_hung), \
             patch.object(svc_hung, '_stop_managed_process', return_value=True) as stop_hung:
            self.assertTrue(svc_hung.recover_stalled_managed_job(pid, cid))
            stop_hung.assert_called_once()

    def test_execute_comfy_timeout_recovers_managed_wedged_job(self):
        job_id = '7' * 32
        prompt_id = '8' * 32

        def handle(request):
            if request.url.path == '/queue':
                return httpx.Response(200, json={'queue_running': [], 'queue_pending': []})
            if request.url.path == '/prompt':
                return httpx.Response(200, json={'prompt_id': prompt_id})
            if request.url.path == f'/history/{prompt_id}':
                return httpx.Response(200, json={})
            return httpx.Response(200, json={})

        adapter = Adapters(self.settings.model_copy(update={'job_timeout': 30, 'comfy_recover_on_timeout': True}))
        adapter.comfy_service._managed_pid = 55555
        client = httpx.Client(transport=httpx.MockTransport(handle))
        clock = {'t': 0.0}
        def fake_monotonic():
            clock['t'] += 40.0
            return clock['t']

        with patch.object(adapter.comfy_service, 'ensure_online'), \
             patch.object(adapter.comfy_service, 'recover_stalled_managed_job', return_value=True) as rec, \
             patch('arizona_sandbox.adapters.httpx.Client', return_value=client), \
             patch('arizona_sandbox.adapters.time.monotonic', side_effect=fake_monotonic), \
             patch('arizona_sandbox.adapters.time.sleep'):
            with self.assertRaises(BridgeError) as err:
                adapter.execute_comfy(job_id, {})
        self.assertEqual(err.exception.code, 'comfyui_wait_timeout_recovered')
        rec.assert_called_once_with(prompt_id, job_id)


if __name__ == '__main__': unittest.main(verbosity=2)
