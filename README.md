# Partial Stream Lens · 流式结构化输出的单遍增量 JSON 快照器（零依赖）

我写的一个小工具：不装 jiter、不装 pydantic、不装任何 LLM 框架，只用标准库，把「模型一边吐 token、界面一边显示已经能读到的结构化结果」这件事里最贵的那一步——**每个 delta 之后从零重解析整段 JSON**——换成**可续扫的单遍状态机 + 路径共享的不可变快照**。它回答的不是「结构化输出能不能流式」，而是「每个 delta 的 partial 快照到底长什么样、代价多少、坏了会怎样」。

> 定位：面向 Agent / LLM 应用工程化开发者的**流式部分 JSON 快照器**——一个可直接当 `parse_partial_json` 替代核用的纯标准库组件，附与真实上游内核的逐前缀对拍、复杂度对照和边界语义表。

## 为什么做这个

把「带类型标注的流式输出」做成人能看懂的样子，绕不开三个坑：

- **每个 delta 都从头扫一遍，是 O(deltas × 文档长度)**。流式结构化输出最直接的写法，是每收到一个文本增量就把累积文本整段交给 `jiter.from_json(..., partial_mode="trailing-strings")` 再校验成 partial model。实测一段 8.9 KB 的 JSON、每 4 个字符切一个 delta（2217 个 delta）：仅「拼串 + 剥前导 + encode + jiter 解析」这个内核就要 **68.6 ms**；接上真实的 `structured_stream()` 端到端 **194.8 ms**——其中 pydantic `Partial[Model]` 每个 delta 的全量重校验占约 60%，另有上游 `text += delta` 的整串拼接。文档翻倍，时间翻四倍。
- **partial 快照的语义和直觉相反，必须逐条钉死**。未闭合字符串要「补全到当前」、未闭合容器要「隐式闭合」、悬挂的 `\` / `\u00` / 半个 emoji 代理对不能显示；更要命的是**回退**：`{"n": 1` 时快照里 `n` 已经等于 `1`，再收到一个 `.` 它必须**消失**（`1.` 不是合法数字），收到 `5` 才变 `1.5`。只测「最终解析对不对」不会发现这些，而 UI 上每一条都是一次可见的跳动。
- **「剥前导」在流式下会自己坑自己**。`_strip_json_preamble` 每次对整段文本重新 `find` 围栏标记 ```` ```json ````，一旦 **JSON 字符串值里出现**这个围栏标记（比如模型在生成代码讲解），解析入口就被劫持进字符串内部。对 ```` {"code": "```json\n{\"a\": 1}", "note": "hello"} ```` 实测：上游 `parse_partial_json` 从围栏出现后的每个前缀都返回 `None`，完整解析的 `extract_serialized_json` 抛 `JSONDecodeError`。

所以做了这个工具：**把语法状态机拆成可跨 delta 续跑的帧栈 → 用路径叠加视图做到每个快照 O(深度) 构造、旧快照不可变 → 用 2.8 万个前缀对拍 jiter 的 `trailing-strings` 语义确保没抄错 → 再把开销、内存、边界一次量清**。全程零第三方依赖（可选的 `scripts/oracle_upstream.py` 才用到真实上游做对照）。

## 核心能力

- **单遍增量解析（`pstream/parser.py`）**：`PartialParser().feed(delta)` 返回这个 delta 之后的快照；每个字符只进状态机一次（`chars_scanned` 可核对）。显式帧栈 + 可恢复的词法状态：字符串（转义、`\uXXXX`、代理对等待）、数字 DFA（符号/前导 0/小数点/指数）、字面量、对象/数组各自的状态。普通字符串片段与空白用预编译正则整段消费。
- **与 `jiter partial_mode="trailing-strings"` 逐前缀一致**：未闭合字符串补全、未闭合容器隐式闭合、未完成数字/字面量隐藏（可回退）、尾逗号/悬挂键/悬挂冒号不贡献、重复键 last-wins（保留首次出现位置）、根值后的尾随文本忽略、非法语法 → `invalid` 并持续返回 `None`。
- **路径共享的不可变快照（`pstream/nodes.py`）**：`FrozenObject`（`Mapping`）/ `FrozenArray`（`Sequence`）是「已提交部分的冻结基座 + 最多一个叠加项」。快照构造只沿当前打开的路径包几层小对象，**未改动的子树按引用共享**；旧快照永不被改写（回退也不会污染它）。与 `dict`/`list` 直接判等，`to_plain()` 深转为普通容器。
- **流式前导识别（不再被字符串里的围栏劫持）**：只有还处在 preamble 时才认 ```` ```json ```` 围栏；正文开始后它只是普通内容（围栏在字符串里也一样）。
- **轻量投影（`pstream/project.py`）**：`fill_missing(snapshot, ["title", "items", ...])` 把缺失字段补 `None`/自定义默认值（等价于「字段声明 + 缺省」的那部分 partial-model 语义）；`dig(snapshot, "a", 1, "b", default=...)` 安全读嵌套路径。
- **可跑的演示与基准**：`python -m pstream demo` 逐字符走查（含 `1 → 1. → 1.5` 回退与字段投影）；`python -m pstream bench` 用**同一算法**对照「每次从头重解析」与「单遍增量」的耗时/内存缩放。
- **可选上游对拍（`scripts/oracle_upstream.py`）**：在装有 jiter + pydantic + 上游框架的解释器里，跑 2.8 万次前缀等价比较、真实 jiter 内核计时、常驻内存与围栏劫持对照，产物写入 `results/oracle_upstream.json`。
- **零依赖测试**：`tests/` 7 个文件 77 个 `unittest`，覆盖节点叠加语义、语法表、非法输入、前导围栏、逐前缀不变性、结构共享、投影与 CLI；约 2.3 s 跑完。

## ✨ 改进点 (My Contributions)

- **把每个 delta 的全量重解析降成单遍扫描**：真实 jiter 内核（拼串 + 剥前导 + encode + `from_json`）对照，4 字符 delta 下 `3K → 2.4x`、`9K → 6.0x`、`18K → 11.6x`（68.55 → 11.37 ms、266.67 → 22.92 ms）。**≤1K 的小文档是持平甚至略慢**（0.66 vs 0.99 ms）：jiter 是 Rust 实现、单次固定开销小，而本实现每个快照都要构造叠加视图；交叉点约在 1–2 KB，我选择如实写出来而不是藏起来。同算法纯标准库对照（`bench`）把「策略差异」单独隔离出来：0.7K 36.6x、2.6K 126.4x、9K 431.8x、17K 746.5x。
- **快照保留全部历史时，内存从 O(deltas × 文档) 降到 O(deltas × 深度)**：9K 文档、2217 个 delta 全部保留，真实上游朴素结果（每个前缀一份新解析的 dict）常驻 **26,819.7 KiB**，本实现路径共享 **577.8 KiB（46.4x 更小）**；标准库基准里 61,123.5 KiB vs 577.5 KiB（105.8x）。改动一个字符串尾巴时，兄弟子树 `snap["head"]` 与上一层已提交节点 `snap1["items"][0] is snap2["items"][0]` 都按引用复用（有单测钉住）。
- **2.8 万个前缀逐一对拍，零失配**：38 份文档（含手写边界文档 + 28 份随机嵌套，覆盖 `ensure_ascii` 开关、emoji/中文/转义/负数/小数/指数/大整数/重复键/空容器/空白）× 4 种前缀文本（无、散文、围栏、散文+围栏）× 4 种切分（1/3/5/16 字符）共 **28,006 次比较，0 失配**。随机语料里专门放了会被切开的代理对（`\ud83d` 与 `\ude00` 分属两个 delta）、悬挂 `\u`、`1.` / `1e+` 这类会触发回退的前缀。
- **修掉「围栏出现在 JSON 字符串里就劫持解析」**：同一份 ```` {"code": "```json\n{\"a\": 1}", "note": "hello"} ````，上游风格逐 delta 重剥在围栏出现后开始返回 `None`、最终为 `None`；本实现最终得到完整对象且 `status == "done"`。原因在根上：流式解析不该在正文开始后重新对全串做前导匹配——preamble 只在开头判定一次。
- **把「回退」变成显式、可演示、可断言的行为**：`1 → 1. → 1.5` 与 `true → truex(invalid)` 都有单测；`demo` 逐字符打印每次 `feed` 的 `status` 与快照，`seen[6]=={"n":1}=>seen[7]=={}=>seen[8]=={"n":1.5}=>seen[9]=={}=>seen[10]=={"n":150.0}` 逐项核对；旧快照在回退后保持原值不被改写。
- **给出「为什么不顺手把 pydantic 也替了」的量化依据**：9K 文档上上游端到端 194.8 ms 中解析内核约 68.6 ms，pydantic `Partial[Model]` 重校验约 60%。重校验是类型系统的事（别名、校验器、联合类型分派），零依赖复刻既不忠实也不可控；我只提供「声明字段 + 缺失补默认」的投影 `fill_missing`，并把完整 raw 快照留作可选项。这一刀切在哪，报告和 README 都写明。
- **充分性来自不变式而不是样例**：77 个纯标准库 `unittest`（2.3 s）里，核心不变式是「任意切分下，每个前缀的增量快照 == 对该前缀从零解析的结果 == 直接喂整段的最终值」，再叠加共享身份、旧快照不可变、字符只扫一次、非法输入粘滞等断言。

## 快速开始

环境要求：Python ≥ 3.10；运行时**零第三方依赖**。

```bash
# 1) 逐 delta 演示（含回退与字段投影）
python -m pstream demo

# 2) 同算法两种策略的缩放/内存对照（去掉 --quick 跑 9K / 17K）
python -m pstream bench
python -m pstream bench --quick --repeats 1

# 3) 零依赖单元测试
python -m unittest discover -s tests -t .
```

`demo` 输出示例（节选，每个 delta 1 个字符）：

```text
 #  delta  status     snapshot
--  -----  ---------  ----------------------------------------------
 1  '{'    streaming  {}
...
11  '"'    streaming  {"title": ""}
12  'H'    streaming  {"title": "H"}
13  'i'    streaming  {"title": "Hi"}
22  '1'    streaming  {"title": "Hi", "n": 1}
23  '.'    streaming  {"title": "Hi"}          ← 1. 还不是合法数字，值被回退
24  '5'    streaming  {"title": "Hi", "n": 1.5}
...
57  '}'    done       {"title": "Hi", "n": 1.5, "ok": true, "tags": […]

投影示例（声明字段，缺失补 None）
  prefix   : {"title": "Hi", "n": 1.
  snapshot : {"title": "Hi"}
  filled   : {"title": "Hi", "n": null, "ok": null, "tags": null, "note": null}
```

作为库使用：

```python
from pstream import PartialParser, fill_missing

parser = PartialParser()
for delta in ["\x60\x60\x60json\n", '{"title": "Hi", ', '"n": 1.', "5, ", '"ok": true}']:
    snapshot = parser.feed(delta)
    print(parser.status, snapshot)
# 输出：
# preamble None
# streaming {'title': 'Hi'}
# streaming {'title': 'Hi'}              ← 收到 `1.`：n 被回退，不在快照里
# streaming {'title': 'Hi', 'n': 1.5}
# done {'title': 'Hi', 'n': 1.5, 'ok': True}

print(fill_missing(parser.snapshot(), ["title", "n", "note"]))
# {'title': 'Hi', 'n': 1.5, 'note': None}
```

## 语义表（前缀 → 快照）

| 输入前缀 | 快照 | 规则 |
|---|---|---|
| `{"a": "xy` | `{"a": "xy"}` | 未闭合字符串补全到当前 |
| `{"a": "x\` / `{"a": "x\u00` | `{"a": "x"}` | 悬挂转义 / 不完整 `\uXXXX` 暂不显示 |
| `{"a": "\ud83d` | `{"a": ""}` | 半个 emoji 代理对先扣住 |
| `{"a": "\ud83d\ude00` | `{"a": "😀"}` | 低代理到达后合成 |
| `{"a": [1, 2` / `{"a": {` | `{"a": [1, 2]}` / `{"a": {}}` | 未闭合容器隐式闭合 |
| `{"a": 1, ` | `{"a": 1}` | 尾逗号不贡献 |
| `{"a": "x", "b` | `{"a": "x"}` | 悬挂的键不显示 |
| `{"a": 1` → `{"a": 1.` | `{"a": 1}` → `{}` | 未完成的 `1.` 使该成员回退消失 |
| `{"a": 1.5` → `{"a": 1.5e` | `{"a": 1.5}` → `{}` | 指数未完成同样回退 |
| `{"a": tru` | `{}` | 未完成字面量不显示 |
| `{"a": true` | `{"a": true}` | 完整字面量立即可见（下一个字符非分隔符则 `invalid`） |
| `{"a": 1, "a": 2` | `{"a": 2}` | 重复键 last-wins，位置取首次出现 |
| `{"a": 1}extra` | `{"a": 1}`（`done`） | 根值之后的内容忽略 |
| `{"a": 01` / `{"a": "x\q` / `{"a": ]` | `None`（`invalid` 粘滞） | 违反 JSON 语法 |

## 验证与对照数据

单元测试（零依赖）：

```text
$ python -m unittest discover -s tests -t .
Ran 77 tests in 2.294s
OK
```

标准库基准 `python -m pstream bench`（chunk = 4 字符，耗时取 3 次中位数；同一解析算法，只换「从头重解析」与「单遍增量」）：

| 文档 | 字符数 | delta 数 | 从头重解析 (ms) | 单遍增量 (ms) | 加速 |
|---|---:|---:|---:|---:|---:|
| 0.7K | 688 | 172 | 30.58 | 0.84 | 36.6x |
| 2.6K | 2648 | 662 | 451.06 | 3.57 | 126.4x |
| 9K | 8868 | 2217 | 4507.76 | 10.44 | 431.8x |
| 17K | 17388 | 4347 | 17539.32 | 23.49 | 746.5x |

保留全部快照的常驻内存（9K，2217 个快照）：朴素全量副本 **61,123.5 KiB** vs 路径共享 **577.5 KiB（105.8x）**；单遍扫描吞吐约 **2.04 M chars/s**（64 字符 delta）。

真实上游内核对照 `scripts/oracle_upstream.py`（jiter 0.21 / pydantic 2.14 / 上游 2.8.4；明细见 `results/oracle_upstream.json`）：

| 文档 | delta 数 | 上游内核：每 delta 剥前导 + jiter 全量重解析 (ms) | 本实现 `feed`（含快照构造）(ms) | 加速 |
|---|---:|---:|---:|---:|
| 0.8K | 172 | 0.66 | 0.99 | 0.7x（小文档持平，略慢） |
| 3K | 662 | 7.83 | 3.25 | 2.4x |
| 9K | 2217 | 68.55 | 11.37 | 6.0x |
| 18K | 4347 | 266.67 | 22.92 | 11.6x |

- **前缀等价**：38 文档 × 4 前导 × 4 切分 = **28,006 次比较，0 失配**（对照 `jiter.from_json(strip(prefix).encode(), partial_mode="trailing-strings")`）。
- **内存**：9K 文档全部 2217 个快照保留，上游朴素解析结果 26,819.7 KiB vs 577.8 KiB（**46.4x**）。
- **端到端参考**：上游 `structured_stream()` 跑同一份 9K 文档 **194.8 ms**（含 pydantic `Partial[Report]` 每 delta 重校验与上游文本累积）；本实现内核 11.4 ms。注意两者产出类型不同（raw 快照 vs 带类型模型），这里只作量级参照，不作等价替换声明。
- **围栏劫持对照**：```` {"code": "```json\n{\"a\": 1}", "note": "hello"} ```` → 上游最终 `None`；本实现最终为完整对象，`upstream_none_prefixes` 与 `mine_none_prefixes` 在结果文件里逐项记录。

## 设计取舍与边界

- **只对「合法 JSON 的前缀」承诺语义**。对照 jiter 的 `trailing-strings` 是在合法文档的前缀上成立的；如果你拿一段已经语法损坏的文本喂进来，本实现立刻进 `invalid` 并保持返回 `None`（不尝试从损坏处恢复），这与「partial 解析失败就不产出快照」的用法一致。
- **根对象是默认契约**（与上游 helper 的入口假设相同：先找 `{`）。要解析根为数组/标量的流，用 `PartialParser(start="any")`——首字符视为根值起点，不要散文。
- **不做类型校验，也不假装是 pydantic**。上游每个 delta 有约 60% 的时间花在 `Partial[Model]` 重校验上；本仓库只提供 `fill_missing` / `dig` 这类字段投影，不实现别名、自定义校验器、联合类型分派。要类型安全，请把本快照器当作解析核，把校验留给你的模型层（或按份额只在有意义时校验）。
- **提交时有一次 C 层拷贝**：快照构造是 O(深度) 的叠加视图；但当数组追加元素 / 对象提交成员时，冻结基座要重建一次 `tuple`/`dict`（总拷贝量按提交次数计为 O(项数²) 次引用拷贝，均在 C 层）。对常规结构化输出（KB 级）可忽略；超大数组（万级以上元素）可换分块持久向量，本轮未做。
- **提前开岗的 `start="object"` 不回溯重判**：如果散文里先出现 `{`、后面才出现 ```` ```json ```` 围栏，流式无法预知未来，会把第一个 `{` 当起点；上游因为每次全串重扫会在围栏处「改判」。这是为了修掉字符串内围栏劫持而有意选择的单向语义，已用单测固定。
- **数字/字符串的数值边界**：整数按 Python 任意精度 `int`，浮点按 `float`（与 `json.loads` 一致）；不支持 `NaN`/`Infinity`（非合法 JSON）；未完成数字在根层（`start="any"` 且根是裸数字）时快照为 `None` 而非报错，属宽松超集。
- **范围**：这是解析内核，不是 `StreamResponse` 的替代品；不处理工具调用块、思考块、文本累积的二次拷贝等问题。

## 目录结构

```text
pstream/
  parser.py    单遍可续扫的容错 JSON 状态机（帧栈、字符串/数字/字面量、前导围栏）
  nodes.py     FrozenObject / FrozenArray：路径叠加视图与 to_plain
  project.py   fill_missing / dig 字段投影
  report.py    CJK 等宽表格
  bench.py     同算法 naive 重解析 vs 单遍增量的缩放与内存基准
  cli.py       python -m pstream demo|bench
tests/         77 个纯标准库 unittest
scripts/
  oracle_upstream.py   可选：与真实 jiter / 上游栈对拍与计时
results/
  oracle_upstream.json 最近一次对拍结果（本机实测）
```

## License

MIT（© 2026 hft25）。
