"""Xinference 4.1.0: describe configured vLLM context, not catalog maximum."""
from pathlib import Path
from importlib.metadata import version
assert version("xinference")=="4.1.0", "Review patch against the installed Xinference version first"
p=Path('/opt/xinference-worker-env/lib/python3.12/site-packages/xinference/model/llm/core.py')
s=p.read_text()
if 'llm_family.model_copy(update=' in s:
    s=s.replace('llm_family.model_copy(update=', 'llm_family.copy(update=')
    p.write_text(s)
marker='    # Model Desk: expose the configured vLLM context to API clients.'
if marker not in s:
    old='    enable_virtual_env = kwargs.pop("enable_virtual_env", None)'
    assert s.count(old)==1
    before=p.with_suffix('.py.modeldesk-before')
    if not before.exists(): before.write_text(s)
    new=marker+'\n    if model_engine.lower() == "vllm" and type(kwargs.get("max_model_len")) is int:\n        llm_family = llm_family.copy(update={"context_length": kwargs["max_model_len"]})\n\n'+old
    p.write_text(s.replace(old,new))
print('Xinference configured-context metadata patch ready')
