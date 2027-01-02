import struct,math,random,sys
from pathlib import Path
def u(x):return struct.pack('<I',x)
def q(x):return struct.pack('<Q',x)
def st(x):return q(len(x.encode()))+x.encode()
tokens=['<unk>','<s>','</s>']+['<0x%02X>'%i for i in range(256)]+['▁']+list('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,?!')
n=len(tokens)
meta={'general.architecture':'llama','general.name':'test','llama.context_length':2048,'llama.embedding_length':64,'llama.block_count':1,'llama.feed_forward_length':128,'llama.attention.head_count':2,'llama.attention.head_count_kv':2,'llama.rope.dimension_count':32,'tokenizer.ggml.model':'llama','tokenizer.ggml.bos_token_id':1,'tokenizer.ggml.eos_token_id':2,'tokenizer.ggml.unknown_token_id':0}
kv=b''.join(st(k)+(u(8)+st(v) if isinstance(v,str) else u(4)+u(v)) for k,v in meta.items())
kv+=st('llama.attention.layer_norm_rms_epsilon')+u(6)+struct.pack('<f',1e-5)
for k,typ,v in [('tokens',8,b''.join(map(st,tokens))),('scores',6,u(0)*n),('token_type',5,u(2)+u(3)*2+u(6)*256+u(1)*(n-259))]:
 kv+=st('tokenizer.ggml.'+k)+u(9)+u(typ)+q(n)+v
ts={'token_embd':(64,n),'output_norm':(64,),'output':(64,n),'blk.0.attn_norm':(64,),'blk.0.ffn_norm':(64,),'blk.0.ffn_down':(128,64),'blk.0.ffn_up':(64,128),'blk.0.ffn_gate':(64,128)}
for k in ['q','k','v','output']:ts['blk.0.attn_'+k]=(64,64)
data=b'';random.seed(42)
for k,shape in ts.items():
 kv+=st(k+'.weight')+u(len(shape))+b''.join(map(q,shape))+u(0)+q(len(data))
 data+=b''.join(struct.pack('<f',1 if len(shape)==1 else random.uniform(-.1,.1)) for i in range(math.prod(shape)))
head=b'GGUF'+u(3)+q(len(ts))+q(len(meta)+4)+kv
p=Path(sys.argv[1])/'shared/llm/Tiny/Tiny-Q4_K_M.gguf'
p.parent.mkdir(parents=True,exist_ok=True)
p.write_bytes(head+b'\0'*(-len(head)%32)+data)
