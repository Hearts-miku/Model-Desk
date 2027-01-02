"""AI Model Desk: local control plane, independent of optional inference engines."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import sys
import logging
from logging.handlers import RotatingFileHandler
import math
import mimetypes
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time
from urllib.parse import urlsplit

from core import Store, atomic_json, hash_model, read_json, scan
from model_roots import InvalidModelPath, active_roots, model_path, validate_roots
from telemetry import Telemetry
from llama_monitor import LlamaMonitor
from gpu_memory import memory_budget, check_load_budget, check_commit_budget
from model_budget import estimate_model
from ngram_placement import gpu_placement_warning
import adapters
import llamacpp_backend
import native_server
from vllm_backend import Vllm, selected as uses_vllm, ENDPOINT as VLLM_ENDPOINT
from services import Services, PORTS
from model_suites import inventory_summary
from model_control import runtime_status, run_comfy
from categories import directory_category, catalogue_categories
from launch_config import SCHEMA as LAUNCH_SCHEMA, normalize_ngram_placement, validate_parameters
from model_delete import deletion_plan, assert_stopped, remove_files

ROOT = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent/'web'
DEFAULT = {
    'version':1, 'reserve_gpu_gib':8, 'reserve_system_gib':16, 'refresh_seconds':1,
    'backends': {
        'xinference': {'endpoint':'http://127.0.0.1:9997','enabled':True},
        'comfyui': {'endpoint':'http://127.0.0.1:8188','enabled':True},
        'vllm': {'endpoint':VLLM_ENDPOINT,'enabled':True},
    }, 'profiles':{}, 'extra_model_roots':[]
}

class App:
    def __init__(self, root):
        self.root = root.resolve()
        self.native = native_server.NativeServer(self.root)
        self.config_path = self.root/'configs'/'manager.json'
        self.config = read_json(self.config_path, deepcopy(DEFAULT))
        for profile in self.config['profiles'].values():
            if 'parameters' in profile:
                profile['parameters'] = normalize_ngram_placement(profile['parameters'])
            for engine, params in profile.get('engine_profiles', {}).items():
                profile['engine_profiles'][engine] = normalize_ngram_placement(params)
        self.config.setdefault('reserve_system_gib', 16)
        if not isinstance(self.config.get('extra_model_roots'), list):
            self.config['extra_model_roots'] = []
        interval = self.config.get('refresh_seconds')
        if type(interval) is not int or interval not in (1, 3, 5):
            self.config['refresh_seconds'] = DEFAULT['refresh_seconds']
        self.config['backends'].setdefault('vllm', deepcopy(DEFAULT['backends']['vllm']))
        self.config['backends']['vllm']['endpoint'] = VLLM_ENDPOINT
        if not self.config_path.exists():
            if self.native.enabled:
                self.config['backends']['xinference']['enabled'] = False
            atomic_json(self.config_path, self.config)
        self.lock = threading.RLock()
        self.sample_schedule = threading.Condition(self.lock)
        self.token = secrets.token_urlsafe(32)
        self.delete_previews = {}
        self.stop = threading.Event()
        self.llama_monitor = LlamaMonitor(self.root, self.stop, lambda: self.backends.copy())
        self.store = Store(self.root/'data'/'manager.sqlite3')
        self.telemetry = Telemetry(self.root)
        self.backends = {k:{'online':False, 'message':'等待连接检查', 'checked_at':None} for k in DEFAULT['backends']}
        self.threads = []
        self.services = Services(self.root)
        self.vllm = Vllm(self.root)

    def start(self):
        for fn in (self.monitor_loop, self.backend_loop, self.worker_loop, self.llama_monitor.run):
            t = threading.Thread(target=fn, daemon=True, name=fn.__name__)
            self.threads.append(t)
            t.start()
        self.store.create_job('scan', {})

    def monitor_loop(self):
        self.telemetry.identify()
        saved = 0
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                sample = self.telemetry.collect()
                if time.time()-saved >= 30:
                    self.store.add_sample(sample)
                    saved = time.time()
            except Exception:
                logging.exception('telemetry')
            with self.sample_schedule:
                while not self.stop.is_set():
                    remaining = started + self.config['refresh_seconds'] - time.monotonic()
                    if remaining <= 0:
                        break
                    self.sample_schedule.wait(remaining)

    def check_backend(self, kind, cfg):
        if kind == 'vllm':
            return self.vllm.status() if cfg['enabled'] else {'online':False,'models':[],'message':'已停用连接检查','service':{}}
        state = {'endpoint':cfg['endpoint'], 'checked_at':time.time(), 'online':False,
                 'service':self.services.status(kind)}
        if not cfg['enabled']:
            return {**state, 'message':'已停用连接检查'}
        try:
            return {**state, 'online':True, 'message':'连接正常', **adapters.probe(kind,cfg['endpoint'], api_key=self.backend_key(kind,cfg['endpoint']))}
        except Exception as exc:
            return {**state, 'message':str(exc)[:500]}

    def backend_key(self, kind, endpoint):
        if kind != 'xinference': return None
        auth = read_json(self.root/'configs/private/xinference-access.json', {})
        # Never send this credential to an endpoint changed in connection settings.
        return auth.get('api_key') if auth.get('endpoint') == endpoint else None

    def management_key(self, endpoint):
        credentials = read_json(self.root/'configs/private/xinference-login.json', {})
        if not credentials:
            return self.backend_key('xinference', endpoint)
        auth = read_json(self.root/'configs/private/xinference-access.json', {})
        if auth.get('endpoint') != endpoint:
            raise ValueError('管理登录凭据未绑定此后端地址；请核对本机认证配置')
        adapters.validate_endpoint(endpoint)
        if not all(isinstance(credentials.get(k), str) and credentials[k] for k in ('username', 'password')):
            raise ValueError('Xinference 本机登录配置缺少用户名或密码')
        # Login per mutation: no persisted/cached admin token or expiry handling needed.
        return adapters.management_login(endpoint, {k: credentials[k] for k in ('username', 'password')})

    def backend_loop(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            while not self.stop.is_set():
                with self.lock: cfgs = deepcopy(self.config['backends'])
                futures = {k:pool.submit(self.check_backend,k,v) for k,v in cfgs.items()}
                results = {k:f.result() for k,f in futures.items()}
                with self.lock: self.backends = results
                self.stop.wait(10)

    def snapshot(self):
        with self.lock:
            cfg, backends = deepcopy(self.config), deepcopy(self.backends)
        roots = active_roots(self.root, cfg['extra_model_roots'])
        models = [m for m in self.store.models()
                  if not m.get('model_root') or m['model_root'] in cfg['extra_model_roots']]
        jobs = self.store.jobs()
        for model in models:
            profile = cfg['profiles'].get(model['id'])
            if model.get('model_root') and Path(model['model_root']) not in roots:
                model['missing'] = True
            parameters = profile.get('parameters') if profile else None
            try:
                model['memory_estimate'] = estimate_model(self.root, model, parameters, roots=roots)
            except (InvalidModelPath, OSError):
                # A folder replaced with a link must not break the Settings page.
                model['missing'] = True
                model['memory_estimate'] = estimate_model(self.root, model, parameters, roots=roots)
            if profile:
                profile['estimated_gpu_gib'] = model['memory_estimate']['gpu_gib']
                profile['memory_estimate'] = model['memory_estimate']
            model['directory_category'] = directory_category(model)
            direct = self.native.enabled and model.get('format') == 'GGUF' and model.get('type') == 'llm'
            view = backends
            if direct:
                process = self.native.current()
                live = [{'id':process.model_uid}] if process else []
                view = dict(backends, xinference={'online':True, 'models':live})
                model['native_endpoint'] = native_server.ENDPOINT
            model['runtime'] = runtime_status(model, view, cfg['profiles'], jobs)
            if direct:
                model['runtime']['backend'] = 'native'
                if process:
                    model['runtime']['can_start'] = False
        return {'native_gguf':self.native.enabled, 'version':'0.10.1', 'root':str(self.root), 'token':self.token,
                'recent_telemetry':self.telemetry.recent, 'hardware':self.telemetry.hardware, 'telemetry':self.telemetry.sample,
                'memory_budget':memory_budget(self.telemetry.sample, cfg['reserve_system_gib']),
                'backends':backends, 'settings':cfg, 'models':models, 'inventory':inventory_summary(models),
                'launch_schema':LAUNCH_SCHEMA, 'model_categories':catalogue_categories(models), 'jobs':jobs, 'now':time.time()}

    def save_settings(self, data):
        reserve = float(data.get('reserve_gpu_gib', self.config['reserve_gpu_gib']))
        if not math.isfinite(reserve) or not 2 <= reserve <= 64:
            raise ValueError('GPU 预留空间必须在 2–64 GiB 之间')
        system_reserve = float(data.get('reserve_system_gib', self.config.get('reserve_system_gib', 16)))
        if not math.isfinite(system_reserve) or not 4 <= system_reserve <= 64:
            raise ValueError('系统预留空间必须在 4–64 GiB 之间')
        with self.lock:
            cfg = deepcopy(self.config)
            interval = data.get('refresh_seconds', cfg['refresh_seconds'])
            if type(interval) is not int or interval not in (1, 3, 5):
                raise ValueError('刷新频率必须为 1、3 或 5 秒')
            cfg['refresh_seconds'] = interval
            for kind in DEFAULT['backends']:
                b = data.get('backends', {}).get(kind, cfg['backends'][kind])
                if kind == 'vllm' and b['endpoint'] != VLLM_ENDPOINT:
                    raise ValueError('vLLM 仅使用专用本机端口 18000')
                cfg['backends'][kind] = {'endpoint':adapters.validate_endpoint(str(b['endpoint'])), 'enabled':bool(b['enabled'])}
            cfg['reserve_gpu_gib'] = reserve
            cfg['reserve_system_gib'] = system_reserve
            previous = cfg['extra_model_roots']
            if 'extra_model_roots' in data:
                if data.get('previous_model_roots', previous) != previous:
                    raise ValueError('模型目录已在其他窗口变更，请重新打开设置')
                cfg['extra_model_roots'] = validate_roots(self.root, data['extra_model_roots'], previous)
            removed = set(previous) - set(cfg['extra_model_roots'])
            if removed:
                with self.store.connect() as db:
                    busy = {json.loads(row[0]).get('model_id') for row in db.execute(
                        "SELECT payload FROM jobs WHERE state IN ('queued','waiting','running')")}
                for model in self.store.models():
                    if model.get('model_root') in removed:
                        status = runtime_status(model, self.backends, cfg['profiles'], [])
                        native = self.native.current()
                        if native and cfg['profiles'].get(model['id'],{}).get('uid') == native.model_uid:
                            raise ValueError('请先停止原生 llama.cpp 模型')
                        if status['can_stop'] or model['id'] in busy:
                            raise ValueError('目录中的模型正在使用，请先停止模型并等待相关任务完成')
            atomic_json(self.config_path,cfg)
            changed = self.config['refresh_seconds'] != interval
            self.config = cfg
            if previous != cfg['extra_model_roots']:
                with self.store.connect() as db:
                    db.executemany("DELETE FROM models WHERE json_extract(payload, '$.model_root') = ?",
                                   [(path,) for path in removed])
                self.store.create_job('scan', {})
            if changed:
                self.sample_schedule.notify_all()
            return cfg['extra_model_roots']

    def prepare_profile(self, mid, data):
        model = self.store.model(mid)
        if model.get('backend') == 'comfyui':
            raise ValueError('此模型套件请在 ComfyUI 工作流中使用各组件')
        if model['missing']: raise ValueError('模型文件不存在')
        uid = str(data.get('uid','')).strip()
        if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}', uid):
            raise ValueError('UID 只允许英文字母、数字、点、横线和下划线')
        params = data.get('parameters')
        if not isinstance(params,dict) or not params.get('model_name') or not params.get('model_type'):
            raise ValueError('参数中必须提供 model_name 和 model_type')
        forbidden = {'model_path','model_uri','model_hub','download_hub','trust_remote_code','model_uid'}
        if forbidden.intersection(params):
            raise ValueError('路径由本地索引提供；不接受远程来源、任意代码信任或覆盖 UID 参数')
        if params['model_type'] not in {'LLM','embedding','rerank','image','audio','video'}:
            raise ValueError('不支持的 model_type')
        params = normalize_ngram_placement(params)
        validate_parameters(params)
        if params.get('model_engine') == 'llama.cpp':
            from engine_defaults import llama_launch_defaults
            llama_launch_defaults(self.root, params)
        if params['model_type'] == 'LLM':
            if (model.get('format') == 'GGUF') != (params.get('model_engine') == 'llama.cpp'):
                raise ValueError('GGUF 必须使用 llama.cpp；其他权重请选择对应引擎')
            if params.get('model_engine') == 'llama.cpp' and model.get('type') != 'llm':
                raise ValueError('视觉投影组件不能作为独立 LLM 启动')
        estimate = estimate_model(self.root, model, params)
        return {'uid':uid, 'parameters':params, 'estimated_gpu_gib':estimate['gpu_gib'], 'memory_estimate':estimate}

    def save_profile(self, mid, data):
        profile = self.prepare_profile(mid, data)
        uid = profile['uid']
        with self.lock:
            self.store.model(mid)
            cfg = deepcopy(self.config)
            old_profile = cfg['profiles'].get(mid,{})
            old_uid = old_profile.get('uid')
            native = self.native.current()
            if native and native.model_uid in (uid, old_uid):
                raise ValueError('请先停止原生 llama.cpp 模型再修改配置')
            if old_uid and (old_uid != uid or uses_vllm(old_profile) != uses_vllm(profile)):
                # Refresh live ownership before a change, including just after desktop restart.
                for name in ('xinference','vllm'):
                    live = self.check_backend(name,cfg['backends'][name])
                    service = live.get('service',{})
                    if any(m.get('id') == old_uid for m in live.get('models',[])) or (name == 'vllm' and service.get('managed') and service.get('uid') == old_uid):
                        raise ValueError('切换引擎或 UID 前请先停止模型')

            if any(j['state'] in {'queued','running','waiting'} and
                   (j['payload'].get('model_id') == mid or (old_uid and j['payload'].get('uid') == old_uid)) and
                   j['kind'] in {'load','unload','model_start','model_stop'} for j in self.store.jobs(1000)):
                raise ValueError('模型正在启停或排队，请等待任务结束后修改配置')
            if old_uid and old_uid != uid and any(m.get('id') == old_uid for m in self.backends.get('xinference', {}).get('models', [])):
                raise ValueError('运行中的模型不能修改 UID，请先停止模型')
            if any(k != mid and v['uid']==uid for k,v in cfg['profiles'].items()):
                raise ValueError('UID 已被另一个模型使用')
            old = cfg['profiles'].get(mid, {})
            owned = self.backends.get('vllm',{}).get('service',{})
            if owned.get('managed') and owned.get('uid') == old_uid and (old_uid != uid or uses_vllm(old) != uses_vllm(profile)):
                raise ValueError('切换引擎前请先停止 vLLM 进程')
            if any(m.get('id') == old_uid for name in ('xinference','vllm') for m in self.backends.get(name,{}).get('models',[])) and (old_uid != uid or uses_vllm(old) != uses_vllm(profile)):
                raise ValueError('切换引擎或 UID 前请先停止模型')
            presets = deepcopy(old.get('engine_profiles', {}))
            if old.get('parameters', {}).get('model_type') == 'LLM':
                presets[old['parameters']['model_engine']] = old['parameters']
                presets[profile['parameters']['model_engine']] = profile['parameters']
                profile['engine_profiles'] = presets
            cfg['profiles'][mid] = profile
            atomic_json(self.config_path,cfg)
            self.config = cfg

    def switch_engine(self, mid, engine):
        if engine not in {'vLLM','Transformers'}: raise ValueError('不支持的引擎')
        old = deepcopy(self.config['profiles'][mid])
        params = old.get('engine_profiles', {}).get(engine)
        if not params:
            params = dict(old['parameters'], model_engine=engine)
            if engine == 'vLLM':
                params.update(context_length=4096, request_limits=2, kv_cache_gib=1)
                params.pop('device',None)
            else:
                params.pop('kv_cache_gib',None)
        self.save_profile(mid, {'uid':old['uid'], 'parameters':params})

    def enqueue(self, kind, data):
        if kind not in {'scan','hash','load','unload','probe','backend_start','backend_stop','model_start','model_stop'}:
            raise ValueError('不支持的任务类型')
        if kind in {'backend_start','backend_stop'}:
            if data.get('backend') == 'vllm':
                raise ValueError('vLLM 随模型启停，请在模型页操作')
            self.services.validate(data.get('backend'))
            with self.lock:
                endpoint = self.config['backends'][data['backend']]['endpoint']
            if endpoint != f'http://127.0.0.1:{PORTS[data["backend"]]}':
                raise ValueError('本地启动/停止仅用于默认本机端口，请先恢复后端连接地址')
        if kind in {'hash','load','model_start'}:
            m = self.store.model(data.get('model_id'))
            if m['missing'] or not m['complete']: raise ValueError('文件缺失或分片不完整，请先完成下载并重新扫描')
        if kind == 'unload' and (not isinstance(data.get('uid'),str) or not data['uid']):
            raise ValueError('缺少运行模型 UID')
        if kind == 'load':
            if m.get('backend') == 'comfyui':
                raise ValueError('此模型套件请在 ComfyUI 工作流中使用各组件')
            with self.lock:
                if data['model_id'] not in self.config['profiles']: raise ValueError('请先填写该模型的本地启动配置')
        if kind in {'model_start','model_stop'}:
            m = self.store.model(data.get('model_id'))
            if m.get('backend') != 'comfyui' and data['model_id'] not in self.config['profiles']:
                raise ValueError('请先填写该模型的启动配置，保存后即可一键启停')
        # Prevent accidental repeated clicks creating concurrent duplicate mutations.
        with self.lock:
            if data.get('model_id'):
                self.store.model(data['model_id'])
            for job in self.store.jobs(1000):
                if job['state'] in {'queued','waiting','running'} and job['kind']==kind and job['payload']==data:
                    return job['id']
                if kind in {'model_start','model_stop'} and job['kind'] in {'model_start','model_stop','load'} and job['state'] in {'queued','waiting','running'} and job['payload'].get('model_id') == data.get('model_id'):
                    raise ValueError('该模型已有启停任务，请等待完成')
            return self.store.create_job(kind,data)

    def deletion_ready(self, model):
        with self.store.connect() as db:
            active = db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','waiting','running') LIMIT 1").fetchone()
        if active:
            raise ValueError('工作台有未完成任务，请等待完成或取消排队后再删除')
        native = self.native.current()
        if native and self.config['profiles'].get(model['id'],{}).get('uid') == native.model_uid:
            raise ValueError('请先停止原生 llama.cpp 模型')
        assert_stopped(self, model)

    def preview_delete(self, mid):
        with self.lock:
            model = self.store.model(mid)
            if model.get('model_root'):
                raise ValueError('额外模型根目录中的文件不支持删除')
            self.deletion_ready(model)
            plan = deletion_plan(self.root, model)
            now = time.monotonic()
            self.delete_previews = {k:v for k,v in self.delete_previews.items() if v[0] > now}
            nonce = secrets.token_urlsafe(32)
            self.delete_previews[nonce] = (now + 300, plan)
            return {**plan, 'confirmation_token':nonce}

    def delete_model(self, data):
        with self.lock:
            preview = self.delete_previews.get(data.get('confirmation_token'))
            if not preview or preview[0] < time.monotonic():
                raise ValueError('删除确认已过期或无效，请重新打开删除窗口')
            plan = preview[1]
            if data.get('model_id') != plan['model_id'] or data.get('confirmation_name') != plan['name']:
                raise ValueError('请输入完整且完全一致的模型名称以确认删除')
            model = self.store.model(plan['model_id'])
            self.deletion_ready(model)
            if deletion_plan(self.root, model) != plan:
                raise ValueError('文件或共享关系已变化，请重新打开删除窗口')
            del self.delete_previews[data['confirmation_token']]
            # The lock serializes all job submissions; no worker job can be
            # active here. The audit row starts running, never worker-claimable.
            jid = secrets.token_hex(16)
            now = time.time()
            with self.store.connect() as db:
                db.execute("INSERT INTO jobs (id,kind,state,payload,created,updated) VALUES (?,'model_delete','running',?,?,?)",
                           (jid, json.dumps({'model_id':model['id'], 'name':model['name']}), now, now))
            try:
                remove_files(self.root, plan)
                cfg = deepcopy(self.config)
                cfg['profiles'].pop(model['id'], None)
                atomic_json(self.config_path, cfg)
                self.config = cfg
                with self.store.connect() as db:
                    db.execute('DELETE FROM models WHERE id=?', (model['id'],))
                models, warnings = self.rescan()
                result = {**plan, 'job_id':jid, 'warnings':warnings}
                self.store.update_job(jid, 'succeeded', '模型文件和启动配置已删除，共用组件已保留', result)
                return result
            except Exception as exc:
                self.store.update_job(jid, 'failed', '删除未完成，请重新扫描核对剩余文件：'+str(exc), plan)
                raise

    def wait_for_admission_sample(self):
        # Jobs load serially. A new sample includes earlier models' actual usage;
        # do not subtract their estimates or reserve the system floor again.
        after = time.time()
        deadline = time.monotonic() + 30
        while self.telemetry.sample.get('ts', 0) <= after:
            if self.stop.wait(.1):
                raise RuntimeError('管理器正在退出，取消加载')
            if time.monotonic() >= deadline:
                raise ValueError('等待新的内存采样超时，暂不执行加载')

    def worker_loop(self):
        while not self.stop.is_set():
            job = self.store.claim()
            if not job:
                self.stop.wait(.5)
                continue
            try:
                if job['kind'] in {'load', 'model_start'}:
                    self.wait_for_admission_sample()
                result = self.execute(job)
                if result is not None:
                    self.store.update_job(job['id'],'succeeded','已完成',result)
            except Exception as exc:
                logging.exception('job %s %s',job['id'],job['kind'])
                self.store.update_job(job['id'],'failed',str(exc)[:1500])

    def rescan(self):
        with self.lock:
            roots = self.config['extra_model_roots']
        models, warnings = scan(self.root, extra_roots=roots)
        with self.lock:
            # A settings change already queued a scan of the new directories.
            if roots == self.config['extra_model_roots']:
                self.store.replace_inventory(models, roots)
        return models, warnings

    def execute(self, job):
        kind, p = job['kind'],job['payload']
        def report(label):
            self.store.record_step(job['id'], label)
        if kind == 'scan':
            models,warnings = self.rescan()
            return {'found':sum(not m['missing'] for m in models),'warnings':warnings[:30]}
        if kind == 'hash':
            m = self.store.model(p['model_id'])
            def report(percent):
                self.store.update_job(job['id'], 'running', f'正在校验文件 · {percent}%', percent=percent)
            m['sha256'] = hash_model(self.root, m, report)
            self.store.save_model(m)
            return m['sha256']
        with self.lock:
            cfg = deepcopy(self.config)
        if kind in {'model_start','model_stop'}:
            return self.execute_model_control(job, cfg)
        if kind == 'load' and uses_vllm(cfg['profiles'].get(p.get('model_id'),{})):
            return self.execute_model_control(dict(job,kind='model_start'),cfg)
        if kind in {'backend_start','backend_stop'}:
            name = p['backend']
            backend = cfg['backends'][name]
            current = self.check_backend(name, {**backend, 'enabled':True})
            if kind == 'backend_start':
                if current['online']:
                    return {'already_online':True}
                self.services.start(name)
                started = time.monotonic()
                deadline = started + (900 if name == 'xinference' else 120)
                next_update = started
                while time.monotonic() < deadline:
                    current = self.check_backend(name, {**backend, 'enabled':True})
                    with self.lock: self.backends[name] = current
                    if current['online']: return current
                    if not self.services.status(name)['managed']:
                        raise RuntimeError('后端启动后退出，请查看 data/' + name + '.log')
                    now = time.monotonic()
                    if now >= next_update and not job.get('model_admission'):
                        self.store.update_job(job['id'], 'running', f'正在等待 {name} API 就绪（{int(now-started)} 秒）')
                        next_update = now + 5
                    if self.stop.wait(1): break
                raise RuntimeError('后端尚未就绪，请查看日志；进程保留运行，可再次检查连接')
            if current.get('models') or current.get('managed_models') or current.get('running') or current.get('pending'):
                raise ValueError('后端仍有模型或任务，请先卸载模型、完成或清空任务')
            # Fail closed if the owned engine is alive but its workload cannot be inspected.
            if not current['online'] and self.services.status(name)['phase'] == 'running':
                raise ValueError('后端 API 无响应，无法确认任务状态；请检查日志后处理')
            result = self.services.stop(name)
            with self.lock: self.backends[name] = self.check_backend(name, backend)
            return result
        if kind == 'probe':
            results = {k:self.check_backend(k,v) for k,v in cfg['backends'].items()}
            with self.lock: self.backends = results
            return results
        direct = kind == 'load' and self.native.selected(cfg['profiles'].get(p.get('model_id'), {}))
        backend = cfg['backends']['xinference']
        if not direct and not backend['enabled']: raise ValueError('Xinference 连接已停用')
        endpoint = backend['endpoint']
        api_key = None if direct else self.backend_key('xinference',endpoint)
        if kind == 'unload':
            result = adapters.unload(endpoint,p['uid'],api_key=self.management_key(endpoint))
            status = adapters.probe('xinference',endpoint,api_key=api_key)
            if any(m.get('id')==p['uid'] for m in status['models']):
                raise RuntimeError('后端已接收卸载，但模型仍在列表；请刷新后核对')
            return {'response':result, 'verified_absent_from_model_list':True}
        if kind == 'load':
            m = self.store.model(p['model_id'])
            profile = cfg['profiles'][m['id']]
            report('正在核对启动配置、模型路径与文件元数据')
            profile = self.prepare_profile(m['id'], profile)
            path = model_path(self.root, m['path'])
            if not path.exists(): raise ValueError('本地模型路径无效')
            for f in m['files']:
                fp = model_path(self.root, f['path'])
                if not fp.is_file(): raise ValueError('模型文件已缺失，请重新扫描')
                stat = fp.stat()
                if (stat.st_size,stat.st_mtime_ns)!=(f['bytes'],f['mtime_ns']): raise ValueError('模型仍在下载或文件已变化，请重新扫描')
            report(f"已核对 {len(m['files'])} 个文件的大小和修改时间，正在检查模型 UID")
            live = {'models':[]} if direct else adapters.probe('xinference',endpoint,api_key=api_key)
            if any(item.get('id')==profile['uid'] for item in live['models']):
                raise ValueError('该 UID 已在后端运行；请先卸载或核对配置')
            report('UID 可用，正在核对内存预算')
            llama = profile['parameters'].get('model_engine') == 'llama.cpp'
            system_reserve = cfg.get('reserve_system_gib', 16)
            estimate = profile['memory_estimate']
            if llama:
                # The GPU headroom is an allocation-capacity reserve, not a
                # second Windows commit reservation. Use one telemetry sample.
                sample = self.telemetry.sample
                physical_reserve, commit_reserve = llamacpp_backend.loading_reserves(system_reserve)
                wait_message = check_load_budget(
                    sample, profile['estimated_gpu_gib'], cfg['reserve_gpu_gib'], physical_reserve,
                    gpu_included_headroom_gib=estimate['gpu_included_headroom_gib'],
                    host_loading_gib=estimate['host_loading_gib'])
                if not wait_message:
                    wait_message = check_commit_budget(sample, estimate['commit_gib'], commit_reserve)
            elif profile['parameters'].get('n_gpu', 'auto') is not None:
                wait_message = check_load_budget(self.telemetry.sample, profile['estimated_gpu_gib'],
                                                 cfg['reserve_gpu_gib'], system_reserve, estimate['commit_gib'])
            else:
                wait_message = check_commit_budget(self.telemetry.sample, estimate['commit_gib'], system_reserve)
            if wait_message:
                self.store.update_job(job['id'], 'waiting', wait_message)
                self.stop.wait(5)
                return None
            if not self.store.begin_load(job['id']):
                return None
            report('加载预算已通过，正在向后端提交请求')
            if direct:
                report('启动独立 llama-server · 127.0.0.1:18083')
                return self.native.start(profile, path, system_reserve)
            if llama:
                result = llamacpp_backend.launch(self.root, endpoint, profile, path,
                                                self.management_key(endpoint), report,
                                                system_reserve_gib=system_reserve)
            else:
                result = adapters.launch(endpoint,profile,path,api_key=self.management_key(endpoint))
            report('加载请求已返回，正在核对后端模型列表')
            deadline = time.monotonic()+60
            while time.monotonic()<deadline:
                live = adapters.probe('xinference',endpoint,api_key=api_key)
                if any(item.get('id')==profile['uid'] for item in live['models']):
                    report(f"已确认 UID {profile['uid']} 在线")
                    return {'response':result,'verified_in_model_list':True,'note':'已核对后端模型列表；未执行推理质量或性能测试'}
                if self.stop.wait(2): break
            raise RuntimeError('加载请求已发出，但未在后端列表确认；请检查后端，勿直接重复提交')
        raise ValueError('未知任务')

    def execute_model_control(self, job, cfg):
        m = self.store.model(job['payload']['model_id'])
        def report(label):
            self.store.record_step(job['id'], label)
        stopping = job['kind'] == 'model_stop'
        profile = cfg['profiles'].get(m['id'],{})
        if self.native.selected(profile):
            if stopping:
                return self.native.stop(profile['uid'])
            return self.execute(dict(job, kind='load'))
        if uses_vllm(profile):
            if not cfg['backends']['vllm']['enabled']: raise ValueError('vLLM 连接已停用')
            try:
                if stopping: return self.vllm.stop(profile['uid'])
                report('正在检查 vLLM 在线模型与 UID')
                live_vllm = self.vllm.status()
                if any(x.get('id') == profile['uid'] for x in live_vllm.get('models',[])):
                    report(f"已确认 UID {profile['uid']} 在线，复用当前实例")
                    return {'already_in_state':True}
                report('正在核对启动参数、文件路径、大小和修改时间')
                profile = self.prepare_profile(m['id'],profile)
                for f in m['files']:
                    path = model_path(self.root, f['path'])
                    if not path.is_file() or (path.stat().st_size,path.stat().st_mtime_ns)!=(f['bytes'],f['mtime_ns']):
                        raise ValueError('模型文件已变化，请重新扫描')
                report(f"启动配置及 {len(m['files'])} 个文件检查通过，正在检查 UID 冲突")
                existing = self.check_backend('xinference',cfg['backends']['xinference'])
                if any(x.get('id') == profile['uid'] for x in existing.get('models',[])):
                    raise ValueError('该模型仍在 Transformers 运行，请先停止后再切换引擎')
                report('未发现 UID 冲突，正在核对系统提交余量与 GPU 预算')
                sample = self.telemetry.sample
                wait_message = check_commit_budget(sample, profile['memory_estimate']['commit_gib'], reserve_gib=0)
                if not wait_message:
                    wait_message = check_load_budget(sample, profile['estimated_gpu_gib'],
                                                     cfg['reserve_gpu_gib'], cfg.get('reserve_system_gib', 16))
                if wait_message:
                    self.store.update_job(job['id'],'waiting',wait_message)
                    self.stop.wait(5)
                    return None
                if not self.store.begin_load(job['id']):
                    return None
                report('系统提交余量与 GPU 预算检查通过')
                return self.vllm.start(m,profile,report)
            finally:
                with self.lock: self.backends['vllm'] = self.vllm.status()
        backend_name = m.get('backend', 'xinference')
        backend = cfg['backends'][backend_name]
        if not backend['enabled']:
            raise ValueError('目标后端连接已停用，请先在设置中启用')
        if not stopping:
            report('正在检查模型组件和本地文件')
            if m['missing'] or not m['complete']:
                raise ValueError('模型组件缺失，请重新扫描')
            for f in m['files']:
                path = model_path(self.root, f['path'])
                if not path.is_file():
                    raise ValueError('模型文件缺失，请重新扫描')
                stat = path.stat()
                if (stat.st_size, stat.st_mtime_ns) != (f['bytes'], f['mtime_ns']):
                    raise ValueError('模型文件已变化，请重新扫描')
            report(f"已核对 {len(m['files'])} 个文件，正在检查后端连接")
        current = self.check_backend(backend_name, backend)
        if not current['online']:
            if stopping:
                raise ValueError('后端未连接，无法确认卸载结果')
            if backend['endpoint'] != f'http://127.0.0.1:{PORTS[backend_name]}':
                raise ValueError('请先启动自定义地址的推理后端')
            self.execute({'id':job['id'], 'kind':'backend_start', 'model_admission':not stopping, 'payload':{'backend':backend_name}})
        try:
            if backend_name == 'comfyui':
                live = adapters.probe('comfyui', backend['endpoint'])
                registered = any(item['id'] == m['id'] for item in live.get('managed_models', []))
                if not stopping and not registered:
                    estimate = estimate_model(self.root, m)
                    wait_message = check_load_budget(self.telemetry.sample, estimate['gpu_gib'],
                                                     cfg['reserve_gpu_gib'], cfg.get('reserve_system_gib', 16), estimate['commit_gib'],
                                                     commit_includes_gpu_reserve=estimate.get('commit_includes_gpu_reserve', False),
                                                     gpu_included_headroom_gib=estimate.get('gpu_included_headroom_gib', 0))
                    if wait_message:
                        self.store.update_job(job['id'], 'waiting', wait_message)
                        self.stop.wait(5)
                        return None
                if not stopping and not self.store.begin_load(job['id']):
                    return None
                if not stopping and not registered:
                    report('ComfyUI 内存预算检查通过')
                return run_comfy(backend['endpoint'], m, self.stop, self.root, stopping, report)
            profile = cfg['profiles'][m['id']]
            live = adapters.probe('xinference', backend['endpoint'], api_key=self.backend_key('xinference', backend['endpoint']))
            registered = any(item['id'] == profile['uid'] for item in live['models'])
            if registered == (not stopping):
                report('后端模型列表已符合请求状态')
                return {'already_in_state':True}
            return self.execute({'id':job['id'], 'kind':'unload' if stopping else 'load',
                'payload': {'uid':profile['uid']} if stopping else {'model_id':m['id']}})
        finally:
            refreshed = self.check_backend(backend_name, backend)
            with self.lock:
                self.backends[backend_name] = refreshed

class Handler(BaseHTTPRequestHandler):
    server_version = 'AIModelDesk/0.10.1'

    @property
    def app(self): return self.server.app

    def log_message(self, fmt, *args):
        logging.info('%s %s',self.address_string(),fmt % args)

    def local_request(self):
        allowed = {f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
        if self.headers.get('Host') not in allowed:
            raise PermissionError('Host 不在本地允许列表')
        origin = self.headers.get('Origin')
        if origin and origin not in {'http://'+h for h in allowed}:
            raise PermissionError('不接受跨站请求')

    def send(self, status, data, content_type='application/json; charset=utf-8', extra=None):
        if not isinstance(data,bytes): data = json.dumps(data,ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        try:
            self.local_request()
            path = urlsplit(self.path).path
            if path == '/api/state': return self.send(200,self.app.snapshot())
            if path == '/api/llm/metrics': return self.send(200,self.app.llama_monitor.snapshot)
            if path == '/api/history': return self.send(200,self.app.store.history())
            if path == '/api/health': return self.send(200,{'ok':True,'version':'0.10.1'})
            if path == '/api/export':
                return self.send(200,{'models':self.app.store.models(),'jobs':self.app.store.jobs(),'hardware':self.app.telemetry.hardware},extra={'Content-Disposition':'attachment; filename="model-desk-export.json"'})
            static = {'/':'index.html','/app.js':'app.js','/language.js':'language.js','/en.json':'en.json','/launch-editor.js':'launch-editor.js','/style.css':'style.css'}.get(path)
            if static:
                data = (WEB/static).read_bytes()
                return self.send(200,data,(mimetypes.guess_type(static)[0] or 'text/plain')+'; charset=utf-8')
            self.send(404,{'error':'未找到'})
        except PermissionError as exc: self.send(403,{'error':str(exc)})
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception:
            logging.exception('GET')
            self.send(500,{'error':'服务错误，请查看 data/manager.log'})

    def do_POST(self):
        try:
            self.local_request()
            if not secrets.compare_digest(self.headers.get('X-Desk-Token',''),self.app.token):
                raise PermissionError('操作令牌无效，请刷新页面')
            if self.headers.get('Content-Type','').split(';')[0] != 'application/json':
                raise ValueError('请求必须使用 application/json')
            size = int(self.headers.get('Content-Length','0'))
            if not 0 < size <= 65536: raise ValueError('请求大小必须为 1–65536 字节')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data,dict): raise ValueError('请求必须是 JSON 对象')
            path = urlsplit(self.path).path
            if path == '/api/voice-design/open':
                model = self.app.store.model(data['model_id'])
                if not model or model.get('backend') != 'qwen_tts_gui' or model.get('missing') or not model.get('complete'):
                    raise ValueError('语音模型文件不完整，请重新扫描模型库')
                exe = self.app.root/'tools/backends/qwen3-tts-gguf/windows-vulkan-v0.2/Qwen3-TTS-GUI.exe'
                if not exe.is_file():
                    raise ValueError('找不到语音界面程序：'+str(exe))
                subprocess.Popen([str(exe)], cwd=exe.parent, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self.send(200, {'ok':True})
            if path == '/api/tools/lora/open':
                # Ensure LoRA Studio server is running and return its URL
                workspace = self.app.root
                launch_py = workspace / 'tools' / 'lora-studio' / 'launch.py'
                python_exe = workspace / 'tools' / 'python' / 'python.exe'
                env = os.environ.copy()
                env['LORA_STUDIO_WORKSPACE'] = str(workspace)
                # Windows hidden window flag
                creationflags = 0
                if os.name == 'nt':
                    creationflags = 0x08000000  # CREATE_NO_WINDOW
                try:
                    result = subprocess.check_output(
                        [str(python_exe), str(launch_py), '--ensure'],
                        env=env,
                        cwd=str(workspace),
                        timeout=25,
                        creationflags=creationflags,
                        stderr=subprocess.STDOUT)
                except subprocess.CalledProcessError as e:
                    raise ValueError('LoRA Studio 启动失败：' + e.output.decode('utf-8', errors='ignore'))
                except subprocess.TimeoutExpired:
                    raise ValueError('LoRA Studio 启动超时，请检查端口或日志 data/lora-studio/launch.log')
                resp = json.loads(result)
                return self.send(200, {'url': resp.get('url')})
            if path == '/api/jobs/clear':
                return self.send(200, {'deleted':self.app.store.clear_finished_jobs()})
            if path == '/api/jobs/cancel-pending':
                return self.send(200, {'running':self.app.store.cancel_pending()})
            if path == '/api/jobs': return self.send(202,{'id':self.app.enqueue(data['kind'],data.get('payload',{}))})
            if path == '/api/models/delete-preview':
                return self.send(200, self.app.preview_delete(data['model_id']))
            if path == '/api/models/delete':
                return self.send(200, self.app.delete_model(data))
            if path == '/api/jobs/cancel': self.app.store.cancel(data['id'])
            elif path == '/api/settings':
                return self.send(200, {'ok':True, 'extra_model_roots':self.app.save_settings(data)})
            elif path == '/api/profile': self.app.save_profile(data['model_id'],data)
            elif path == '/api/profile/engine': self.app.switch_engine(data['model_id'],data['engine'])
            elif path == '/api/profile/api-key':
                profile = self.app.config['profiles'].get(data.get('model_id'), {})
                if self.app.native.selected(profile):
                    process = self.app.native.current()
                    if not process or process.model_uid != profile['uid']:
                        raise ValueError('请先启动该 GGUF 模型')
                    return self.send(200, dict(endpoint=native_server.ENDPOINT, api_key=process._native_key))
                endpoint = self.app.config['backends']['xinference']['endpoint']
                key = self.app.backend_key('xinference', endpoint)
                return self.send(200, {'endpoint': endpoint, 'api_key': key or ''})
            elif path == '/api/profile/preview':
                profile = self.app.prepare_profile(data['model_id'],data)
                model = self.app.store.model(data['model_id'])
                return self.send(200, adapters.launch_payload(profile, self.app.root/model['path'], root=self.app.root))
            elif path == '/api/profile/estimate':
                return self.send(200, self.app.prepare_profile(data['model_id'],data)['memory_estimate'])
            elif path == '/api/profile/ngram-check':
                model = self.app.store.model(data['model_id'])
                return self.send(200, {'warning':gpu_placement_warning(self.app.root, model)})
            elif path == '/api/shutdown':
                self.send(200,{'ok':True})
                self.app.stop.set()
                threading.Thread(target=self.server.shutdown,daemon=True).start()
                return
            else: return self.send(404,{'error':'未找到'})
            self.send(200,{'ok':True})
        except PermissionError as exc: self.send(403,{'error':str(exc)})
        except (ValueError,KeyError,TypeError) as exc: self.send(400,{'error':str(exc)})
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception:
            logging.exception('POST')
            self.send(500,{'error':'服务错误，请查看 data/manager.log'})

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--root',type=Path,default=ROOT)
    args = parser.parse_args()
    args.root.mkdir(parents=True,exist_ok=True)
    (args.root/'data').mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO,handlers=[RotatingFileHandler(args.root/'data'/'manager.log',maxBytes=2*1024*1024,backupCount=3,encoding='utf-8')],format='%(asctime)s %(levelname)s %(message)s')
    # Bind before opening persistent state: a second instance must not alter jobs.
    server = ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    server.daemon_threads = True
    server.app = App(args.root)
    server.app.start()
    print(f'AI Model Desk http://127.0.0.1:{args.port}',flush=True)
    try: server.serve_forever(poll_interval=.3)
    except KeyboardInterrupt: pass
    finally:
        server.app.stop.set()
        server.server_close()

if __name__ == '__main__': main()
