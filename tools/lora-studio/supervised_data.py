"""Plain-text completion-only SFT; preprocessing only, no model/optimizer imports."""
import json
from pathlib import Path


def prepare_dataset(train_file, tokenizer, max_length):
    if not isinstance(max_length, int) or isinstance(max_length, bool) or max_length < 2:
        raise ValueError('max_length must be an integer >= 2')
    if tokenizer.eos_token_id is None or not tokenizer.eos_token:
        raise ValueError('A configured EOS token is required')
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    reserved = set(getattr(tokenizer, 'all_special_tokens', []))
    reserved.update((tokenizer.eos_token, '<think>', '</think>'))

    def text(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('Message/output must be non-empty plain text')
        if any(marker and marker in value for marker in reserved):
            raise ValueError('Reserved control token in plain-text content')
        return value.strip()

    def encode(value):
        return list(tokenizer(value, add_special_tokens=False)['input_ids'])

    def example(prefix, completion):
        prefix_ids = encode(prefix)
        ids = encode(prefix + completion)
        # Do not silently place a mask across a token spanning the prompt/answer boundary.
        if ids[:len(prefix_ids)] != prefix_ids:
            raise ValueError('Unstable prompt/answer token boundary')
        if not prefix_ids:
            bos = getattr(tokenizer, 'bos_token_id', None)
            if bos is None:
                raise ValueError('A prompt or BOS token is required to supervise the first answer token')
            prefix_ids = [bos]
            ids = [bos] + ids
        target = ids[len(prefix_ids):]
        if len(target) < 2 or target[-1] != tokenizer.eos_token_id:
            raise ValueError('Target must contain answer tokens and terminate in configured EOS')
        if target.count(tokenizer.eos_token_id) != 1:
            raise ValueError('Target must contain exactly one EOS')
        if len(ids) > max_length:
            raise ValueError(f'Example has {len(ids)} tokens > max_length={max_length}; refusing truncation')
        padding = max_length - len(ids)
        return {'input_ids': ids + [tokenizer.pad_token_id] * padding,
                'attention_mask': [1] * len(ids) + [0] * padding,
                'labels': [-100] * len(prefix_ids) + target + [-100] * padding}

    dataset = []
    for line_number, line in enumerate(Path(train_file).read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if 'output' in row:
                if 'messages' in row:
                    raise ValueError('Ambiguous record containing both output and messages')
                answer = text(row['output'])
                inputs = [row.get('instruction', ''), row.get('input', '')]
                if any(not isinstance(v, str) for v in inputs):
                    raise ValueError('instruction/input must be strings')
                prompt = '\n'.join(text(v) for v in inputs if v.strip())
                dataset.append(example(prompt + '\n' if prompt else '', answer + tokenizer.eos_token))
            elif isinstance(row.get('messages'), list):
                messages = []
                expected = 'user'
                for i, message in enumerate(row['messages']):
                    if not isinstance(message, dict) or set(message) != {'role', 'content'}:
                        raise ValueError('Only plain role/content messages are supported')
                    role = message['role']
                    if role == 'system' and i == 0:
                        pass
                    elif role != expected:
                        raise ValueError('Expected alternating user/assistant turns after optional system')
                    else:
                        expected = 'assistant' if role == 'user' else 'user'
                    messages.append({'role': role, 'content': text(message['content'])})
                if not messages or messages[-1]['role'] != 'assistant':
                    raise ValueError('Training conversation must end with assistant')
                for i, message in enumerate(messages):
                    if message['role'] != 'assistant':
                        continue
                    prefix = tokenizer.apply_chat_template(messages[:i], tokenize=False,
                                add_generation_prompt=True, enable_thinking=False)
                    full = tokenizer.apply_chat_template(messages[:i+1], tokenize=False,
                                add_generation_prompt=False, enable_thinking=False)
                    if not full.startswith(prefix):
                        raise ValueError('Training template prefix differs from inference prefix')
                    completion = full[len(prefix):].rstrip()
                    if completion != message['content'] + tokenizer.eos_token:
                        raise ValueError('Template must render plain answer followed by configured EOS')
                    dataset.append(example(prefix, completion))
            else:
                raise ValueError('Expected messages or output record')
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError(f'Line {line_number}: {exc}') from exc
    if not dataset:
        raise ValueError('Dataset contains no supervised examples')
    return dataset
