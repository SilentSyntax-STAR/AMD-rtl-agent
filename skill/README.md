# Skill 包说明

本目录是 RTL Agent 的**技能库**，主要从测试中的出现的各种常见错误和团队Verilog HDL知识积累而成。

- 技能总数：**10条**
- 目录格式：`skill/<skill-name>/SKILL.md`为skill主文件，相关参考文件在对应的`skill/<skill-name>/reference/`文件夹下面。

---

## 1. 目录结构

```
skill/
├── README.md                                       # 本文件
├── rtl-interface-and-legal-rtl/                    # 接口规则与合法 RTL（Core，每题都会附带）
│   └── SKILL.md
├── rtl-fsm-state-semantics/                        # 状态机相关
│   ├── SKILL.md
│   └── reference/moore_mealy_skeletons.md          # Moore/Mealy型状态机骨架
├── rtl-protocol-and-window-semantics/              # 序列检测与窗口协议
│   ├── SKILL.md
│   └── reference/window_k_of_n_skeleton.md         # 窗口协议骨架
├── rtl-serial-and-shift-semantics/                 # 串行与移位
│   ├── SKILL.md
│   └── reference/shift_direction.md                # 移位方向相关
├── rtl-counter-and-recurrence-semantics/           # 计数器与递推
│   ├── SKILL.md
│   └── reference/{bcd_cascade,lfsr_templates}.md   # BCD计数器、LFSR模板
├── rtl-truth-table-semantics/                      # 真值表相关（含卡诺图）
├── rtl-waveform-trace-semantics/                   # 波形时序图
├── rtl-combinational-vector-semantics/             # 组合向量与位操作
├── rtl-sequential-logic-discipline/                # 时序逻辑相关（含复位规则和时钟说明）
└── rtl-pipeline-and-multicycle-semantics/          # 流水线与多周期
```

---

## 2. 技能加载逻辑

### 2.1 加载方式

skill被加载存在两种方式：**题面关键词/解析器命中**和**LLM显式调用**。
这两种方式会在agent获取题目的初期进行，由两侧各给出一个skill列表。然后，按照以下逻辑决定哪些skill真正进入上下文：

| 优先级（0为最高）| 条件                   | 说明                                            |
|----------------|-----------------------|------------------------------------------------|
| 0              | **题面解析器命中**      | 题面中存在Kmap/真值表/波形表/状态表，对应技能强制入选 |
| 1              | 关键词命中**且**LLM选中 | 二者同时命中，优先加载                             |
| 2              | 其他情况               | 按权重与命中数排序                                |

- **Core 技能永远排在最前**（当前只有 `rtl-interface-and-legal-rtl`）。
- 重要性较高的skill会被放在尾部，因为模型对于上下文的首尾两端的注意力较强，中间部分在超出skill加载预算的时候将会被丢弃。

### 2.2 注入上下文

- skill中的`Evidence`章节对于LLM而言无用，注入前会被丢弃。
- 参考文件直接进入上下文，无需显式加载。
- 相同段落只存在一份（主要针对`Output Format`）。
- 在生成和修复阶段，skill都会进入上下文。

### 2.3 预算与裁剪

- skill加载上限 `CONTEXT_CHARS = 51200`。
- 超预算时 `trim()` **只删中间的部分**。
- **Core技能**与优先级高的技能（处于尾部）保留。

---

## 3. 技能一览

| 技能 | 类型 | 解析器 | 规则 | 权重 | 参考文件 |
|---|---|---|---|---|---|
| `rtl-interface-and-legal-rtl` | **Core** | — | 9 |  12 | — |
| `rtl-fsm-state-semantics` | route | `fsm` | 11 | 20 | `moore_mealy_skeletons.md` |
| `rtl-protocol-and-window-semantics` | route | — | 9 | 18 | `window_k_of_n_skeleton.md` |
| `rtl-serial-and-shift-semantics` | route | — | 13 | 18 | `shift_direction.md` |
| `rtl-counter-and-recurrence-semantics` | route | — | 9 | 17 | `bcd_cascade.md`, `lfsr_templates.md` |
| `rtl-truth-table-semantics` | route | `kmap`, `table` | 6 | 16 | — |
| `rtl-waveform-trace-semantics` | route | `waveform` | 4 | 14 | — |
| `rtl-combinational-vector-semantics` | route | — | 8 | 15 | — |
| `rtl-sequential-logic-discipline` | route | — | 6 | 18 | — |
| `rtl-pipeline-and-multicycle-semantics` | route | — | 5 | 16 | — |

---

## 4. 各技能简介

### 4.1 `rtl-interface-and-legal-rtl`（Core）

主要针对模块头与端口契约、结构合法性、`always` 里的赋值目标、编译期报错的修补方式。

### 4.2 `rtl-fsm-state-semantics`（fsm）

主要是针对状态机的各种说明，具体包括Moore/Mealy型状态机分别怎么写、One-hot类题目怎么处理、什么时候允许无条件的状态转移等。以及可以配合parse工具使用，帮助LLM理解题面中的状态转移图/表。

### 4.3 `rtl-protocol-and-window-semantics`

序列检测器与窗口协议，具体包括重叠/连续/有间隔的匹配、固定窗口、串行帧、握手等。

### 4.4 `rtl-serial-and-shift-semantics`

串行流拼接、移位寄存器、历史缓冲、LFSR抽头、大小端等。

### 4.5 `rtl-counter-and-recurrence-semantics`

计数器、定时器、BCD级联、LFSR、递推等。

### 4.6 `rtl-truth-table-semantics`（`kmap`/`table`）

专门处理Kmap和真值表类题目，配合parse工具使用，让LLM能够更好地理解图表信息。

### 4.7 `rtl-waveform-trace-semantics`（`waveform`）

专门处理波形表类题目，配合parse工具使用，让LLM能够更好地理解图表信息。根据从组合到时序、从简单逻辑门到简易状态机的顺序尝试还原电路。

### 4.8 `rtl-combinational-vector-semantics`

主要处理向量位宽、切片、拼接、符号扩展、零扩展等。

### 4.9 `rtl-sequential-logic-discipline`

时序逻辑基础，主要告诉LLM需要判断复位类型、哪些寄存器需要复位、同步和异步的区别等。

### 4.10 `rtl-pipeline-and-multicycle-semantics`

专门处理流水线/多周期问题，需要题面明确指出。该skill从RTLLM数据集中的部分题目总结而成，在Verilog Eval v2数据集中并没有直接对应关系。