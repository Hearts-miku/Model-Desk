"""Declarative ComfyUI component recipes; only local file metadata is inspected."""
from pathlib import Path
import hashlib
import json


ROLES = {'diffusion_models': '图像生成主模型', 'text_encoders': '文本 / 视觉编码器', 'vae': 'VAE 图像编解码器'}
COMPONENT_DIRS = set(ROLES) | {'checkpoints', 'loras', 'controlnet', 'clip_vision', 'detection', 'upscale_models', 'audio_encoders', 'model_patches', 'latent_upscale_models'}


def group_comfy_suites(models, external_root=None):
    """Exact filename recipes avoid merging unrelated weights in shared folders.

    Main checkpoint variants stay distinct; encoders/VAE may be shared by suites.
    A missing dependency is retained as an explicit component, never a ready suite.
    """
    lookup = {f['path']: f for m in models if m['format'] != 'Diffusers' for f in m['files']}
    consumed, suites = set(), []
    for path, main in sorted(lookup.items()):
        p = Path(path)
        if p.parent.name != 'diffusion_models':
            continue
        seedvr_variants = {
            'seedvr2_3b_int8_convrot.safetensors': 'SeedVR2 3B',
            'seedvr2_7b_int8_convrot.safetensors': 'SeedVR2 7B',
        }
        is_ltx = p.name == 'ltx-2.5-22b-distilled-transformer-bf16.safetensors'
        video_dirs = [Path('shared/video')] if external_root is None else [external_root/'video', external_root/'shared/video']
        is_wan_animate = p.parent.parent in video_dirs and p.name == 'Wan2_2-Animate-14B_fp8_e4m3fn_scaled_KJ.safetensors'
        is_scail = p.parent.parent in video_dirs and p.name == 'wan2.1_14B_SCAIL_2_int8_convrot.safetensors'
        if is_scail or is_ltx or is_wan_animate or p.name in seedvr_variants:
            base = p.parent.parent
            if is_scail:
                name, quant, version = 'Wan2.1 SCAIL-2 14B', 'INT8', '2'
                repo = None
                dependencies = [
                    (path, '动作迁移主模型'),
                    (str(base/'text_encoders'/'umt5_xxl_fp8_e4m3fn_scaled.safetensors'), '文本编码器'),
                    (str(base.parent/'image'/'vae'/'Wan2_1_VAE_bf16.safetensors'), '视频 VAE'),
                ]
                dpo = str(base/'loras'/'wan2.1_SCAIL_2_DPO_lora_bf16.safetensors')
                if dpo in lookup:
                    dependencies.append((dpo, '可选 · DPO LoRA'))
            elif is_wan_animate:
                name, quant, version = 'Wan2.2-Animate-14B', 'FP8 E4M3FN Scaled', '2.2'
                repo = 'Wan-AI/Wan2.2-Animate-14B'
                # Required by the four-step Move workflow with raw video input.
                dependencies = [
                    (path, '动作迁移主模型'),
                    (str(base/'text_encoders'/'umt5_xxl_fp8_e4m3fn_scaled.safetensors'), '文本编码器'),
                    (str(base.parent/'vision'/'clip_vision'/'clip_vision_h.safetensors'), '视觉编码器'),
                    (str(base.parent/'image'/'vae'/'wan_2.1_vae.safetensors'), '视频 VAE'),
                    (str(base/'loras'/'lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors'), '四步加速 LoRA'),
                    (str(base.parent/'vision'/'detection'/'PekingU--rtdetr_v2_r50vd'/'model.safetensors'), '人体检测 · RT-DETRv2 R50vd'),
                    (str(base.parent/'vision'/'detection'/'vitposepp-b-wholebody.safetensors'), '全身姿态 · ViTPose++ B（133 点）'),
                ]
            elif is_ltx:
                name, quant, version = 'LTX-2.5 Distilled', 'BF16', '2.5'
                repo = 'Lightricks/LTX-2.5'
                dependencies = [
                    (path, '视频生成主模型'),
                    (str(base/'text_encoders'/'gemma4-12b-with-proj-ltx-2.5-bf16.safetensors'), '文本编码器'),
                    (str(base.parent/'image'/'vae'/'ltx-2.5-video-vae-bf16.safetensors'), '视频 VAE'),
                    (str(base.parent/'image'/'vae'/'ltx-2.5-audio-vae-bf16.safetensors'), '音频 VAE'),
                    (str(base/'latent_upscale_models'/'ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors'), '空间超分模型'),
                ]
                union = str(base/'loras'/'ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors')
                if base in video_dirs and union in lookup:
                    dependencies.append((union, '可选 · LTX-2.3 Union Control IC-LoRA（2.5 兼容性未验证）'))
            else:
                name, quant, version = seedvr_variants[p.name], 'INT8', '2'
                repo = 'Comfy-Org/SeedVR2'
                dependencies = [
                    (path, '视频超分主模型'),
                    (str(base.parent/'image'/'vae'/'seedvr2_ema_vae_fp16.safetensors'), '视频 VAE'),
                ]
            components = [{'role': role, 'name': Path(cp).name, 'path': cp,
                           'bytes': lookup.get(cp, {}).get('bytes', 0), 'missing': cp not in lookup}
                          for cp, role in dependencies]
            files = [lookup[cp] for cp, _ in dependencies if cp in lookup]
            consumed.update(cp for cp, _ in dependencies)
            suites.append({
                'id': hashlib.sha256(('comfy-suite:'+path).lower().encode()).hexdigest()[:20],
                'name': name, 'path': str(base), 'type': 'video', 'format': 'ComfyUI',
                'quantization': quant, 'source': 'https://huggingface.co/' + repo if repo else '',
                'version': version, 'backend': 'comfyui', 'asset_kind': 'suite',
                'components': components, 'bytes': sum(f['bytes'] for f in files), 'files': files,
                'signature': hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
                'complete': all(not c['missing'] for c in components), 'missing': False,
                'scanned_at': next(m['scanned_at'] for m in models if main in m['files']),
            })
            continue
        variants = {
            'qwen_image_2.1_bf16.safetensors': ('Qwen-Image-2.1', 'BF16'),
            'qwen_image_2.1_int8_convrot.safetensors': ('Qwen-Image-2.1', 'INT8'),
            'qwen_image_2.1_turbo_bf16.safetensors': ('Qwen-Image-2.1-Turbo', 'BF16'),
            'qwen_image_2.1_turbo_int8_convrot.safetensors': ('Qwen-Image-2.1-Turbo', 'INT8'),
        }
        if p.name not in variants:
            continue
        name, quant = variants[p.name]
        base = p.parent.parent
        encoder_names = ['qwen3vl_8b_bf16.safetensors', 'qwen3vl_8b_int8_convrot.safetensors', 'qwen3vl_8b_w4a8.safetensors']
        if quant == 'INT8':
            encoder_names[0], encoder_names[1] = encoder_names[1], encoder_names[0]
        encoder = next((str(base/'text_encoders'/n) for n in encoder_names if str(base/'text_encoders'/n) in lookup), str(base/'text_encoders'/encoder_names[0]))
        paths = [path, encoder, str(base/'vae'/'qwen_image_2.1_vae_bf16.safetensors')]
        components = [{'role': ROLES[Path(cp).parent.name], 'name': Path(cp).name,
                       'path': cp, 'bytes': lookup.get(cp, {}).get('bytes', 0),
                       'missing': cp not in lookup} for cp in paths]
        files = [lookup[cp] for cp in paths if cp in lookup]
        consumed.update(paths)
        suites.append({
            'id': hashlib.sha256(('comfy-suite:'+path).lower().encode()).hexdigest()[:20],
            'name': name, 'path': str(base), 'type': 'image', 'format': 'ComfyUI',
            'quantization': quant, 'source': 'https://huggingface.co/Comfy-Org/Qwen-Image-2.1',
            'version': '2.1', 'backend': 'comfyui', 'asset_kind': 'suite',
            'components': components, 'bytes': sum(f['bytes'] for f in files), 'files': files,
            'signature': hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
            'complete': all(not c['missing'] for c in components), 'missing': False,
            'scanned_at': next(m['scanned_at'] for m in models if main in m['files']),
        })
    roots = [Path('shared')] if external_root is None else [external_root, external_root/'shared']
    for model in models:
        if any(f['path'] in consumed for f in model['files']):
            continue
        suites.append(model)
        if not model['files'] or model['format'] == 'Diffusers':
            continue
        first = Path(model['files'][0]['path'])
        for root in roots:
            if not first.is_relative_to(root):
                continue
            parts = first.relative_to(root).parts
            if len(parts) < 3 or parts[0] not in ('image', 'video'):
                continue
            folder = parts[1]
            if folder not in COMPONENT_DIRS | {'frame_interpolation', 'embeddings'}:
                continue
            role = {'frame_interpolation': '视频插帧', 'checkpoints': 'Checkpoint',
                    'loras': 'LoRA', 'vae': 'VAE', 'diffusion_models': '主模型'}.get(folder, ROLES.get(folder, folder))
            if first.name == 'sam3.1_multiplex_fp16.safetensors':
                model.update(name='SAM 3.1 Multiplex', quantization='FP16')
                role = '图像分割'
            model.update(type=parts[0], backend='comfyui', format='ComfyUI', asset_kind='standalone',
                         components=[dict(role=role, name=Path(f['path']).name, path=f['path'],
                                          bytes=f['bytes'], missing=False) for f in model['files']])
            break
    return suites


def inventory_summary(models):
    present = [m for m in models if not m['missing']]
    files = {f['path']: f for m in present for f in m['files']}
    return {'models': len(present), 'suites': sum(m.get('asset_kind') == 'suite' for m in present),
            'components': sum(len(m.get('components', [])) for m in present),
            'bytes': sum(f['bytes'] for f in files.values())}
