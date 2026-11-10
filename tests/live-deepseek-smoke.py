"""手动真实 API 冒烟：运行会消耗 API 额度；仅返回桩结果，不操作界面。
运行：python tests/live-deepseek-smoke.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def main():
    from dataclasses import asdict

    from ligand_demo.config import PROJECT_ROOT as HERE
    from ligand_demo.config import load_settings
    from ligand_demo.llm.deepseek import DeepSeekClient

    server = DeepSeekClient(load_settings(HERE / "config.json"))
    if not server.settings.api_key:
        raise SystemExit('请先在 config.json 配置 API key')
    tools = [
        {'type': 'function', 'function': {'name': name, 'description': desc, 'parameters': params}}
        for name, desc, params in [
            (
                'search_ligands',
                '按实际配位元素和齿数推荐配体',
                {
                    'type': 'object',
                    'properties': {
                        'donor_elements': {'type': 'array', 'items': {'type': 'string'}},
                        'min_denticity': {'type': 'integer'},
                    },
                },
            ),
            (
                'select_ligand',
                '选择配体',
                {
                    'type': 'object',
                    'properties': {'ligand_id': {'type': 'string', 'enum': ['L06', 'L11', 'L41', 'L43']}},
                    'required': ['ligand_id'],
                },
            ),
            (
                'select_metal',
                '选择金属',
                {
                    'type': 'object',
                    'properties': {'metal': {'type': 'string', 'enum': ['Eu', 'Am', 'Pu', 'UO2', 'NpO2']}},
                    'required': ['metal'],
                },
            ),
            ('advance_step', '推进下一步', {'type': 'object', 'properties': {}}),
        ]
    ]
    totals = {'native': 0, 'converted': 0, 'rejected': 0, 'visible_dsml': 0}
    for questions in [['随便选一个配体和一个金属，跑完全程'], ['希望多齿、有硫配位', '那就第一个']]:
        history = [{'role': 'system', 'content': '你是配体工作流助手。操作须调用工具。工具结果为冒烟桩数据。'}]
        step = 1
        for question in questions:
            history.append({'role': 'user', 'content': question})
            for round_no in range(8):
                with server.stream(history, tools, 'auto') as stream:
                    text = ''.join(stream)
                    meta = asdict(stream.result)
                stats = meta.get('markup_stats', {})
                stats['visible_dsml'] = int('DSML' in text)
                for key in totals:
                    totals[key] += stats.get(key, 0)
                print(json.dumps({'question': question, 'round': round_no + 1, **stats}, ensure_ascii=False))
                calls = meta.get('tool_calls', [])
                msg = {'role': 'assistant', 'content': text, 'reasoning_content': meta.get('reasoning_content', '')}
                if calls:
                    msg['tool_calls'] = calls
                history.append(msg)
                if not calls:
                    break
                for call in calls:
                    name = call['function']['name']
                    result = {'ok': True}
                    if name == 'search_ligands':
                        result['candidates'] = [
                            {'no': i + 1, 'id': lid, 'donor_elements': ['S'], 'denticity': 2}
                            for i, lid in enumerate(['L11', 'L41', 'L43'])
                        ]
                    if name == 'advance_step':
                        step = min(7, step + 1)
                        result.update(step=step, complete=step == 7)
                    history.append(
                        {'role': 'tool', 'tool_call_id': call['id'], 'content': json.dumps(result, ensure_ascii=False)}
                    )
            else:
                print('达到冒烟轮数上限，停止请求')
    print('汇总：' + json.dumps(totals, ensure_ascii=False))


if __name__ == '__main__':
    main()
