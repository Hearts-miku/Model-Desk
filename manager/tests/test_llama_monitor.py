import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from llama_monitor import Speeds


def slot(n, i=0, task=10):
    return dict(id=i, id_task=task, is_processing=True, next_token=[dict(n_decoded=n)])


def finish(task,n):
    return f'slot print_timing: id  0 | task {task} |   eval time =  123 ms / {n} tokens'.encode()


class MonitorTest(unittest.TestCase):
    def test_parallel_and_reset(self):
        m = Speeds()
        m.update([slot(10)],b'',0)
        a, = m.update([slot(60),slot(20,1,12)],b'',1)
        self.assertEqual(a['speed'],70)
        a, = m.update([slot(10,0,13),slot(45,1,12)],finish(10,65),2)
        self.assertEqual(a['curve'],[70,40])
        a, = m.update([],b'',3)
        self.assertEqual(a['curve'],[70,40,0])

    def test_short_and_overlap(self):
        m = Speeds()
        m.update([],finish(1,1000),0)
        a, = m.update([slot(7)],finish(8,20)+b'\n'+finish(10,9),1)
        self.assertEqual(a['speed'],29)
        a, = m.update([],finish(10,9),2)
        self.assertEqual(a['speed'],0)
        for t in range(3,80):
            a, = m.update([],finish(t+20,12),t)
        self.assertEqual(a['curve'],[12]*60)


class InventoryTest(unittest.TestCase):
    def test_load_idle_stop_reload(self):
        from llama_monitor import LlamaMonitor
        models = []
        state = dict(online=True, models=models)
        monitor = LlamaMonitor(Path.cwd(),None,lambda:dict(xinference=state,vllm=state))
        self.assertEqual(monitor.snapshot['rows'],[])
        models.extend([dict(id='main',model_engine='llama.cpp'),
                       dict(id='paimon-baseline',model_name='qwen3.5',model_size_in_billions='0_8',model_engine='Transformers')])
        monitor.samples = {'main':[dict(speed=512)]}
        a,b = monitor.snapshot['rows']
        self.assertEqual((a['speed'],b['label'],b['speed']),(512,'Qwen3.5-0.8B',None))
        primary = models.pop(0)
        self.assertEqual([r['model'] for r in monitor.snapshot['rows']],['paimon-baseline'])
        models.clear()
        monitor.refresh()
        self.assertEqual(monitor.snapshot['rows'],[])
        models.append(primary)
        self.assertIsNone(monitor.snapshot['rows'][0]['speed'])

    def test_independent_servers(self):
        from llama_monitor import LlamaMonitor
        from unittest.mock import patch
        state = dict(online=True,models=[dict(id=i,model_engine='llama.cpp') for i in ('a','b')])
        monitor = LlamaMonitor(None,None,lambda:dict(xinference=state))
        with patch('llama_monitor.discover',return_value={'a':(1,'a'),'b':(2,'b')}), patch('llama_monitor.Sampler.sample',side_effect=[[dict(speed=23)],[dict(speed=51)]]):
            monitor.refresh()
        self.assertEqual([(r['model'],r['speed']) for r in monitor.snapshot['rows']],[('a',23),('b',51)])

class PrefillTest(unittest.TestCase):
    def test_cached_parallel_and_short(self):
        m = Speeds()
        m.update([],b'',0)
        a = dict(slot(0),n_prompt_tokens_processed=4096,n_prompt_tokens_cache=7000)
        b = dict(slot(12,1,20),n_prompt_tokens_processed=4)
        row, = m.update([a,b],b'',1)
        self.assertEqual((row['prefill'],row['speed']),(4100,12))
        log = (finish(10,4200)+b'\n'+finish(11,40)).replace(b'eval time',b'prompt eval time')
        row, = m.update([],log,2)
        self.assertEqual(row['prefill_curve'],[4100,2122])
        self.assertEqual(row['curve'],[12,0])
        row, = m.update([],log,3)
        self.assertEqual(row['prefill'],1414.67)
        self.assertEqual(m.update([],b'',5)[0]['prefill'],36)
        self.assertEqual(m.update([],b'',6)[0]['prefill'],0)

    def test_jitter_and_batched_prefill(self):
        m = Speeds()
        for t,n in [(0,0),(2,4000),(3,4000),(4,8000),(5.5,8000)]:
            row, = m.update([dict(slot(0),n_prompt_tokens_processed=n)],b'',t)
        self.assertEqual(row['prefill_curve'],[2000,1333.33,2000,1250])
