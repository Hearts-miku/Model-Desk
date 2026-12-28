"""Local model inventory and persistent task state. Python standard library only."""
from __future__ import annotations
import hashlib
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
from model_suites import COMPONENT_DIRS, group_comfy_suites
from model_roots import active_roots, model_path

KINDS = {"llm", "vision", "image", "video", "audio", "embedding", "rerank", "unknown"}
WEIGHTS = {".gguf", ".safetensors", ".bin", ".pt", ".pth", ".onnx", ".ckpt"}
SKIP = {"tools", "manager", "data", "configs", "cache", ".git", "__pycache__", ".venv", "node_modules"}

def is_vision_projector(path):
    name = str(path).replace('\\', '/').rsplit('/', 1)[-1]
    return bool(re.match(r'^mmproj(?:[-_.].*)?\.gguf$', name, re.I))

def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False

def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default

def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)

class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS models (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
                    payload TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
                    message TEXT NOT NULL DEFAULT '', result TEXT);
                CREATE TABLE IF NOT EXISTS samples (ts REAL PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS job_steps (
                    job_id TEXT NOT NULL, label TEXT NOT NULL, ts REAL NOT NULL,
                    PRIMARY KEY(job_id,label));
            ''')
            if 'percent' not in {r['name'] for r in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN percent INTEGER')
            db.execute("UPDATE jobs SET state='interrupted', message='管理程序重启；请先核对后端状态，再重新提交任务', updated=? WHERE state IN ('running','waiting','queued')", (time.time(),))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def models(self):
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT payload FROM models")]

    def model(self, mid):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM models WHERE id=?", (mid,)).fetchone()
        if not row:
            raise ValueError("模型不在本地目录索引中，请先扫描")
        return json.loads(row[0])

    def save_model(self, model):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO models VALUES (?,?)", (model['id'], json.dumps(model, ensure_ascii=False)))

    def replace_inventory(self, models, extra_roots=None):
        old = {m['id']: m for m in self.models()}
        represented = {f['path'] for m in models for f in m['files']}
        represented.update(c['path'] for m in models for c in m.get('components', []))
        for m in models:
            prev = old.pop(m['id'], {})
            # Integrity results remain valid only for the exact size/mtime file set.
            if prev.get('signature') == m['signature'] and prev.get('sha256'):
                m['sha256'] = prev['sha256']
        for m in old.values():
            if extra_roots is not None and m.get('model_root') and m['model_root'] not in extra_roots:
                continue
            # Auxiliary GGUFs from older scans must not return as missing models.
            if is_vision_projector(m.get('path', '')) or m.get('component_role') == 'vision_projector':
                continue
            # Retire directory records superseded by suites or per-file components.
            if m['files'] and all(f['path'] in represented for f in m['files']):
                continue
            m['missing'] = True
            models.append(m)
        with self.connect() as db:
            db.execute("DELETE FROM models")
            db.executemany("INSERT INTO models VALUES (?,?)", [(m['id'], json.dumps(m, ensure_ascii=False)) for m in models])

    def create_job(self, kind, payload):
        jid = uuid.uuid4().hex
        now = time.time()
        with self.connect() as db:
            db.execute("INSERT INTO jobs (id,kind,state,payload,created,updated) VALUES (?,?,'queued',?,?,?)", (jid, kind, json.dumps(payload), now, now))
        return jid

    def update_job(self, jid, state, message='', result=None, percent=None):
        with self.connect() as db:
            now = time.time()
            changed = db.execute("UPDATE jobs SET state=?,message=?,result=?,percent=COALESCE(?,percent),updated=? WHERE id=? AND state NOT IN ('cancelled','succeeded','failed','interrupted')", (state, message, json.dumps(result, ensure_ascii=False), 100 if state == 'succeeded' else percent, now, jid)).rowcount
            if changed and state == 'waiting' and message:
                db.execute("INSERT INTO job_steps SELECT ?,?,? WHERE NOT EXISTS (SELECT 1 FROM job_steps WHERE job_id=? AND label LIKE '等待资源：%')", (jid, '等待资源：'+message, now, jid))

    def clear_finished_jobs(self):
        # Lock both deletes together so concurrent worker updates cannot leave steps behind.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            terminal = "state IN ('succeeded','failed','cancelled','interrupted')"
            db.execute(f"DELETE FROM job_steps WHERE job_id IN (SELECT id FROM jobs WHERE {terminal})")
            return db.execute(f"DELETE FROM jobs WHERE {terminal}").rowcount

    def jobs(self, limit=100):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
            steps = {}
            for step in db.execute("SELECT job_id,label,ts FROM job_steps WHERE job_id IN (SELECT id FROM jobs ORDER BY created DESC LIMIT ?) ORDER BY rowid", (limit,)):
                steps.setdefault(step['job_id'], []).append({'ts':step['ts'], 'label':step['label']})
        return [{**dict(r), 'steps':steps.get(r['id'], []), 'payload': json.loads(r['payload']), 'result': json.loads(r['result']) if r['result'] else None} for r in rows]

    def record_step(self, jid, label):
        now = time.time()
        with self.connect() as db:
            # Admission retries repeat checks. Keep their first observation only.
            added = db.execute("INSERT OR IGNORE INTO job_steps SELECT id,?,? FROM jobs WHERE id=? AND state IN ('waiting','running')", (label, now, jid)).rowcount
            if added:
                db.execute("UPDATE jobs SET message=?,updated=? WHERE id=?", (label, now, jid))

    def claim(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Unload jobs may pass a load waiting for memory.
            row = db.execute("SELECT * FROM jobs WHERE state IN ('queued','waiting') ORDER BY CASE WHEN kind IN ('unload','model_stop') THEN 0 WHEN state='waiting' THEN 2 ELSE 1 END, created LIMIT 1").fetchone()
            if not row:
                return None
            # One worker owns admission checks; keep loads cancellable until
            # the atomic begin_load transition immediately before dispatch.
            state = 'waiting' if row['kind'] in ('load', 'model_start') else 'running'
            stages = {'scan':'正在扫描模型目录', 'hash':'正在校验文件', 'probe':'正在检查后端连接',
                      'backend_stop':'正在停止后端', 'backend_start':'正在启动后端',
                      'unload':'正在卸载模型', 'model_stop':'正在停止模型'}
            message = row['message'] or stages.get(row['kind'], '正在检查加载条件')
            db.execute("UPDATE jobs SET state=?,message=?,updated=? WHERE id=?", (state, message, time.time(), row['id']))
            return {**dict(row), 'payload': json.loads(row['payload'])}

    def begin_load(self, jid):
        with self.connect() as db:
            return bool(db.execute("UPDATE jobs SET state='running',message='正在加载模型',updated=? WHERE id=? AND state IN ('queued','waiting')", (time.time(), jid)).rowcount)

    def cancel_pending(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET state='cancelled',message='退出管理器，已取消未执行任务',updated=? WHERE state IN ('queued','waiting')", (time.time(),))
            return db.execute("SELECT COUNT(*) FROM jobs WHERE state='running'").fetchone()[0]

    def cancel(self, jid):
        with self.connect() as db:
            cur = db.execute("UPDATE jobs SET state='cancelled',message='已取消',updated=? WHERE id=? AND state IN ('queued','waiting')", (time.time(), jid))
        if not cur.rowcount:
            raise ValueError("只能取消排队或等待资源的任务；运行中的操作请等待结果")

    def add_sample(self, sample):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO samples VALUES (?,?)", (sample['ts'], json.dumps(sample)))
            db.execute("DELETE FROM samples WHERE ts < ?", (time.time() - 7 * 86400,))

    def history(self):
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM samples ORDER BY ts DESC LIMIT 240").fetchall()
        return [json.loads(r[0]) for r in reversed(rows)]

def kind_for(path: Path, config: dict, meta: dict):
    if meta.get('type') in KINDS:
        return meta['type']
    parts = {p.lower() for p in path.parts}
    for kind in ('embedding', 'rerank', 'video', 'audio', 'image', 'vision', 'llm'):
        if kind in parts or kind + 's' in parts:
            return kind
    if 'vision_config' in config:
        return 'vision'
    if config.get('_class_name', '').endswith('Pipeline'):
        return 'image'
    if config.get('model_type'):
        return 'llm'
    return 'unknown'

VOICE_DIR = Path("shared/audio/Qwen--Qwen3-TTS-12Hz-1.7B-VoiceDesign-GGUF")
VOICE_COMPONENTS = {
    "qwen3_tts_talker.q5_k.gguf": "语音生成主模型",
    "qwen3_tts_predictor.q8_0.gguf": "声学码预测器",
    "qwen3_tts_decoder.fp16.onnx": "音频解码器",
}


BASE_VOICE_DIR = Path("shared/audio/Qwen--Qwen3-TTS-12Hz-0.6B-Base-GGUF")
VOICE_RECIPES = {
    VOICE_DIR: ("qwen3-tts-voicedesign-1.7b", "Qwen3-TTS-12Hz-1.7B-VoiceDesign", VOICE_COMPONENTS,
                ["embeddings/proj_weight.npy", "embeddings/proj_bias.npy"]),
    BASE_VOICE_DIR: ("qwen3-tts-base-0.6b", "Qwen3-TTS-12Hz-0.6B-Base", {
        **VOICE_COMPONENTS, "qwen3_tts_codec_encoder.fp16.onnx": "参考音频编码器",
        "qwen3_tts_speaker_encoder.fp16.onnx": "说话人编码器"}, []),
}


def voice_suite(index_path, base, meta, recipe):
    model_id, title, roles, extra_files = recipe
    components, records, absent = [], [], []
    support = ["tokenizer.json", "embeddings/text_embedding_projected.npy",
               *extra_files]
    support.extend(f"embeddings/codec_embedding_{i}.npy" for i in range(16))
    for name in [*roles, *support]:
        file = base / name
        present = inside(file, base) and not file.is_symlink() and file.is_file()
        size = 0
        if present:
            stat = file.stat()
            size = stat.st_size
            records.append(dict(path=index_path(file), bytes=size, mtime_ns=stat.st_mtime_ns))
        if not size:
            absent.append(name)
        if name in roles:
            components.append(dict(name=name, role=roles[name], path=index_path(file),
                                   bytes=size, missing=not size))
    return dict(id=model_id, name=title,
                backend="qwen_tts_gui", path=index_path(base), type="audio", asset_kind="suite",
                format="GGUF + ONNX", quantization="Q5_K_M / Q8_0 / FP16", source=meta.get("source",""),
                version=meta.get("version",""), bytes=sum(f["bytes"] for f in records), files=records,
                components=components, complete=not absent, missing=False, missing_files=absent,
                signature=hashlib.sha256(json.dumps(records,sort_keys=True).encode()).hexdigest(),
                scanned_at=time.time())


def scan(root: Path, *, shared_only=False, extra_roots=None):
    """No weight deserialization; symlinks/junctions and cache trees are excluded."""
    root = root.resolve()
    warnings = []
    models = _scan_tree(root, root/'shared' if shared_only else root, warnings)
    if not shared_only:
        for directory in active_roots(root, extra_roots, warnings):
            extra = _scan_tree(directory, directory, warnings, external=True)
            for model in extra:
                model['model_root'] = str(directory)
            models.extend(extra)
    return models, warnings


def _scan_tree(root, start, warnings, external=False):
    models = []
    # Preserve existing workspace IDs and paths. External paths are absolute,
    # so two identical layouts on different drives never share a profile.
    def index_path(path):
        return str(path if external else path.relative_to(root))

    def error(exc):
        warnings.append(str(exc))
    for current, dirs, files in os.walk(start, followlinks=False, onerror=error):
        base = Path(current)
        dirs[:] = [d for d in dirs if d.lower() not in SKIP and not (base/d).is_symlink() and not (base/d).is_junction()]
        if base.is_symlink() or base.is_junction() or not inside(base, root):
            dirs[:] = []
            continue
        config = read_json(base/'config.json', {}) or read_json(base/'model_index.json', {})
        meta = read_json(base/'model.meta.json', {})
        if not isinstance(config, dict): config = {}
        if not isinstance(meta, dict): meta = {}
        weight_files = []
        for name in files:
            p = base/name
            if p.suffix.lower() in WEIGHTS and not p.is_symlink() and inside(p, root):
                weight_files.append(p)
        relative = base.relative_to(root)
        recipe = VOICE_RECIPES.get(relative) or (VOICE_RECIPES.get('shared' / relative) if external else None)
        if recipe and any(p.name in recipe[2] for p in weight_files):
            suite = voice_suite(index_path, base, meta, recipe)
            if external:
                suite['id'] = hashlib.sha256(('voice:'+str(base)).lower().encode()).hexdigest()[:20]
            models.append(suite)
            weight_files = [p for p in weight_files if p.name not in recipe[2]]
        # Diffusers pipelines are one asset, including nested components.
        if 'model_index.json' in files:
            weight_files = []
            for sub, subdirs, subfiles in os.walk(base, followlinks=False):
                sp = Path(sub)
                subdirs[:] = [d for d in subdirs if not (sp/d).is_symlink() and not (sp/d).is_junction() and d.lower() not in SKIP]
                weight_files.extend(sp/n for n in subfiles if Path(n).suffix.lower() in WEIGHTS and not (sp/n).is_symlink() and inside(sp/n, root))
            dirs[:] = []
        groups = {}
        comfy_component = base.name in COMPONENT_DIRS and any(p in {'image', 'video', 'audio', 'vision'} for p in base.parts)
        for p in weight_files:
            if is_vision_projector(p) or meta.get('component_role') == 'vision_projector':
                continue
            if p.suffix.lower() == '.gguf':
                group = re.sub(r'-\d{5}-of-\d{5}(?=\.gguf$)', '', p.name, flags=re.I)
            elif comfy_component:
                group = p.name
            else:
                group = '__directory__'
            groups.setdefault(group, []).append(p)
        for group, paths in groups.items():
            paths.sort()
            records = []
            for p in paths:
                try:
                    s = p.stat()
                    records.append({'path': index_path(p), 'bytes': s.st_size, 'mtime_ns': s.st_mtime_ns})
                except OSError as exc:
                    warnings.append(str(exc))
            if not records:
                continue
            first = root/records[0]['path']
            is_gguf = first.suffix.lower() == '.gguf'
            rel = index_path(first if is_gguf or comfy_component else base)
            # Split GGUF groups have a stable ID independent of which shard is present.
            key = index_path(base/group) if is_gguf else rel
            complete = True
            match = re.search(r'-(\d{5})-of-(\d{5})\.gguf$', first.name, re.I)
            if match:
                actual = {int(re.search(r'-(\d{5})-of-\d{5}\.gguf$', Path(r['path']).name, re.I)[1]) for r in records}
                complete = actual == set(range(1, int(match[2])+1))
            index = read_json(base/'model.safetensors.index.json', {}) or read_json(base/'pytorch_model.bin.index.json', {})
            if isinstance(index, dict) and isinstance(index.get('weight_map'), dict):
                complete = complete and all(inside(base/n, root) and (base/n).is_file() for n in set(index['weight_map'].values()))
            quant = re.search(r'(?:IQ\d[^.\s]*|Q\d[^.\s]*|BF16|F16|FP8)', group, re.I) if is_gguf else None
            models.append({
                'id': hashlib.sha256(key.lower().encode()).hexdigest()[:20],
                'name': str(meta.get('name') or (first.stem if comfy_component else group.removesuffix('.gguf') if is_gguf else base.name)),
                'path': rel, 'type': kind_for(relative if external else base, config, meta),
                'format': 'GGUF' if is_gguf else ('Diffusers' if 'model_index.json' in files else '/'.join(sorted({p.suffix[1:] for p in paths}))),
                'quantization': str(meta.get('quantization') or (quant[0] if quant else '未识别')),
                'source': str(meta.get('source', '')), 'version': str(meta.get('version', '')),
                'bytes': sum(r['bytes'] for r in records), 'files': records,
                'signature': hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest(),
                'complete': complete, 'missing': False, 'scanned_at': time.time(),
            })
    return group_comfy_suites(models, root) if external else group_comfy_suites(models)

def hash_model(root, model, report=None):
    total = sum(f['bytes'] for f in model['files'])
    processed = 0
    last_percent = -1
    hashes = {}
    for rec in model['files']:
        path = model_path(root, rec['path'])
        before = path.stat()
        if (before.st_size, before.st_mtime_ns) != (rec['bytes'], rec['mtime_ns']):
            raise ValueError('文件已变化，请重新扫描')
        digest = hashlib.sha256()
        with path.open('rb') as f:
            for chunk in iter(lambda: f.read(4*1024*1024), b''):
                digest.update(chunk)
                processed += len(chunk)
                percent = min(99, processed * 100 // max(1, total))
                if report and percent != last_percent:
                    report(percent)
                    last_percent = percent
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('计算期间文件发生变化，请重新扫描')
        hashes[rec['path']] = digest.hexdigest()
    return hashes
