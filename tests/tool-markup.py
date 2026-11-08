"""tool_markup.py 回归测试：正文里的工具调用标记怎样截获、拒绝、去重。

    python tests/tool-markup.py

每个用例都在“所有可能的切分位置”上流式喂入（逐字、每 2~8 字一片、任意一处切成两半），
结果必须完全一致：标记无论被切在哪里，都不能漏、不能吞、不能多。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from ligand_demo.llm import dsml as tm

D = "｜DSML｜"


def run(text, chunks):
    f = tm.StreamFilter()
    out = "".join(x for c in chunks for x in f.feed(c)) + "".join(f.finish())
    return out, [(c["function"]["name"], json.loads(c["function"]["arguments"])) for c in f.calls], f.rejected


def splits(text):
    for k in range(1, 9):
        yield [text[i : i + k] for i in range(0, len(text), k)]
    for i in range(1, len(text)):
        yield [text[:i], text[i:]]


def check(name, text, want_text, want_calls, want_rejected=0):
    for chunks in splits(text):
        got = run(text, chunks)
        assert got == (want_text, want_calls, want_rejected), f"{name}\n切分：{chunks}\n得到：{got}"
    print(f"PASS: {name}")


def wrap(body, tag=D):
    return f"<{tag}tool_calls>\n{body}\n</{tag}tool_calls>"


def invoke(name, params="", tag=D):
    return f'<{tag}invoke name="{name}">\n{params}</{tag}invoke>\n'


def param(name, value, string=True, tag=D):
    return f'<{tag}parameter name="{name}" string="{"true" if string else "false"}">{value}</{tag}parameter>\n'


# ── 正常转换 ──
check(
    "完整 DSML 块：无参数、字符串参数、JSON 参数",
    "好的。"
    + wrap(
        invoke("search_ligands")
        + invoke("select_ligand", param("ligand_id", "L06"))
        + invoke("search_ligands", param("donor_elements", '["S"]', False) + param("min_denticity", "2", False))
    ),
    "好的。",
    [
        ("search_ligands", {}),
        ("select_ligand", {"ligand_id": "L06"}),
        ("search_ligands", {"donor_elements": ["S"], "min_denticity": 2}),
    ],
)
for tag in ("||DSML||", "| |DSML| |", "｜｜DSML｜｜", ""):
    check(
        f"前缀写法 {tag or '（无前缀）'!r}",
        wrap(invoke("select_metal", param("metal", "Eu", tag=tag), tag=tag), tag=tag)
        if tag
        else invoke("select_metal", param("metal", "Eu", tag=""), tag="").strip(),
        "",
        [("select_metal", {"metal": "Eu"})],
    )

# ── 不吞正文 ──
check("自闭合 invoke 前后都有正文", '说明<invoke name="advance_step"/>后续说明', "说明后续说明", [("advance_step", {})])
check(
    "标记块后面的正文继续显示",
    "先查一下。" + wrap(invoke("search_ligands")) + "稍等。",
    "先查一下。稍等。",
    [("search_ligands", {})],
)
check(
    "两段标记块中间夹着正文",
    wrap(invoke("select_ligand", param("ligand_id", "L06")))
    + "然后"
    + wrap(invoke("select_metal", param("metal", "Am"))),
    "然后",
    [("select_ligand", {"ligand_id": "L06"}), ("select_metal", {"metal": "Am"})],
)
check(
    "正常文字里的“<”不受影响",
    "ΔG < 0 表示自发；a<b；<html> 标签；<｜DSML｜unknown>保留",
    "ΔG < 0 表示自发；a<b；<html> 标签；<｜DSML｜unknown>保留",
    [],
)

# ── 残缺就拒绝，原样显示，不猜参数 ──
bad = invoke(
    "search_ligands", param("donor_elements", '["S"]', False) + f'<{D}parameter name="min_denticity" string="false">2'
)  # 第二个参数没闭合
check("一个参数完整、另一个残缺：拒绝整个调用", wrap(bad), bad.strip(), [], 1)
good = invoke("select_ligand", param("ligand_id", "L06"))
check(
    "同一块里一个完整、一个残缺：只执行完整的",
    wrap(good + bad),
    bad.strip(),
    [("select_ligand", {"ligand_id": "L06"})],
    1,
)
check(
    "invoke 里夹杂别的文字：拒绝",
    wrap(invoke("advance_step", "我想推进\n")),
    invoke("advance_step", "我想推进\n").strip(),
    [],
    1,
)
unclosed = f'说明<{D}tool_calls>\n<{D}invoke name="advance_step">'
check("流结束时仍未闭合：拒绝并原样显示", unclosed, unclosed, [], 1)

# ── 与原生 tool_calls 去重 ──
native = [{"id": "n1", "type": "function", "function": {"name": "advance_step", "arguments": "{}"}}]
text_calls = [
    {"id": "t1", "type": "function", "function": {"name": "advance_step", "arguments": "{ }"}},
    {"id": "t2", "type": "function", "function": {"name": "select_metal", "arguments": '{"metal":"Eu"}'}},
    {"id": "t3", "type": "function", "function": {"name": "select_metal", "arguments": '{"metal": "Eu"}'}},
]
merged, added, dropped = tm.merge_tool_calls(native, text_calls)
assert [c["id"] for c in merged] == ["n1", "t2"] and (added, dropped) == (1, 2), merged
print("PASS: 原生与正文重复的调用只执行一次（参数按 JSON 内容比较）")

# V4.1 官方编码样例，保留全角竖线与标签前空格。
v41 = '<｜DSML｜ calls>\n<｜DSML｜ invoke name="function_name">\n<｜DSML｜ parameter name="param" string="true">string_value</｜DSML｜ parameter>\n<｜DSML｜ parameter name="count" string="false">5</｜DSML｜ parameter>\n</｜DSML｜ invoke>\n</｜DSML｜ calls>'
check("V4.1 官方样例", v41, "", [("function_name", {"param": "string_value", "count": 5})])
for prefix in ['｜DSML｜ ', '｜｜DSML｜｜ ', '|DSML| ', ' | | DSML | | ']:
    for wrapper in ['calls', 'toolcalls', 'tool_calls', 'function_calls']:
        text = f'<{prefix}{wrapper}><{prefix}invoke name="advance_step"></{prefix}invoke></{prefix}{wrapper}>'
        check(f"V4.1 {prefix} {wrapper}", text, "", [("advance_step", {})])
check("孤立闭合", '说明</｜DSML｜ invoke>\n</｜DSML｜ calls>后续', '说明\n后续', [])
check("缺包装", '<｜DSML｜ invoke name="advance_step"/></｜DSML｜ calls>', '', [('advance_step', {})])
check("未知标签", '<｜DSML｜ unknown>文字', '<｜DSML｜ unknown>文字', [])
