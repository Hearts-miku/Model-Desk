"""Read local llama-server slots. Keep only numeric samples, never prompt text."""
import http.client
import json
import re

import time



class Speeds:
    """One continuous series per server. Retire each request only once."""
    final = re.compile(rb'slot print_timing: id\s+(\d+) \| task (\d+) \|\s+(prompt )?eval time\s*=.*?/\s*(\d+) tokens')

    def __init__(self):
        self.at = None
        self.curve = []
        self.prefill_curve = []
        self.prefill_window = []
        self.seen = {}

    def update(self, slots, lines, now):
        # Slot snapshots and the log can overlap. Count only the increase
        # for each (slot, task), including short tasks between two samples.
        delta = [0, 0]
        observed = {}
        for s in slots:
            if s['is_processing']:
                # Already excludes reused KV cache. n_prompt_tokens also
                # includes generated tokens and must not be used here.
                observed[s['id'], s['id_task'], 1] = s.get('n_prompt_tokens_processed') or 0
                token = s['next_token']
                if isinstance(token, list):
                    if not token:
                        continue
                    token = token[0]
                observed[s['id'], s['id_task'], 0] = token['n_decoded']
        for i, task, prompt, n in self.final.findall(lines):
            key = int(i), int(task), int(bool(prompt))
            observed[key] = max(observed.get(key,0),int(n))
        for key,n in observed.items():
            previous = self.seen.get(key,(0,now))[0]
            delta[key[2]] += max(0,n-previous)
            self.seen[key] = max(n,previous), now
        self.seen = {k:v for k,v in self.seen.items() if now-v[1]<60}
        speed = prefill = None
        if self.at is not None and now>self.at:
            speed = round(delta[0]/(now-self.at), 2)
            # Weight by elapsed time, including only the overlapping part
            # of the oldest interval when sampling drifts across the cutoff.
            cutoff = now - 4.0
            self.prefill_window.append((self.at, now, delta[1]))
            while self.prefill_window[0][1] <= cutoff:
                self.prefill_window.pop(0)
            start = max(cutoff, self.prefill_window[0][0])
            total = sum(n * (b-max(a,start))/(b-a)
                        for a,b,n in self.prefill_window)
            prefill = round(total/(now-start), 2)
            self.prefill_curve = (self.prefill_curve+[prefill])[-60:]
            self.curve = (self.curve+[speed])[-60:]
        self.at = now
        return [dict(speed=speed,curve=self.curve,prefill=prefill,prefill_curve=self.prefill_curve)]


def inventory(backends):
    models = {}
    for backend in ('xinference','vllm'):
        state = backends.get(backend,{})
        if not state.get('online'):
            continue
        for item in state.get('models') or []:
            uid = item.get('id')
            if not uid or (item.get('model_type') or 'LLM').upper() != 'LLM':
                continue
            label = item.get('model_name') or uid
            if label.lower().startswith('qwen'):
                label = 'Qwen'+label[4:]
            size = str(item.get('model_size_in_billions') or '').replace('_','.')
            if size and not re.search(r'\d+b\b',label,re.I):
                label += '-'+size+'B'
            models.setdefault(uid,dict(model=uid,label=label,engine=item.get('model_engine') or backend))
    return models


def discover(root, models):
    folder = root/'data/llamacpp-native'
    sources = {}
    for path in folder.glob('model-*.json'):
        try:
            rec = json.loads(path.read_text('utf8'))
            uid = rec['uid']
            if uid not in models or models[uid]['engine'].lower() != 'llama.cpp':
                continue
            actor = int(rec['actor_pid'])
            match = re.fullmatch(r'http://127\.0\.0\.1:(\d+)',rec['endpoint'])
            key = root/'configs/private'/f'llama-native-{actor}.key'
            if not match or not key.exists() or path.name != f'model-{actor}.json':
                continue
            log = folder/(f'server-{actor}.log' if rec.get('isolated_log') else 'server.log')
            source = (float(rec['started']), int(match[1]), key, log)
            if uid not in sources or source[0] > sources[uid][0]:
                sources[uid] = source
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sources


class Sampler:
    def __init__(self, source):
        self.source = source
        self.speeds = Speeds()
        self.pos = None

    def sample(self, shared):
        _, port, key, log = self.source
        conn = http.client.HTTPConnection('127.0.0.1',port,timeout=.8)
        try:
            conn.request('GET','/slots',headers={'Authorization':'Bearer '+key.read_text().strip()})
            res = conn.getresponse()
            if res.status != 200:
                raise ValueError('slots unavailable')
            slots = json.load(res)
        finally:
            conn.close()
        now = time.monotonic()
        lines = b''
        if log.exists():
            size = log.stat().st_size
            if self.pos is None or size < self.pos:
                self.pos = max(0,size-65536)
            if shared:
                self.pos = size
            elif size > self.pos:
                with log.open('rb') as f:
                    f.seek(self.pos)
                    lines, sep, _ = f.read().rpartition(b'\n')
                    self.pos += len(lines)+len(sep)
        return self.speeds.update(slots,lines,now)


class LlamaMonitor:
    def __init__(self, root, stop, backends):
        self.root, self.stop, self.backends = root, stop, backends
        self.samplers = {}
        self.samples = {}

    @property
    def snapshot(self):
        models = inventory(self.backends())
        rows = []
        for uid, model in models.items():
            samples = self.samples.get(uid)
            if samples:
                rows.extend({**model, **r} for r in samples)
            else:
                rows.append(dict(**model,speed=None,curve=[],prefill=None,prefill_curve=[]))
        return dict(model=next(iter(models)) if len(models)==1 else '', rows=rows)

    def refresh(self):
        sources = discover(self.root,inventory(self.backends()))
        logs = [s[-1] for s in sources.values()]
        samples, samplers = {}, {}
        for uid, source in sources.items():
            sampler = self.samplers.get(uid)
            if not sampler or sampler.source != source:
                sampler = Sampler(source)
            samplers[uid] = sampler
            try:
                samples[uid] = sampler.sample(logs.count(source[-1])>1)
            except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, IndexError):
                continue
        self.samples, self.samplers = samples, samplers

    def run(self):
        while not self.stop.is_set():
            tick = time.monotonic()
            self.refresh()
            self.stop.wait(max(.1,1-(time.monotonic()-tick)))
