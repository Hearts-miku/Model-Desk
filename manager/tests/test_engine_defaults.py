import json
import tempfile
import unittest
from pathlib import Path
from engine_defaults import llama_defaults
from adapters import launch_payload
from model_budget import estimate_model

class EngineDefaultsTests(unittest.TestCase):
    def test_reload_payload_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'configs').mkdir()
            path=root/'configs/engine-defaults.json'
            profile={'uid':'test','parameters':{'model_type':'LLM','model_engine':'llama.cpp','model_name':'qwen3.8','model_format':'ggufv2','quantization':'Q4_K_M'}}
            model={'path':'shared/test.gguf','bytes':1024**3,'type':'llm'}
            before=estimate_model(root,model,profile['parameters'])
            path.write_text(json.dumps({'version':1,'llama.cpp':{'cache_ram_mib':1024,'n_batch':256}}))
            self.assertEqual(launch_payload(profile,root/model['path'],root=root)['n_batch'],256)
            self.assertAlmostEqual(estimate_model(root,model,profile['parameters'])['commit_gib']-before['commit_gib'],1)
            path.write_text(json.dumps({'version':1,'llama.cpp':{'n_batch':128}}))
            self.assertEqual(launch_payload(profile,root/model['path'],root=root)['n_batch'],128)
            self.assertEqual(llama_defaults(root)['cache_ram_mib'],0)

    def test_invalid_configuration_is_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'configs').mkdir()
            path=root/'configs/engine-defaults.json'
            for data in ('{', '[]', '{"version":2,"llama.cpp":{}}',
                         '{"version":1,"llama.cpp":{"model_path":"other"}}',
                         '{"version":1,"llama.cpp":{"cache_ram_mib":true}}',
                         '{"version":1,"llama.cpp":{"n_batch":64,"n_ubatch":128}}'):
                with self.subTest(data=data):
                    path.write_text(data)
                    with self.assertRaises(ValueError):llama_defaults(root)

    def test_tuning_batches_reach_launch_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'configs').mkdir()
            path=root/'configs/engine-defaults.json'
            profile={'uid':'test','parameters':{'model_type':'LLM','model_engine':'llama.cpp','model_name':'qwen3.6','model_format':'ggufv2','quantization':'Q8_0'}}
            for batch,ubatch in ((512,128),(512,256),(1024,256),(2048,512),(4096,512)):
                with self.subTest(batch=batch,ubatch=ubatch):
                    path.write_text(json.dumps({'version':1,'llama.cpp':{'n_batch':batch,'n_ubatch':ubatch}}))
                    payload=launch_payload(profile,root/'model.gguf',root=root)
                    self.assertEqual((payload['n_batch'],payload['n_ubatch']),(batch,ubatch))
            for settings in ({'n_batch':4097},{'n_ubatch':513},{'n_batch':256,'n_ubatch':512}):
                path.write_text(json.dumps({'version':1,'llama.cpp':settings}))
                with self.assertRaises(ValueError):llama_defaults(root)

    def test_model_batches_override_defaults_and_reject_invalid_pairs(self):
        from launch_config import validate_parameters, SCHEMA
        fields={f['key']:f for f in SCHEMA['fields']}
        self.assertEqual(fields['n_batch']['engines'],['llama.cpp'])
        self.assertEqual(fields['n_batch']['maximum'],4096)
        self.assertEqual(fields['n_ubatch']['maximum'],512)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'configs').mkdir()
            (root/'configs/engine-defaults.json').write_text(json.dumps({'version':1,'llama.cpp':{'n_batch':2048,'n_ubatch':512}}))
            params={'model_type':'LLM','model_engine':'llama.cpp','model_name':'qwen3.6','model_format':'ggufv2','quantization':'Q8_0'}
            def payload(overrides):
                return launch_payload({'uid':'test','parameters':dict(params,**overrides)},root/'model.gguf',root=root)
            self.assertEqual(payload({})['n_batch'],2048)
            self.assertEqual(payload({'n_ubatch':256})['n_batch'],2048)
            self.assertEqual(payload({'n_batch':4096,'n_ubatch':512})['n_batch'],4096)
            result=payload({'n_batch':1024,'n_ubatch':256})
            self.assertEqual((result['n_batch'],result['n_ubatch']),(1024,256))
            for overrides in ({'n_batch':256},{'n_batch':128,'n_ubatch':256},{'n_batch':4097},{'n_ubatch':513},{'n_batch':True},{'n_ubatch':0},{'n_batch':1.5}):
                with self.subTest(overrides=overrides), self.assertRaises(ValueError):payload(overrides)
            for engine in ('vLLM','Transformers'):
                with self.subTest(engine=engine), self.assertRaises(ValueError):
                    validate_parameters(dict(params,model_engine=engine,model_format='pytorch',quantization='none',n_batch=512))
