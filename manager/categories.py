"""Catalogue categories follow the first directory below a library, not metadata."""
from pathlib import Path
CATEGORIES = {
    'llm': '语言模型', 'vision': '视觉理解', 'image': '图像生成',
    'video': '视频模型', 'audio': '语音 / 音频',
    'embedding': '向量模型', 'rerank': '重排模型',
}


def directory_category(model):
    if model.get('model_root'):
        parts = Path(model['path']).relative_to(model['model_root']).parts
        if parts and parts[0].lower() == 'shared':
            parts = parts[1:]
        return parts[0].lower() if parts and parts[0].lower() in CATEGORIES else 'unknown'
    parts = str(model.get('path', '')).replace('\\', '/').lower().split('/')
    if len(parts) >= 2 and parts[0] == 'shared' and parts[1] in CATEGORIES:
        return parts[1]
    return 'unknown'


def catalogue_categories(models):
    labels = {**CATEGORIES, 'unknown': '待分类'}
    return [{'id': key, 'name': label,
             'path': 'shared/' + key if key != 'unknown' else '',
             'count': sum(m['directory_category'] == key for m in models)}
            for key, label in labels.items()]
