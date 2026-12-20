import json,tempfile,unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from supervised_data import prepare_dataset

class Tokenizer:
    eos_token='<eos>';eos_token_id=1;pad_token='<pad>';pad_token_id=0;bos_token_id=2
    all_special_tokens=['<eos>','<pad>','<u>','<a>','<s>']
    def __call__(self,text,add_special_tokens=False):
        ids=[]
        while text:
            if text.startswith(self.eos_token):ids.append(1);text=text[5:]
            else:ids.append(ord(text[0])+10);text=text[1:]
        return {'input_ids':ids}
    def apply_chat_template(self,messages,tokenize=False,add_generation_prompt=False,enable_thinking=False):
        out=''
        for i,m in enumerate(messages):
            out+={'user':'<u>','assistant':'<a>','system':'<s>'}[m['role']]
            if m['role']=='assistant' and i==len(messages)-1:out+='<think>\n\n</think>\n\n'
            out+=m['content']+'<eos>\n'
        if add_generation_prompt:out+='<a><think>\n\n</think>\n\n'
        return out

class SupervisedDataTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'data.jsonl';self.tok=Tokenizer()
    def prepare(self,row,max_length=512):
        self.path.write_text(json.dumps(row,ensure_ascii=False)+'\n',encoding='utf-8')
        return prepare_dataset(self.path,self.tok,max_length)
    def row(self):
        return {'messages':[{'role':'system','content':'角色'},{'role':'user','content':'相同文本'},{'role':'assistant','content':'相同文本'},{'role':'user','content':'后续'},{'role':'assistant','content':'答案'}]}
    def test_multiturn_exact_inference_prefix_and_only_current_answer(self):
        row=self.row();ds=self.prepare(row);self.assertEqual(len(ds),2)
        for d,i in zip(ds,(2,4)):
            prefix=self.tok.apply_chat_template(row['messages'][:i],add_generation_prompt=True,enable_thinking=False)
            prefix_ids=self.tok(prefix)['input_ids'];answer_ids=self.tok(row['messages'][i]['content'])['input_ids']+[1]
            self.assertEqual(d['input_ids'][:len(prefix_ids)],prefix_ids)
            self.assertEqual(d['labels'][:len(prefix_ids)],[-100]*len(prefix_ids))
            self.assertEqual([x for x in d['labels'] if x!=-100],answer_ids)
            self.assertEqual(sum(x==1 for x in d['labels']),1)
            self.assertTrue(all(label==-100 for label,a in zip(d['labels'],d['attention_mask']) if not a))
    def test_reject_overlength_not_silent_truncation(self):
        with self.assertRaisesRegex(ValueError,'refusing truncation'):self.prepare(self.row(),32)
    def test_exact_length_keeps_answer_eos(self):
        row={'instruction':'问','output':'答'};d=self.prepare(row)[0];n=sum(d['attention_mask'])
        exact=self.prepare(row,n)[0];self.assertEqual(exact['attention_mask'],[1]*n);self.assertEqual(exact['labels'][-1],1)
    def test_instruction_prompt_masked(self):
        d=self.prepare({'instruction':'任务','input':'资料','output':'结果'})[0]
        self.assertEqual([v for v in d['labels'] if v!=-100],self.tok('结果')['input_ids']+[1])
    def test_unconditional_bos_preserves_first_target(self):
        d=self.prepare({'output':'内容'})[0];self.assertEqual(d['input_ids'][0],2);self.assertEqual(d['labels'][0],-100)
    def test_reject_reserved_markers_in_any_role(self):
        for role in ('user','assistant'):
            for marker in ('<eos>','<think>'):
                row=self.row();next(m for m in row['messages'] if m['role']==role)['content']+=marker
                with self.subTest(role=role,marker=marker),self.assertRaisesRegex(ValueError,'Reserved'):self.prepare(row)
    def test_reject_empty_answer(self):
        with self.assertRaisesRegex(ValueError,'non-empty'):self.prepare({'output':'  '})
    def test_reject_wrong_role_order(self):
        row=self.row();row['messages'][1]['role']='assistant'
        with self.assertRaisesRegex(ValueError,'alternating'):self.prepare(row)
    def test_reject_missing_final_answer(self):
        row=self.row();row['messages'].pop()
        with self.assertRaisesRegex(ValueError,'end with assistant'):self.prepare(row)
    def test_reject_extra_reasoning_field(self):
        row=self.row();row['messages'][2]['reasoning_content']='隐藏推理'
        with self.assertRaisesRegex(ValueError,'plain role/content'):self.prepare(row)
    def test_template_mismatch_fails_closed(self):
        original=self.tok.apply_chat_template
        self.tok.apply_chat_template=lambda *a,**kw:original(*a,**kw)+('bad' if kw.get('add_generation_prompt') else '')
        with self.assertRaisesRegex(ValueError,'differs'):self.prepare(self.row())
    def test_reject_empty_dataset(self):
        self.path.write_text('\n')
        with self.assertRaisesRegex(ValueError,'no supervised'):prepare_dataset(self.path,self.tok,512)

if __name__=='__main__':unittest.main()
