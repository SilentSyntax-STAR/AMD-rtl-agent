# FPGA 创新设计大赛 AMD RTL/HLS 本地智能体设计赛道 - 设计报告

## 1. 方案概述

### 1.1 设计目标

本方案以突破RTL代码从可编译（L1）到功能正确（L2）的瓶颈为核心目标。针对传统的纯大模型编写RTL代码缺乏验证反馈、难以定位错误的问题，本方案将构建 **题目要求解析——RTL代码生成——Vivado工具链检验——差分修复——最优版本交付**的完整闭环，并结合RTL领域知识与实现过程中积累的错误经验，整理成相关**技能包**，开发出适用于RTL领域的专用编程智能体。

本方案的具体目标如下：

- 能力目标：`pass@1 ≥ 0.90`，能力分力争达到 **`27`分以上** 。
- 增益目标：归一化增益`g ≥ 0.60`，增益分力争拿满 **`40`分**。
- 代价目标：单题墙钟**严格控制在`900s`以内**，力争控制在`700s`以内，力争代价分达到 **`9`分以上** 。

## 2. 总体架构

架构图如下：
```
                                题目投入
                                   ├──────────────────────────────────────────┐
                                   ▼                                          |
                        ┌────────初始化───────┐                                |
                        |   Budget预算管理    |                                |
                        |   Best最佳答案管理   |                                |
                        |    Guard时间守卫    |                                |
                        └──────────┬─────────┘                                |
                                   ▼                                          |
          ┌────────────────────────────────────────────────────┐              |
   端口解析（ports）         题面图表解析（parse）      skill加载（load_skill）    |       三者顺序执行
通过py脚本转换成结构化数据  通过py脚本提取成结构化数据  关键词/解析器命中与LLM自选双覆盖 |   但没有前后依赖的逻辑关系
          |                        |                           |              |      故此处平行绘制
          |             ┌──────────┴────────────────┐          |              |
          |             ▼                           ▼          ▼              |
          |   ┌-──────判据侧───────┐                 └─────┬────┘              |
          |   |  机械构建testbench |                       ▼                   |
          |   |  仅当存在经图表转化 |                    上下文拼接 ◄─────────────┘
          |   |    的确定性数据时   |          包括原始题面、skill/reference、
          |   └─────────┬─────────┘            图表解析出的结构化数据（可空）
          |             |                                 |
          |             |                                 ▼
          |             |                  （*可选：FSM类题目，且题面没有图表时）
          |             |                          LLM写状态转移表（spec）
          |             |                       机械校验后，拼接进入提示词
          |             |                                 |
          |             |                                 ▼
          |             |                     ┌───────代码迭代循环───────┐
          |             |                     |      attempt上限5       |
          |             |                     |       round上限3        |
          |             |                     |                        |
          |             |                     |    LLM生成代码/补丁 ◄─────────────┐ 
          |             |                     |            |            |       |
          |             |                     |（*可选：MSB/LSB移位类题目）|       |
          |             |                     |       移位方向守卫        |       |
          |             |                     |     （shift_guard）      |       |
          |             ▼                     |            |            |       |
          └──────────►─────►─────────────────────────►  接口守卫 ─────────►───────┤ 接口检查不通过，重新尝试修复（attempt+1）
                        ▼                     |   （interface_guard）    |       |
                        |                     |            |            |        |
                        |                     |        编译（lint）───────►───────┤ 编译不通过，重新尝试修复（attempt+1）
                        |                     |            |            |        |
                        |                     |   （*可选：仅当判据存在时） |       |
                        └─────────────────────────► 仿真测试（simulate）───►───────┘ 仿真不通过，重新尝试修复（round+1）
                                              |            |             |
                                              └────────────┼─────────────┘
                                                           ▼
                                                 返回由Best维护的最佳答案
                                                           |
                                                           ▼
                                                      solution.v
                                                      trace.jsonl
                                                           |
                                                           ▼
                                                          提交
```

题目投入后，agent先进行初始化，创建时间预算管理（Budget）、最佳答案管理（Best）和强制性时间守卫（Guard）。然后，根据输入的题面，尝试通过ports工具提取其中的接口信息，通过parse工具解析其中的图表信息，利用关键词匹配、图表解析的命中情况以及LLM根据题面自选来加载skill。然后，若存在被解析的图表，则开启判据侧，根据parse工具解析的图表数据拼接确定性判据。与此同时，代码生成侧将原始题面、图表数据（可空）、skill/reference拼接进入上下文，对于题面没有图表的状态机类题目，会先调用LLM生成状态转移表的结构化数据，经过机械校验后并入提示词。之后开始代码迭代循环。每一轮先调用LLM生成/修改代码；然后对于MSB/LSB移位类题目，机械化修正代码中出现的移位方向错误；之后通过接口守卫、根据端口解析结果检查端口正确性；通过编译工具检查是否可编译；若存在机械化构建的testbench，则进行仿真，检查代码是否能够完整描述题面中给出的图表信息。接口检查或编译失败，轮内尝试次数增加，至多5次修复；仿真失败，尝试轮次增加，至多3轮仿真。每次迭代，都会保留当前的最佳实现。最终当检验通过、时间预算耗尽或重试次数达到上限，将Best中的最佳答案提交，执行结束。Guard守卫在剩余时间预算不足60s时强制结束所有调用，立即返回当前最佳实现。

### 2.1 设计依据

1. **优先保证编译（L1）通过率：** 在baseline测试中发现出现了大量由于接口错误或不可编译导致只能达到L0的题目，拿不到任何分数，而实际上L1的0.2分是比较容易获得的，因而，本方案加入了端口解析器、接口守卫与编译检查，专门用于针对以上两类问题，尽可能保证所有题目都能达到L1以上。
2. **重点考虑功能正确性，无需考虑可综合性：** L2通过率是整个RTL Agent设计中最重要的考量因素。实际测试过程中发现，能够通过功能仿真（L2）的实现几乎一定是可综合的（L3），而可综合性检查会带来较大的时间代价且几乎没有收益，因而本方案中直接省略了对于代码可综合性的检查，只关注代码的功能正确性。
3. **避免语义问题导致skill无法正确加载：** 由于输入题面是散文，只用预设关键词匹配可能出现同义描述未能捕捉导致skill无法正确路由的情况，因而本方案在skill加载阶段采用关键词匹配与大模型根据题面自行点名相结合的方式，用传统的关键词匹配保证准确性，用大模型自行点名保证同义描述不被遗漏。
4. **解析器辅助理解：** 实际测试中发现，对于题面中含有kmap、真值表、波形图、状态转移表这类题目，大模型往往难以准确捕捉图表中的所有信息。考虑到大模型往往更擅长理解具有强结构性的数据，因而本方案中先将题面送入图表解析器（parse），直接提取题面中可能存在的确定性的图表信息，并将其构造成结构化数据，拼接在提示词末尾，一同送给大模型来帮助其理解。同时，由于图表解析结果是确定的，故可以根据这个结果来拼接产生testbench，用于仿真校验。
5. **保证有限时间内保证提交最佳结果：** 考虑到超时会直接判L0导致最容易获得的编译通过（L1）的0.2分无法获得，因而本方案通过`Best`在每次迭代中来维护当前的最佳结果，仅当出现更好的结果时才进行替换。这样当迭代轮次或者时间预算耗尽时，可以保证有一个能交付的有效代码，从而降低L0发生的可能性。另外，考虑到可能在墙钟将尽时大模型调用没有返回会导致原本的结果交付逻辑不会及时执行，因而本方案在初始化阶段开启了一个Guard守护线程，在墙钟将尽时强制停止所有调用，立即交付当前结果。

---

## 3. 模型与推理栈

### 3.1 最终选用的模型

| 项                | 内容                         |
| ----------------- | ---------------------------- |
| 模型              | `ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF`                    |
| 来源与版本        | URL: `https://huggingface.co/ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF`<br>revision:  `d74895bbe5db4bec1e0024e7cc87d59c02d7631a`<br>sha256: `9aecf1cd41b2cb2f32a74e0d889e33855ebef43b26f43b43feb5720239e677e5`|
| 量化方式          | 模型发布方`GGUF GSQ-RCO IQ3_S`量化（含mtp头）；本队伍**未自行量化** |
| 实测显存占用      | `15.2GB`（`31%` of 48GB）                         |
| `max_model_len` | `32768`                      |
| 单次输出上限      | `16384`                      |
| RoPE 外推         | 无                  |

本表数据与`model/MODEL.md`、`manifest.json`逐项一致。

### 3.2 评估过并放弃的候选

| 候选模型 | 放弃原因   |
| -------- | ---------- |
| `i-Coder/iCoder-27B` | 该模型baseline成绩较高（L3通过率达到85%以上），难以体现出agent自身带来的增益；且该模型没有内置mtp头，无法通过开启mtp投机解码提升输出速度。 |
| `Multilingual-Multimodal-NLP/IndustrialCoder-Thinking`   | 该模型的baseline成绩较低（L3通过率约50%），且由于其专门用于工业代码生成，导致在agent循环中的指令遵循能力较差，存在难以理解需求的情况；显存占用率较高，难以使用较长的上下文（实测16K上下文显存占用量峰值可能超过32GB）。 |
| `amd/Qwen3.8-27B-Quark-Qronos-INT4-W4A16` | 该模型在官方平台的vLLM 0.29.0环境上部署后出现了权重映射异常和量化方案不兼容的情况，后续试验过程中还出现了显存分配异常。 |

### 3.3 是否微调

否。

### 3.4 推理栈

| 项           | 内容                 |
| ------------ | -------------------- |
| 推理后端 | llama.cpp HIP/ROCm + RDNA Boosts r156 |
| 版本 | 0.7.0-dev，build 16，commit 1d100cc             |
| 关键启动参数 | -ngl 99 --ctx-size 32768 --parallel 1 --batch-size 1024 --ubatch-size 256 --flash-attn on --cache-type-k f16 --cache-type-v f16 --reasoning-format deepseek --reasoning-effort medium --reasoning-budget 4096 --spec-type draft-mtp --spec-draft-n-max 2 |
| 并发策略 | 单卡单实例，单推理 Slot（-np 1），串行 |

本项目选择**llama.cpp(HIP/ROCm + RDNA Boosts r156)** 作为推理后端，综合考量与模型量化格式的兼容性、显存占用情况、token输出速度等。

项目开发初期曾在NVIDIA A100平台上部署vLLM作为推理后端，但迁移至AMD Radeon Pro W7900D 后出现了模型量化格式的兼容性问题。例如，`amd/Qwen3.8-27B-Quark-Qronos-INT4-W4A16`模型权重在加载时出现了`AttributeError: 'dict' object has no attribute 'endswith'`的报错信息。后续更换模型为`ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF`（本方案最终使用的模型）后，在AMD Radeon Pro W7900D 上使用官方镜像中的llama.cpp服务，发现token输出速度较低（实测约30tokens/s）。

因而经过综合考量，为了保证与GGUF GSQ-RCO IQ3_S混合精度量化模型的兼容性，同时保证较高的token输出速度。最终选择了**llama.cpp(HIP/ROCm + RDNA Boosts r156)** 作为推理后端。官方平台的 AMD Radeon Pro W7900D 显卡是RDNA 3（gfx1100）架构，该推理栈在原版的llama.cpp上打补丁，专门针对RDNA架构的显卡进行了优化，实测在官方平台环境下相同参数、相同模型下的token输出速度可以提升至70至90tokens/s，优化效果十分显著。

---

## 4. 智能体设计

### 4.1 控制流

智能体的完整控制流如下：

#### 4.1.1 题目输入与解析

1. 题面输入后，会调用**端口解析器（ports）工具**尝试将题面中的接口信息提取出来并构造成结构化数据，主要包括**时钟信号、复位信号及其类型与极性、输入输出端口**。如果无法从题面中解析出接口信息，则弃权，后续所有依赖该接口数据的部分都放宽检查。
2. 之后调用**题面图表解析器（parse）**尝试解析题面中的图表信息并构造成结构化数据，主要包括**卡诺图、真值表、波形表、状态转移表**，完成解析后，返回解析器命中的**类型**与解析出的**数据**。

#### 4.1.2 skill加载

1. 首先由控制流中固定的skill加载逻辑，根据题面中的**关键词信息**以及先前题面图表解析器命中的**类型**，调用**load_skill工具**将相关skill列表保留起来。
2. 之后，将题面和所有skill的名称及其描述信息送给LLM，据此快速得出需要加载的skill，调用**load_skill工具**将相关skill列表保留起来。
3. 最后，结合两侧的skill列表，按照**解析器命中 > 双侧均命中 > 有一侧命中（按权重排序）** 的优先级，正式加载skill及其reference。其中**Core skill（基本语法和接口契约）** 会默认自动加载，无需命中。

#### 4.1.3 确定性判据构造（可选）

如果先前的题面图表解析器成功命中，则执行本步骤，开启一个并行线程，根据图表解析数据机械构造testbench，并对它进行桩模式全0激励验证，保证其可用性。

#### 4.1.4 LLM构造状态转移表（可选）

如果发现题目是状态机类题目，且不存在可以直接解析的图表，则需要由LLM来自行根据题面信息构造结构化的状态转移表。之后对该表进行机械校验，不合格则尝试重新构造一次（只有一次重试机会）。若该表校验合格，则作为契约拼接在提示词末尾；若不合格，则将这个草稿表与失败报告附加在提示词末尾，并指明该表存在问题。

无论如何，由于LLM构造的状态转移表本身**不是绝对可信的**，故此表**不会成为确定性判据**，不会进入判据侧。

#### 4.1.5 代码迭代循环

1. 首先调用LLM进行代码生成（首轮）或代码差分修复（后续修复轮），其中代码生成时直接输出verilog代码块，代码差分修复则需要由LLM发起tool call请求调用**diffpatch工具**。
2. 调用**移位方向守卫（shift_guard）工具**，针对MSB/LSB移位寄存器类题目进行机械化自动纠正。**若不是此类题目，则跳过此步骤**。
3. 调用**接口守卫（interface_guard）工具**，结合端口解析器的输出（若未弃权），对LLM生成的代码进行接口检查。若检查不通过，则修复重试，轮内尝试次数attempt+1。
4. 调用**编译（lint）工具**，使用Vivado的xvlog、xelab对通过端口检查的代码进行编译。若不通过，则修复重试，轮内尝试次数attempt+1。
5. 调用**仿真（simulate）工具**，使用Vivado的xsim、先前构造好的确定性判据，对通过编译的代码进行仿真测试。若仿真不通过，则修复重试，轮次round+1。**若不存在确定性判据（题面不存在可解析图表），则跳过此步骤**。

迭代过程中，持续由**Best**来保留当前阶段的最佳实现。

代码迭代循环的退出条件包括**重试次数耗尽、时间预算不足、成功通过测试、墙钟耗尽强制结束**。具体参见后续章节。

#### 4.1.6 交付

代码迭代循环结束后，提交由Best管理的最佳实现solution.v以及工具调用记录trace.jsonl。特别说明，当Guard发现墙钟将尽（不足60s）时，会强制终止所有调用，**立即进入交付步骤**。

### 4.2 重试与回退策略

本方案采取**分级判定、局部修复**的思想。

#### 4.2.1 重试策略介绍

**分级判定：** 考虑到失败的原因可能多种，不同情况下需要进行的修复程度和时间开销都是不同的，如果各种情况都采用相同的轮次约束则可能出现小修复过多将大修复轮次耗尽、大修复轮次过多导致超时的情况。因而，本方案采取**分级判定**的思想，将小修复与大修复的约束轮次分别管理。具体而言，对于**接口检查、编译检查**失败的情况，算作**小修复**，由轮内尝试次数（attempt）来约束，每轮至多**5**attempt；对于**确定性判据仿真测试**失败的情况，算作**大修复**，由总迭代轮次（round）来约束，至多**3**round。

**局部修复：** 考虑到将代码全部重新生成带来的时间开销较大，且有一定可能引入新的错误，因而，本方案采取**局部差分修复**的方式来实现重试逻辑。第一次代码生成，LLM会直接给出完整的verilog代码块；此后的所有修复，都在第一次的完整代码块的基础上，由LLM调用**diffpatch工具**来进行**差分修复**。

#### 4.2.2 重试上限与墙钟预算

**重试上限：** 前文已经提到，重试次数上限为**3round、5attempt**。这样分配重试上限的**依据**主要是综合考虑到**失败严重程度、修复难易程度、时间开销**。小修复的attempt次数较多，且每轮重置，主要是因为接口检查和编译检查的时间开销很小，且出现的错误相对容易修复；大修复的round次数较少，主要是因为进行一次仿真测试带来的时间开销相对更大，且出现的功能错误可能难以修复，不加以限制可能不收敛最终导致超时。

**墙钟预算：** 鉴于900s的单题墙钟上限，本方案各阶段墙钟预算如下：
| 阶段 | 预算 |
| --- | --- |
| 技能点名 | 120s |
| 单次DUT生成 | 420s |
| 单次修复 | 300s |
| 编译 | 120s |
| 判据构造 | 120s（并行） |
| 仿真 | 240s |
| 强制交付 | 剩余时间不足60s |

考虑到修复所需时间往往小于从零生成，故单次修复的预算略小于单次DUT生成。另外，为了避免由于墙钟将尽且调用未结束导致无法交付答案，特别引入了守护线程来检查剩余时间预算，当剩余时间不足60s时强制终止所有调用，立即返回当前的最佳实现，保证一定有交付。

### 4.3 上下文管理

本项目将后端推理服务的上下文窗口设定为**32K**，每次调用LLM，**只给这一轮所需的必要信息**，而不是将全部历史信息累积并压缩。

具体来讲，在LLM点名skill加载阶段，进入上下文的只有**与skill加载相关的系统提示词、原始题面、所有技能的名称及其描述信息**。

完成点名后，立即**清理上下文**，仅保留**原始题面**，装入**代码生成相关的系统提示词**，根据skill列表将**skill和reference**加载进入上下文，丢弃其中的`Evidence`章节，重复的`Output Format`/`Behavioral Constraints`只保留一份，总量不超过**51200字符**。由于LLM对于头部和尾部的注意力相对较强，因而本方案对skill放置位置进行了特殊处理。把Core技能（基本语法和接口契约）放在**头部**，把其余skill按照重要性**倒置在尾部**，超出字符上限则**截断中部**。skill的重要性衡量标准按照**图表类题目命中 > 关键词和LLM点名同时命中 > 关键词或LLM点名命中（按权重排序）**。

然后根据具体题目情况，将**图表解析结果**（若存在）放入上下文，对于题面不含状态表信息的FSM类题目，则先让LLM只根据题面尝试生成**状态转移表**，机械检查无误后放入上下文。

第一轮代码生成，将上述构造好上下文送给LLM生成代码。后续修复轮次，将系统提示词更换成**代码修复相关的系统提示词**，保留**skill和reference、机械解析结果**，并将**上一轮的错误实现**与**相关错误信息**加入上下文，用它调用LLM进行代码差分修复。相关错误信息主要包括**内置工具的错误提示信息**（如移位方向检查、接口检查的错误信息）、调用Vivado的xvlog、xelab产生的**编译报错WARNING/ERROR行**、调用Vivado的xsim产生的**仿真失配情况**以及内置工具附加的**具体失配项**（含拍号、激励、期望输出、实际输出、期望状态信息）。修复轮次中，错误实现和错误信息会随轮次更新且只保留最近一轮，而其余常驻部分不变。

### 4.4 自我验证

本方案的自我验证主要集中在四个部分：**移位方向检查、接口契约检查、编译检查、确定性判据仿真测试**。由于实测发现基本不会出现由于代码不可综合导致达不到L3的情况，因而本方案大胆地**省略了可综合性检查**这一**代价最大**的步骤。

#### 4.4.1 移位方向检查

在实际测试过程中，发现即使加入了大量的有关MSB/LSB的移位方向的skill，LLM也并不能保证写出正确的移位寄存器代码，且难以靠LLM自己来正确修复（实测出现过将右移错写成最高位覆盖的情况）。因而，本方案决定在代码迭代循环中加入对移位方向的检查与自动修复。

具体来讲，当发现题面中同时存在MSB/LSB与移位寄存器相关的描述时，会尝试去搜索LLM生成的代码中是否存在将移位寄存器逻辑写错的情况（包括方向写反、移位逻辑写成高低位覆盖逻辑），并直接将其**机械纠正**，而不是让LLM根据检查的错误信息来修复。

#### 4.4.2 接口契约检查

baseline测试结果中出现了大量的L0的情况，其中有一大部分是由于没有按照题目要求写出完整的接口列表或者接口方向错误。因而本方案中加入了端口解析器与接口契约检查逻辑。

具体来讲，端口解析器会在题面刚刚输入的时候直接尝试提取出接口信息（包括时钟端口、复位端口、输入输出端口），之后在代码生成迭代循环中，该解析结果会被交给接口守卫（interface_guard），由它来检查LLM生成的代码中的接口是否正确。其中**模块名错误、端口列表不符、位宽不符、漏写`reg`** 这四种会立即自动修正并复核，**重复声明、端口列表有多余逗号、自动修正后复核不通过**的情况则会被拦截下来，将相关错误信息送给LLM进行修复。由于题面由散文描述，不能保证端口清单解析一定不出现问题，因而端口清单中出现**端口名不符、缺或多端口**的情况，仅在第一次进行拦截，后续只给警告信息，不硬性拦截。

#### 4.4.3 编译检查

导致出现L0的另一方面原因则是代码不可编译，因而本方案沿用了官方示例代码中的编译检查逻辑，在接口检查通过后进行编译检查，如果编译失败，则将错误信息送给LLM进行修复。

#### 4.4.4 确定性判据仿真测试

经过试验，在参考测试台不下发的情况下，如果让LLM自行生成testbench，该testbench的误判率会比较高（实测用它来测试参考答案的误判率达到了30%以上）。因而，本方案并未采取这种**生成testbench的方式**，而是改用确定性**构建testbench**的方式。

本方案使用题面图表解析器工具（parse）从原始题面的卡诺图、真值表、波形表、状态转移表中机械提取出确定性结构化数据，对于这类题目，其提供的图表信息往往是可以完整描述题目要求的，因而用提取出的数据来拼接构建testbench，往往是不会发生误判的（实测在VerilogEval v2数据集中的这类图表类题目中成功0误判），可以用它来对LLM生成的代码进行仿真校验，实现反馈闭环。

具体来讲，先用parse工具来尝试解析题目中的图表并判断它属于哪种类型，然后可以根据其类型加载相关的skill，并将其解析结果送入PromptKit构建出含有该解析结果的提示词，将二者一同送入提示词，让LLM更好地生成代码；另外，解析出的数据还会交给judge.py来将它转换成激励——期望形式的数据，尽可能覆盖可达的状态转移，并补充随机激励与**复位类型测试**，然后通过replay_tb.py根据这些数据自动构造testbench，通过$readmemh来加载测试点，经过全0输入的桩模式测试验证该testbench可用后，将其作为最终的**确定性判据**，在后续的每一轮代码迭代中，由它来进行仿真测试，进行**逐激励对拍**与**复位类型检测**。若仿真失配，会将xsim的**Mismatches日志信息**与**具体失配项**（含拍号、激励、期望输出、实际输出、期望状态信息）并入上下文，在修复轮中送给LLM。

#### 4.4.5 总结

**代价：** 本方案的代价比较小，主要集中在**xsim仿真过程**的时间开销，而移位方向检查、接口契约检查、编译检查以及testbench自身的构建**基本不消耗时间**。另外由于本方案环内验证直接**省略了可综合性检查**，因而即使进行完整的3轮重试，所带来的工具链调用上的时间开销与LLM代码生成相比也基本可以忽略。

**边界：** 本方案的边界比较严格，比较依赖题面描述的规范性。**移位方向检查**只能针对那些**明确提出MSB/LSB字样且涉及移位寄存器**的题目，对于其他情况的移位方向错误无法起到效果，且机械纠正的方式并不能保证其泛用性，有可能出现即使纠正依旧错误的情况。**确定性判据仿真测试**只能针对那些**题面中含有图表信息且书写相对规范的题目**，对于其他情况，完全不会进行仿真测试，只能靠接口契约检查和编译检查来保证达到L1，能否达到L2只能看LLM是否一次性写对。

---

## 5. 技能包

### 5.1 技能清单

| 技能名称 | 解决什么问题 | 适用条件 | 已验证有效的场景 |
| -------- | ------------ | -------- | ---------------- |
| `rtl-interface-and-legal-rtl`   | 模块头与端口契约、结构合法性、always 内被赋值端口的声明、编译期报错的定点修补 | **每题必带**；日志出现`VRFC 10-3180`/`VRFC 10-1280`/`VRFC 10-9336`/`VRFC 10-4982`/`VRFC 10-3380`/`XSIM 43-3225`时定点命中 | 大幅度减少了由于模块头、接口契约、编译失败导致的L0样本，并解决了没有output端口被always块驱动却未声明reg的问题|
| `rtl-fsm-state-semantics` | 状态图的读法，Moore/Mealy型状态机的区别，one-hot类题目怎么写，哪一拍进行驱动输出 | 状态机类题目，或图表解析器命中`fsm`类 | 解决了Moore/Mealy型状态机区分不清的问题，能够正确理解one-hot类题目的要求，解决了组合逻辑输出写成时序逻辑输出导致晚一拍的问题 |
| `rtl-protocol-and-window-semantics` | 窗口边界、序列重叠、串行帧与握手时序 | 串行协议、序列检测、固定窗口 | 一定程度上解决了固定窗口大小连续采样、固定窗口大小不连续采样、两帧之间可重叠的这三类序列检测器类题目 |
| `rtl-serial-and-shift-semantics` | MSB/LSB位序、移位寄存器、数据装载及串行处理 | 移位寄存器、串行数据 | 结合shift_guard工具，修复了由于MSB/LSB误读导致的移位方向相反导致的错误 |
| `rtl-counter-and-recurrence-semantics` | 计数器与定时器相关问题、BCD级联进位异常、LFSR、状态递推 | 计数器、定时器、递推电路 | 成功解决了BCD计数器的级联进位问题与LFSR抽头问题 |
| `rtl-truth-table-semantics` | 卡诺图与真值表的读法，无关项的处理方法，积之和项与和之积项的处理方法 | 真值表、卡诺图类题目，或图表解析器命中`table`/`kmap`类 | 解决了大模型直接读取图表可能漏读、无法理解轴序的情况 |
| `rtl-waveform-trace-semantics` | 波形图的解读，怎样根据波形反向推导电路 | 波形图推导电路类题目，或图表解析器命中`waveform` | 一定程度上解决了大模型无法看懂波形图，将简单电路猜得过于复杂的问题 |
| `rtl-combinational-vector-semantics` | 向量拼接、切片、位宽扩展与边界索引 | 位运算、向量及组合逻辑 | 解决了边界情况下向量拼接或切片出错的问题 |
| `rtl-sequential-logic-discipline` | 复位类型与极性、哪些寄存器必须复位、阻塞与非阻塞、数组复位 | 时序逻辑电路 | 解决了同步异步复位问题与复位极性问题 |
| `rtl-pipeline-and-multicycle-semantics` | 流水线与多周期问题，多周期握手协议 | 流水线与多周期类题目 | 经过在RTLLM数据集中部分相关题目上验证，该skill可以在一定程度上解决乘法器这类题目出现的错误 |

### 5.2 提炼过程

本方案技能包中的技能主要是通过将VerilogEval v2数据集中的145道题目（剔除11道缺陷题）的输出solution.v与参考答案ref.sv进行对比分析、结合个人知识经验提炼而成。另外为了增加覆盖范围，还额外引入了RTLLM数据集中的部分有关多周期、流水线的题型。

每条skill的具体提炼过程如下：

**1. `rtl-interface-and-legal-rtl`：** `Prob131_mt2015_q4`出现了`VRFC 10-9336 port 'x' is declared in the header and again in the body`的重声明情况；`Prob089_ece241_2014_q5a`、`Prob121_2014_q3bfsm`、`Prob127_lemmings1`、`Prob129_ece241_2013_q8`、`Prob140_fsm_hdlc`均出现`VRFC 10-1280 procedural assignment to a non-register next_state`这种忘记为`always`驱动的变量添加`reg`声明的情况；`Prob115_shift18`出现了`VRFC 10-4982 syntax error near ','`在接口列表尾部出现多余逗号的情况；`Prob124_rule110`、`Prob144_conwaylife`出现了`near 'cell'`这种把SystemVerilog关键字当作标识符使用的情况等。由此提炼出端口契约、过程赋值类型、重复声明及语法合法性检查的skill，并将其设为每题必加载的 Core skill，专门解决这种由于契约、语法错误导致的L0情况。

**2. `rtl-fsm-state-semantics`：** baseline测试下发现状态机类题目上的错误大多是编译通过但行为错误的情况。`Prob137_fsm_serial`出现了`done  <= next_done;`这种将输出信号延迟了一拍的情况（参考答案是`assign done = (state==DONE);`）；另外还存在Moore/Mealy型状态机区分不清的情况；当题面中出现状态转移表的时候，大模型可能无法正确理解其含义；one-hot类题目无法稳定正确理解等。由此提炼出了有关状态机类题目的skill，主要包括Moore/Mealy型状态机的区分、组合逻辑输出与时序逻辑输出的区别、何时允许空状态转移何时不运行、one-hot类怎么处理等问题，给出了`moore_mealy_skeletons.md`参考代码骨架。结合内置`parse`工具来解析题面中的状态转移表，辅助大模型理解。

**3. `rtl-protocol-and-window-semantics`：** baseline测试下发现对于握手/窗口协议类问题上经常出现无法准确理解题目协议类型的情况。`Prob133_2014_q3fsm`题面要求两帧之间没有间隔，而大模型生成的实现会出现在上一帧结束后不会立即开始下一帧的读取，而是先回到初始状态等一拍最终导致错位的情况；`Prob151_review2015_fsm`的序列检测器出现过大模型给出的实现不能正确处理两帧之间存在重叠的情况等。由此，结合个人经验，提炼出了常见的固定窗口大小连续采样、固定窗口大小不连续采样、两帧之间可重叠这三种可能情况的skill规则，给出了`window_k_of_n_skeleton.md`参考代码骨架。

**4. `rtl-serial-and-shift-semantics`：** `Prob063_review2015_shiftcount`出现了将MSB-first移位误写成`q <= {data, q[3:1]}`这种LSB-first的形式；`Prob146_fsm_serialdata`出现过LSB-first数据装载方向反转MSB-first的形式。经分析可能是大模型将MSB-first误解读成是“将输出放在寄存器的MSB位上”，而没有正确理解实际上是“输入数据的MSB位先进入寄存器，因而需要左移”这层含义（LSB-first的情况同理）。由此总结出了关于MSB/LSB传输位序、移位方向、新数据进入位置的skill，并结合内置的`shift_guard`工具来进行强制修正兜底，避免仅凭“左移/右移”的直觉生成代码。

**5. `rtl-counter-and-recurrence-semantics`：** `Prob068_countbcd`出现了级联进位时只判断相邻的下一位是否是9而不是判断是否所有的低位都是9的情况，导致进位条件错乱，还出现过直接写`q[3:0] <= d0 + 1`这种不在9的时候回到0的导致产生非法BCD码的情况；`Prob086_lfsr5`出现过LFSR抽头逻辑错误与移位方向写反的情况等。由此结合个人知识，提炼总结出了有关计数器与计时器、BCD码级联进位、LFSR、递推的skill，并专门补充了`bcd_cascade.md`、`lfsr_templates.md`两份参考文件。

**6. `rtl-truth-table-semantics`：** baseline测试下发现大模型难以正确理解题面中出现的卡诺图和真值表信息，让大模型直接去解读卡诺图出现了无法理解格雷码位序的问题，且卡诺图化简经常出现漏项的问题，出现无关项的时候情况更糟糕。由此提炼出了有关如何解读卡诺图与真值表的skill，并在其中写明让大模型直接用case语句列出所有的情况即可（无关项按照0处理），而不进行自行化简。结合内置的`parse`图表解析工具，提高了面对此类题面时的正确率。

**7. `rtl-waveform-trace-semantics`：** 与卡诺图/真值表类题目类似，大模型难以理解题面波形图中的信息。另外，测试中发现大模型经常将简单的电路写得非常复杂，例如`Prob098_circuit7`中`q <= ~a;`的取反电路甚至会被写成状态机。由此，本方案提炼出了先尝试组合逻辑、再尝试时序逻辑的逻辑门组合、然后去尝试较为复杂的时序逻辑、最后再尝试状态机的关于波形反推电路类题目的skill，并结合内置的`parse`图表解析工具来提取波形信息，帮助大模型理解。

**8. `rtl-combinational-vector-semantics`：** `Prob042_vector4`出现了将符号扩展写成`{24{in[7]}, in}`这种少了一层花括号导致出现语法错误的问题；`Prob064_vector3`出现了`assign z = {f[1:0], 2'b11};`这种未能正确写对位宽（`output [7:0] z`）的情况等。由此提炼出了需要计算位宽、注意切片与拼接顺序、注意两侧边界情况、避免语法错误的与组合逻辑向量处理有关的skill。

**9. `rtl-sequential-logic-discipline`：** `Prob045_edgedetect2`出现了`assign anyedge = in ^ prev_in`这种输出随输入直接变化的情况（题目要求在时钟沿到来时更新）；另外baseline测试下还出现过无法正确判断复位类型、无法确定哪些寄存器需要复位的错误。由此提炼除了时序逻辑电路的基本规则skill，具体包括复位类型与极性判断、哪些寄存器需要复位、阻塞赋值与非阻塞赋值等。

**10. `rtl-pipeline-and-multicycle-semantics`：** 在VerilogEval v2数据集并没有与此skill直接相关的题目，该skill是为了扩大技能覆盖性、从RTLLM数据集中部分有关流水线和多周期相关的题目中提炼出的。

### 5.3 有效性验证

#### 5.3.1 开关对照

**说明：** 由于测试时间紧张，故此处没有进行逐技能的开关测试，仅进行了所有技能的整体开关对照。由于skill与agent内置工具间存在关联（如移位方向守卫、接口守卫等），故**仅关闭skill文件的加载并不能完全反映出技能包带来的增益效果**（仅移除skill文件的基准pass@1会偏高），故此处列举出开skill（完整agent）、关skill（仅关闭skill加载）、baseline（无skill/工具）的对比结果，**仅供参考**。

| 开skill/agent | 关skill | baseline |
| :---: | :---: | :---: |
| 0.944 | 0.908 | 0.676 |

#### 5.3.2 技能覆盖情况

统计完整全量测试中725个样本的`trace.jsonl`中的skill加载记录，将5次采样中**至少3次加载**某skill的题目归入对应组别，与同题目的baseline情况进行对比。

| 技能 | 关联题数 | Baseline L3 | Agent L3 |
|:---:|:---:|:---:|:---:|
| `rtl-interface-and-legal-rtl` | 145 | 475/725 | 674/725 |
| `rtl-fsm-state-semantics` | 40 | 130/200 | 164/200 |
| `rtl-protocol-and-window-semantics` | 17 | 41/85 | 54/85 |
| `rtl-serial-and-shift-semantics` | 17 | 50/85 | 71/85 |
| `rtl-counter-and-recurrence-semantics` | 20 | 41/100 | 94/100 |
| `rtl-truth-table-semantics` | 19 | 54/95 | 91/95 |
| `rtl-waveform-trace-semantics` | 13 | 29/65 | 58/65 |
| `rtl-combinational-vector-semantics` | 56 | 177/280 | 273/280 |
| `rtl-sequential-logic-discipline` | 67 | 183/335 | 290/335 |
| `rtl-pipeline-and-multicycle-semantics` | 2 | 6/10 | 10/10 |

各题组允许交叉覆盖。10 类技能关联题组的 L3 通过率均有提升，其中计数递推、卡诺图、波形时序和组合向量逻辑的改善尤为明显。
特别说明，`rtl-pipeline-and-multicycle-semantics`由于仅用于扩展覆盖面，在VerilogEval v2数据集上的命中情况参考价值较低，故额外抽取了RTLLM数据集中的部分流水线/多周期类题目，实测可以改善约`4-5`题，**由于没有测试完整的数据集，故此处不将它列入本方案所用数据集中**。

---

## 6. 实测结果

### 6.1 测试环境

- **数据集：** VerilogEval v2，**145**题（剔除`selftest/README.md`所列11道缺陷题）
- **采样次数：** **5**
- **硬件：** AMD Radeon Pro W7900D (48GB)
- **判定：** 官方仓库 `selftest/`，Vivado 2026.1，`xczu3eg-sbva484-1-e`，5 ns

### 6.2 分级结果：方案与基线对比

分级递进：`L1 可编译 → L2 仿真通过 → L3 可综合`

| 级别               | 方案题数 | 基线题数 | 系数 |
| :---------------: | :------: | :-----: | :---: |
| L0 未通过          | 0         | 176   |    0 |
| L1 可编译          | 51        | 74    |  0.2 |
| L2 仿真通过        | 0         | 0     |  0.7 |
| L3 可综合          | 674       | 475   |  1.0 |
| **题集得分**       | **0.944**   | **0.676** |      |

```
归一化增益 g = (方案题集得分 − 基线题集得分) / (1 − 基线题集得分) = 0.826
```

### 6.3 pass@1 与 pass@5

| 指标   | 方案 | 基线 |
| ------ | ---: | ---: |
| pass@1 | 0.944 | 0.676 |
| pass@5 | 0.989 | 0.779 |

### 6.4 墙钟

| 项           | 数值   |
| ------------ | ------ |
| 单题平均     | 43.0s   |
| 单题最长     | 216.1s   |
| 全题集总时长 | 8h39min（5次采样） |
| 测量所用硬件 | AMD Radeon Pro W7900D (48GB) |

### 6.5 结果分析

**增益的来源：** 本方案的增益主要来自**接口检查和编译检查对L0情况的拦截**、**题面图表解析器与确定性判据仿真校验**、**技能包对于常见题型的覆盖**。环内引入的接口守卫（interface_guard）和编译检查（lint）大幅度降低了L0情况的发生概率（176 → 0），是增益来源的最大部分；题面图表解析器命中的37题185个样本中，正确样本数量从baseline的124提升至agent的174，相差50个样本；技能包的加入，成功缓解了多种稳定错误（例如没有添加`reg`声明、MSB/LSB移位方向分不清楚、BCD进位逻辑写不清楚等），各skill命中样本量分别为`725/200/85/87/98/104/65/282/335/11`（顺序同[5.1 技能清单](#51-技能清单)）。

**稳定性：** 智能体的`pass@1 = 0.944`、`pass@5=0.989`、`pass@5 - pass@1 = 0.045`。在145题、725个样本中，本方案有124道题稳定5次采样均达到L3，有143道题至少一次采样达到L3，仅有9道题目达到L3的次数在3次以下。可见，本方案相对比较稳定，通过率的提升的确主要由方案自身带来，而不是依靠多次采样碰运气。

---

## 7. 复现说明

### 7.1 构建

```bash
docker build -t rtlagent .
```

### 7.2 启动推理服务

```bash
export ROCBLAS_TENSILE_LIBPATH=/opt/llamacpp/rocblas/library
unset AGENT_SKILL_DIR
# 服务端口
export PORT=8000
export API_PORT=7860
# 模型文件，需要在构建时将权重下载到/workspace/models/
export MODEL=/workspace/models/Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf
# 推理后端
export RDNA_BACKEND_DIR=/var/tmp/rtlagent-rdna-r156
# LLM配置
export LLM_BACKEND=openai
export LLM_BASE_URL=http://127.0.0.1:8000/v1
export LLM_MODEL=Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp
export MODEL_NAME=Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp
export LLM_API_KEY=dummy
export LLM_MAX_TOKENS=16384
# 平台环境配置
export AGENT_TMP=/var/tmp
export EDA_TMP=/var/tmp/eda
export SELFTEST_TMP=/var/tmp
export SERVE_LOG_DIR=/var/tmp/serve-logs
export NO_PROXY=127.0.0.1,localhost
export no_proxy=127.0.0.1,localhost
export FLEXLM_TIMEOUT=300000000
# Vivado授权文件
export XILINXD_LICENSE_FILE=2100@vivado-lic.fpgachina.svc.cluster.local

# 推理服务启动
./serve/start.sh
curl -fsS http://127.0.0.1:8000/v1/models
# 以下仅HTTP投题模式需要
export FPGACHINA_TOKEN="<token>" # 需要官方下发的token
./serve/run_api.sh start
```

### 7.3 单题运行与基线运行

```bash
./run.sh <input_dir> <output_dir>            # 产出 solution.v
./run_baseline.sh <input_dir> <output_dir>   # 基线，同一推理服务
```

### 7.4 自测复现

- 环境自检通过：[x] 是 [ ] 否
- 参考实现判到满级（`--reference`）：[x] 是 [ ] 否
- 报告中的分级结果可复现：[x] 是 [ ] 否

### 7.5 已知的环境依赖

- **权重路径：** 本方案使用`Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf`，需将该权重文件放在`/workspace/models`目录下。权重文件本身并不包含在提交包中，完整构建需要从HuggingFace上拉取权重文件（**只需要拉取`Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf`这一个文件即可**）或在构建阶段将其封装进镜像。
- **推理后端与依赖：** llama.cpp (RDNA Boosts r156) 推理后端已随工程打包在serve/vendor下，`serve/llama.sh`在启动推理服务时会自动将其解压至`/var/tmp/rtlagent-rdna-r156`下。通过`ROCBLAS_TENSILE_LIBPATH`指定rocBLAS算子库路径，无额外需要显式关闭的算子库。
- **缓存与临时目录：** 推理后端在`/var/tmp/rtlagent-rdna-r156`，日志文件在`/var/tmp/serve-logs`，`AGENT_TMP=/var/tmp`为智能体临时路径，`EDA_TMP=/var/tmp/eda`为Vivado工具链临时路径。

---

## 8. 失败分析

### 8.1 仍然做不出来的题目类型

| 题目类型 | 卡在哪一级 | 原因判断 |
| -------- | ---------- | -------- |
| 散文描述的含无关项的卡诺图和之积项化简 | L1 | 由于题面通过散文描述，只给出了对应项在卡诺图中的位号，没有可以直接机械提取的图表，故大模型难以理解卡诺图的结构。尤其当含有无关项时，POS项化简往往无法正确覆盖指定输入组合 |
| 带异常恢复的串行协议 | L1 | 非法停止位后的恢复状态（ERR）错误跳转至完成状态（DONE），将空闲高电平误判为有效帧结束。将组合逻辑输出误写成了时序逻辑输出导致输出被延迟了一拍。即使在skill中专门提到需要纠正这种情况，模型也并不总是遵循 |
| 时序逻辑计数器边界条件 | L1 | 时序逻辑计数器边界判断会写出`>` 与 `>=`的阈值偏差 |
| 部分波形逆向推断题 | L1 | 这类题目本身比较难以理解，模型会出现将组合逻辑输出写成时序逻辑输出导致出现延迟一拍的情况，即使在skill中纠正，也并不总是遵循，处于震荡状态，不能稳定通过L3 |
| 边沿检测器的输出 | L1 | 边沿检测器的输出应该写成时序逻辑输出，但模型会误写成组合逻辑输出，导致输出提前了一拍。skill中即使专门提到需要区分这两种情况，模型也并不能总是遵循，处于震荡状态，不能稳定通过L3 |
| 散文描述的复杂状态机 | L1 | 通过散文描述的状态类题目本身无法命中图表解析器，导致环内没有仿真判据，因而模型所能接收到的反馈只能保证通过L1。即使让模型先写一个状态转移表的草稿，该状态表草稿也并不能保证通过机械校验，可见模型在理解散文描述的复杂状态机时依旧存在一定的缺陷 |
| 明确要求的Moore型状态机 | L1 | 模型可能会合并掉某些状态，将Moore型状态机写成状态数更少的Mealy型状态机，进而导致输出依赖当前输入，而没有遵循题面中明确提出的“用Moore型状态机实现”。尽管让模型先写了一个状态转移表的草稿，但该草稿的机械校验实际上仅检查状态机结构是否合法，却无法验证每一拍的实际行为 |

### 8.2 尝试过但无效的改进

| 尝试的做法 | 预期效果 | 实际结果 | 为什么无效 |
| ---------- | -------- | -------- | ---------- |
| 让LLM自行生成独立testbench并依据其仿真结果反馈修复代码 | 在官方参考测试台不下发的情况下，可以用它来完成功能验证，提高L2通过率 | 实测用模型生成的testbench直接判断官方参考答案的误判率达到了30%以上，实际测试中没有显著的提升效果，且时间开销扩大了3-5倍，甚至耗尽900s墙钟预算 | 没有机制能保证模型生成的testbench自身的正确性，错误的testbench会导致实现代码越写越错，甚至可能将原本一次性写对的代码改错 |
| 让LLM生成python语言的行为参考模型，通过对拍来验证功能正确性 | 在官方参考测试台、参考实现不下发的情况下，可以用它来完成功能验证，提高L2通过率 | 时间开销增大3-5倍，且没有有效的提升效果 | 尽管模型写python语言的参考模型要比写完整的verilog testbench出错概率更低，但是这个参考模型自身的正确性依旧得不到保障 |
| 并行独立生成多个候选，根据彼此之间的逻辑相似度来提高置信度，提高稳定性；从多个候选中找出最佳实现，提高正确率 | 能够缓解或消除偶然波动，提高稳定性与正确率，且并行化可以将时间开销控制在可接受的范围内 | 时间开销大幅增加，但未能带来实际的正确率提升，出现了由于错误样本逻辑相似导致唯一的正确样本被“少数服从多数”抛弃掉的情况 | 显存只有32GB，且算力有限，并行生成会带来更大的开销，导致单流token输出速度大幅下降。另外，当模型出现稳定误读时，没有有效的机制能够从中找到少数的正确候选 |

### 8.3 方案的边界

**1. 题目分布边界：** 本方案比较依赖题面描述的格式与规范性。**移位方向检查**只能针对那些**明确提出MSB/LSB字样且涉及移位寄存器**的题目，对于其他情况的移位方向错误无法起到效果，且机械纠正的方式并不能保证其泛用性，有可能出现即使纠正依旧错误的情况。**确定性判据仿真测试**只能针对那些**题面中含有图表信息且书写相对规范的题目**，对于其他情况，完全不会进行仿真测试，只能靠接口契约检查和编译检查来保证达到L1，能否达到L2只能看LLM是否一次性写对，环内的很多自检设计将完全起不到作用。

**2. 模型能力与墙钟预算边界：** 本方案的所有实现均针对于实际使用的27B IQ3_S量化模型进行适配。更换更强更大的模型或是开启更高的思考模式会增加模型调用上的时间开销，挤占单题900s墙钟内的其他环节的时间，还有可能由于思考过长导致输出token耗尽最终给出空回复；换用更弱的模型或思考模式虽然会降低模型调用的时间开销，但正确率、指令的遵循能力也会下降。

---

## 9. 创新点总结

与“把模型接上工具跑一圈”这个基线做法相比，本方案实质上不同的地方如下：

1. **从题面图表提取确定性判据，而不由模型编写：** 使用题面图表解析器（parse）工具从题面的卡诺图、真值表、波形表、状态转移表直接机械化提取数据，据此构建激励——期望数据，送入`replay_tb.py`，由它通过`$readmemh`加载测试点数据，并机械化拼接出testbench，对其进行桩模式全0激励测试确定该testbench可用后，由它来作为确定性判据参与仿真测试。testbench的构建过程完全没有模型的参与，避免了模型写出自身有漏洞的testbench的情况。实测通过该方案，有`37题185个`样本命中了仿真判据的生成，达到L3的样本数量从baseline的`124`提升至agent的`174`，相差`50`个样本。
2. **技能的双路由覆盖：** 传统的纯关键词命中的方式可能出现同义不同词导致缺失命中的情况，纯通过大模型在过程中逐步决定加载哪些skill的方式会带来较大的模型调用上的时间开销。而本方案将二者结合起来，通过关键词/图表解析器的确定性命中来保证skill的准确加载并保证速度，再用模型根据题面与skill描述进行一次性点名自选，解决同义不同词的问题，保证skill覆盖率，最后根据命中情况，按 **解析器 > 双侧命中 > 单侧命中（按权重排序）** 的顺序，将skill正式加载进上下文。该方案相比于传统情况，更适用于当前显存、算力、墙钟严格受限的情况。实测145题725样本的skill命中样本数为`725/200/85/87/98/104/65/282/335/11`（顺序同[5.1 技能清单](#51-技能清单)），而单题最长墙钟仅为`216.1s`，远远低于900s墙钟上限。
3. **基于确定性守卫的分级差分修复：** 将修复循环拆分成小修复与大修复，将**移位方向检查、接口契约检查、编译检查**与**功能仿真验证**分层进行，分别给出5 attempt、3 round的重试次数预算，每次修复不重写完整代码块，而是让模型发起tool call调用`diffpatch`工具来进行差分修复。通过这种方案，可以让小型错误有更多修复机会，大型错误（仿真不通过）的修复尽量不超时，并结合差分修复的思想，可以排除过度修复无关代码块导致引入新错误的情况，并降低时间开销。实测145题725样本中，L0发生的样本数从baseline的`176`降低至agent的`0`，成功达成全部达到L1及以上；单题最长墙钟仅为`216.1s`，远远低于900s墙钟上限。
4. **面向AMD平台的推理后端专门适配：** 本方案使用开源的`llama.cpp RDNA Boosts v15-6050b467c-r156`作为推理后端，该推理后端对RDNA 3架构的 AMD Radeon Pro W7900D 显卡有专门优化，结合llama.cpp启动参数配置，显著提高了推理服务token输出的速度，为本方案整体运行提供了有效的保障。实测token输出速度由原版的`30-40tokens/s`提升至`70-90tokens/s`，完成145题725样本的完整测试耗时仅`8h39min`，平均到单采样全题集测试耗时控制在了`2h`以内，效果十分显著。

---

## 10. 结论与展望

### 10.1 达成度

- [x] 能力目标：在VerilogEval v2数据集上自测，**pass@1 = 0.944**，超过预定的`0.90`；换算能力分为**28.3**分，超过预定的`27`分。
- [x] 增益目标：在VerilogEval v2数据集上自测，归一化增益**g = 0.826**，达成了且远远超过了预定的`g ≥ 0.60`；换算成增益分为**40**分，达成目标。
- [x] 代价目标：在VerilogEval v2数据集上自测，单题最长耗时**216.1s**，远远低于预设的`700s`，达成目标。由于代价分在自测阶段**没有参考标准**，故无法评估是否达成目标。综合考量，本项整体算作**多半达成**。

### 10.2 后续改进方向

**后续改进方向：** 若再给一个月或更久的时间，将会尝试探索其他的环内功能自检方式，并根据其他数据集的测试结果进一步完善技能包。

**依据：** 现有方案仅在VerilogEval v2数据集上进行了测试，总结出的各种方法、技能包也都是基于该数据集的，因而，存在一定的题型依赖性，可能出现过拟合的现象。尤其是本方案的xsim仿真测试只能对特定题目进行，对于其他题目完全没有环内功能自检方式，只能寄希望于模型给出的可编译代码本身就是功能正确的。因而，经过综合考量，后续的首要任务是优先探索、完善环内功能自检，另外在其他数据集上进行测试并根据错误样本进一步完善技能包。

---

## 11. 参考文献

[1] 全国大学生嵌入式芯片与系统设计竞赛. FPGA 创新设计赛道（AMD）RTL/HLS 本地智能体设计赛道指南[EB/OL]. 2026.  
https://gitee.com/Vickyiii/fpgachina26-amd/tree/master/tracks/rtl-hls-agent  
[2] Vickyiii. rtlagent2026：RTL 本地智能体设计赛道官方参考仓库[EB/OL]. Gitee, 2026.  
https://gitee.com/Vickyiii/rtlagent2026  
[3] Pinckney N, Batten C, Liu M, et al. Revisiting VerilogEval: A Year of Improvements in Large-Language Models for Hardware Code Generation[EB/OL]. arXiv:2408.11053, 2024.  
https://arxiv.org/abs/2408.11053  
[4] NVIDIA Research. VerilogEval: Verilog Evaluation Benchmark for Large Language Models[EB/OL]. GitHub.  
https://github.com/NVlabs/verilog-eval  
[5] HKUST. RTLLM: An Open-Source Benchmark for Design RTL Generation with Large Language Model[EB/OL]. GitHub, Version 2.1, 2026.  
https://github.com/hkust-zhiyao/RTLLM  
[6] AMD. Vivado Design Suite User Guide: Logic Simulation (UG900), Version 2026.1[EB/OL]. 2026.  
https://docs.amd.com/r/en-US/ug900-vivado-logic-simulation  
[7] ukisai. Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF: Quantized Model Weights[EB/OL]. Hugging Face, 2026.  
https://huggingface.co/ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF  
[8] ISTA-DASLab. Qwen3.8-27B-GSQ-RCO-GGUF: Non-uniform Quantized Model Weights[EB/OL]. Hugging Face, 2026.  
https://huggingface.co/ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF  
[9] Dadgarnia A, Tabesh S, Nikdan M, et al. GSQ: Highly-Accurate Low-Precision Scalar Quantization for LLMs via Gumbel-Softmax Sampling[EB/OL]. arXiv:2604.18556, 2026.  
https://arxiv.org/abs/2604.18556  
[10] Helcig M, Alistarh D. Model Compression with Exact Budget Constraints via Riemannian Manifolds[EB/OL]. arXiv:2605.00649, 2026.  
https://arxiv.org/abs/2605.00649  
[11] ggml-org. llama.cpp: LLM Inference in C/C++[EB/OL]. GitHub.  
https://github.com/ggml-org/llama.cpp  
[12] stew675. llama-cpp-rdna-boosts: Performance Patches for AMD RDNA GPU Inference[EB/OL]. GitHub, r156.  
https://github.com/stew675/llama-cpp-rdna-boosts  
[13] AMD. rocBLAS Documentation: Build and Install on Linux[EB/OL]. ROCm Documentation.  
https://rocm.docs.amd.com/projects/rocBLAS/en/latest/install/Linux_Install_Guide.html  
[14] AMD. Tensile Documentation: Optimized GPU Matrix Multiplication Kernels[EB/OL]. ROCm Documentation.  
https://rocm.docs.amd.com/projects/Tensile/en/latest/src/index.html  
[15] Li X, Liu Y, Chen W, et al. SkillsBench: Benchmarking How Well Agent Skills Work Across Diverse Tasks[EB/OL]. arXiv:2602.12670, 2026.  
https://arxiv.org/abs/2602.12670  

---

## 12. 大模型协作记录

### 12.1 所用模型与工具

| 模型 / 工具 | 版本 | 用在哪些环节 |
| ----------- | ---- | ------------ |
| DeepSeek Harness | V0.2.1-rc.5 | 智能体代码辅助编写，错误样本搜索，与参考实现的对比 |
| OpenAI GPT-6 | 6 | 技能包辅助编写 |
| DeepSeek 网页版 | V4.1-flash-1017     | 搜索适用的开源模型，提出智能体开发建议，错误样本辅助对比分析 |

### 12.2 设计创新点的来源

| 创新点 | 来源 |
| --- | --- |
| **从题面图表提取确定性判据，而不由模型编写** | 两者讨论后形成（从题面图表提取结构化数据是队伍自己的判断，将它作为仿真判据是大模型给出`LLM生成testbench/参考模型`的建议实测未有成效后，由队伍自行决定） |
| **技能的双路由覆盖** | 两者讨论后形成（大模型分析两种路由方式的适用场景，队伍结合实测结果分析并做出最终决定） |
| **基于确定性守卫的分级差分修复** | 队伍自己的判断 |
| **面向AMD平台的推理后端专门适配** | 两者讨论后形成（队伍实测发现推理速度过慢，大模型辅助寻找有专门优化推理后端，队伍实测验证后做出最终决定） |

### 12.3 大模型给出的正确建议

主要如下表：

| 建议 | 效果 |
| --- | --- |
| 换用llama.cpp RDNA Boosts v15-6050b467c-r156推理后端 | 推理速度提升非常显著，从30-40token/s提升至**70-90tokens/s** |

### 12.4 大模型给出的错误建议

主要如下表：

| 建议 | 错因 | 发现方式 | 处理 |
| --- | --- | --- | --- |
| 让LLM独立生成testbench | 生成出来的testbench自身的正确性无法得到保障，误判率较高，时间消耗大幅增加 | 直接使用官方ref.sv参考答案来进行测试，生成的testbench的误判率达到了30%以上，单题时间消耗升高了3-5倍 | 尝试让大模型给出其他的自检方法 |
| 让LLM独立生成python语言的行为参考模型 | 尽管LLM更加擅长写python代码，但生成出来的参考模型依旧无法保证一定正确，会导致误判 | 直接使用官方ref.sv参考答案来进行测试，参考模型判据的误判率依旧在25%-30%左右 | 放弃LLM生成判据这一方案 |
| 扩大确定性判据的覆盖范围，增加更多的题面解析器 | 表面上可以扩大覆盖范围，但是有很强的硬编码嫌疑，解析器会大幅膨胀，且并不能处理所有的散文输入情况 | 理论分析严重不可行 | 放弃此建议 |
| 并行生成多个候选，根据样本之间的逻辑相似度来提高稳定性与正确的可能 | 有限显存与算力下并行生成带来的压力非常大，且不能保证相似的样本一定是正确的 | 经过实测，时间开销大幅增加，单流输出token速度降低了20%左右，且出现了多数错误候选取代少数正确候选的情况 | 放弃此建议 |
| 让LLM在正式生成代码之前先生成规格文档 | 一旦规格文档写错，将很难继续纠正。时间开销大大增加，上下文更加紧张 | 实测出现了规格文档耗尽输出token导致空回复的情况；生成规格文档的时间开销有些时候远远大于生成代码本身，尤其对于非常简单的题目；出现过规格文档误读题面的情况 | 保留这个思路，尝试只对不含图表信息的状态机类题目，让LLM生成结构化的状态转移表（该思路成为了最终方案的一部分） |

### 12.5 验证与判别

**验证方法：** 使用官方仓库提供的`selftest/`、VerilogEval v2数据集、Vivado 2026.1工具链进行测试，分析输出的测试评级结果；分析方案输出的`solution.v`与`trace.jsonl`，将`solution.v`与参考实现`ref.sv`送给大模型初步找出不同之处并进行人工核对分析。

**实测结果：** VerilogEval v2 数据集上145题725样本的L3通过率由Baseline的65.52%提升至92.97%，提高了27.45个百分点；加权题集得分由0.676提升至0.944；归一化增益达到0.826；L0样本数由176降低至0。

**结论：** 本方案达到预设的目标，验证了技能包、智能体内置检查工具、图表解析与确定性判据、差分修复等的有效性。

## 13. 附录

### 13.1 关键代码清单

**1. 由解析出的数据构造测试台：**

源码： `agent/main.py`（第 546–559 行）

```python
def _judge_benches(trace, budget: Budget, prompt: str, ports, data: dict, want) -> list[Bench]:
    """把 judge 计划变成可回放测试台，并先用全零桩验证测试台本身能跑。"""
    benches = []
    for kind, ticks, expected, skip, notes in judge.build(data, ports):
        tb, aux = replay_tb.build_tb(ports, ticks, expected, source="judge:" + kind,
                                     skip=skip)
        if not tb:
            trace.write(tool="judge", rc=1, event="construct", result="fail",
                        samples=len(expected), reset_probes=_probes(aux),
                        excerpt="%s 判据的测试台生成失败" % kind)
            continue
        trace.write(tool="judge", rc=0, event="construct", result="pass",
                    samples=len(expected), reset_probes=_probes(aux),
                    excerpt="%s 判据：%d 拍" % (kind, len(expected)))
```

**2. 确定性判据下的仿真测试：**

源码： `agent/main.py`（第 317–343 行）

```python
            if not benches:
                best.offer(code, 2, "accept-l1")      # L1 已达成：交付等级不能低于它
                trace.write(tool="agent", event="accept", level="L1",
                            excerpt="没有 judge 判据")
                return code
            ok, bench, verdict = _verify(code, benches, budget, trace)
            if ok:
                trace.write(tool="agent", event="accept", level="L2", excerpt="判据全部通过")
                best.offer(code, 3, "sim")
                return code
            if verdict.kind == "nobench":
                best.offer(code, 2, "accept-l1")      # 同上：有编译通过就该是 L1
                trace.write(tool="agent", event="accept", level="L1",
                            excerpt="判据全部失效，未做成一次仿真")
                return code
            if bench is None:
                trace.round = 0
                trace.write(tool="agent", event="stop", excerpt="预算不足，停止仿真")
                return code
            best.offer(code, 1, "sim", mismatches=verdict.mismatches)
            feedback = _evidence(bench, verdict, ports)
            summary = "%s 个失配 / %s 个采样（判据 %s）" % (
                verdict.mismatches, verdict.samples, bench.kind)
            round_no += 1
            trace.next_round()
            advanced = True
            break
```

**3. 差分修复：**

源码： `agent/main.py`（第 660–680 行）

```python
        ok, patched, note = tools.diffpatch_tool(args if isinstance(args, dict) else {}, code)
        trace.write(tool="diffpatch", rc=0 if ok else 1,
                    edits=len((args or {}).get("edits") or []),
                    excerpt="%d -> %d 字符（%s）" % (len(code), len(patched or code), note[:60]))
        if ok:
            return patched
    text = res.text or ""
    if not text:
        return ""
    if tools.has_diffpatch(text):          # 兜底：模型仍按文本补丁块回答时也能用（仍是补丁，不是重写）
        applied, patched, note = tools.diffpatch_apply(code, text)
        trace.write(tool="diffpatch", rc=0 if applied else 1,
                    edits=tools.count_diffpatch_blocks(text),
                    excerpt="%d -> %d 字符（%s）" % (len(code), len(patched or code), note[:60]))
        if applied:
            return patched
    # 不允许整份重写：正文里出现完整代码块也不采纳，本次尝试按无效处理。
    if extract_code(text):
        trace.write(tool="diffpatch", rc=1, event="reject_rewrite",
                    excerpt="正文给了整份代码块但没有可用补丁，按无效尝试处理（只允许补丁）")
    return ""
```

**4. 技能包双路由覆盖：**

源码： `agent/main.py`（第 144-167 行）

```python
    parsed = KIT.parse(prompt, ports)
    kinds = {kind for kind, _data in parsed}
    for kind, data in parsed:
        trace.write(tool="parse", parser=kind, excerpt=_parse_excerpt(kind, data))
    kw_names, kw_unknown = skills_mod.load_skill(
        skills, [s.name for s in skills_mod.route(skills, prompt, kinds)], loader="workflow")
    trace.write(tool="load_skill", loader="workflow", skills=kw_names,
                unknown=kw_unknown or None,
                excerpt="工作流按 parse/关键词加载 %d 条技能" % len(kw_names))

    base = _task_block(prompt, interface, top)
    # 题面结构化解析只渲染一次：首版提示词与修复提示词共用这一份（大表格渲染不便宜）。
    parsed_text = ("\n\n" + KIT.render(parsed)) if parsed else ""
    if parsed_text:
        base += parsed_text

    # 技能只在正式循环开始之前加载一次：关键词路由 + 模型点名，按优先级合并，
    # 正文与参考文件一起进上下文；此后（含修复轮）不再有加载动作。
    llm_names = _load_skill_llm(llm, trace, budget, prompt, skills) if USE_LLM_SKILL else []
    names = skills_mod.trim(skills, skills_mod.select(skills, prompt, kinds, llm_names))
    system = _system("system_dut.md", skills_mod.context(skills, names, lazy=False))
    trace.write(tool="skills", names=names,
                from_workflow=len(kw_names), from_llm=len(llm_names),
                excerpt="注入 %d 条（workflow %d，llm %d）" % (len(names), len(kw_names), len(llm_names)))
```

**5. skill实例——串行移位的位序与方向约束：**

源码： `skill/rtl-serial-and-shift-semantics/SKILL.md`（第 27–33 行）

```markdown
### Rule 1 — Bit order and direction, chosen by the sentence

- `MSB first` = the first bit received becomes the most significant bit of the assembled word (`q <= {q[W-2:0], in}`); `LSB first` = the first bit received becomes the least significant bit (`q <= {in, q[W-1:1]}`). `shifts right` moves every surviving bit to a lower index, `shifts left` to a higher one.
- For a bit-serial datapath, LSB first is also the natural order for a carry chain: the first bit is the least significant, so the carry propagates in the direction the clock runs.
- **A rotate is a shift whose fill bit is the bit that fell off**, and the direction word still decides the concatenation: `rotates right` moves every bit one place **toward the LSB**, so `q <= {q[0], q[W-1:1]};` (the LSB wraps to the MSB), while `rotates left` moves them **toward the MSB**, `q <= {q[W-2:0], q[W-1]};` (the MSB wraps to the LSB).
- Take the enable/selection code from the sentence (`2'b01 rotates right` means exactly that), never from which code "looks like" left. Check with one bit: put a single `1` in the register, enable one edge, see where it landed.
- Write both candidate expressions and pick one by the quoted sentence, never by "what a shift register usually does". Recipes: `reference/shift_direction.md`.
```

### 13.2 完整分级结果

以下是VerilogEval v2数据集上145题725样本的逐题5次采样分级表：

| 序号 | 题目 ID | Agent：s0 / s1 / s2 / s3 / s4 | Baseline：s0 / s1 / s2 / s3 / s4 |
| ---: | --- | --- | --- |
| 1 | `Prob001_zero` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 2 | `Prob002_m2014_q4i` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 3 | `Prob003_step_one` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 4 | `Prob004_vector2` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 5 | `Prob005_notgate` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 6 | `Prob006_vectorr` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L1 / L1 / L1 |
| 7 | `Prob007_wire` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 8 | `Prob008_m2014_q4h` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 9 | `Prob009_popcount3` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 10 | `Prob010_mt2015_q4a` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 11 | `Prob011_norgate` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 12 | `Prob012_xnorgate` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 13 | `Prob013_m2014_q4e` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 14 | `Prob014_andgate` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 15 | `Prob015_vector1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 16 | `Prob016_m2014_q4j` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 17 | `Prob017_mux2to1v` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 18 | `Prob018_mux256to1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 19 | `Prob019_m2014_q4f` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 20 | `Prob020_mt2015_eq2` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 21 | `Prob021_mux256to1v` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 22 | `Prob022_mux2to1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 23 | `Prob023_vector100r` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 24 | `Prob024_hadd` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 25 | `Prob025_reduction` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 26 | `Prob026_alwaysblock1` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 27 | `Prob027_fadd` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 28 | `Prob028_m2014_q4a` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 29 | `Prob029_m2014_q4g` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 30 | `Prob030_popcount255` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 31 | `Prob031_dff` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 32 | `Prob032_vector0` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 33 | `Prob033_ece241_2014_q1c` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 34 | `Prob035_count1to10` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 35 | `Prob036_ringer` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 36 | `Prob037_review2015_count1k` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L3 / L3 / L0 |
| 37 | `Prob038_count15` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 38 | `Prob039_always_if` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 39 | `Prob040_count10` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 40 | `Prob041_dff8r` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 41 | `Prob042_vector4` | L3 / L3 / L3 / L3 / L3 | L0 / L3 / L0 / L0 / L0 |
| 42 | `Prob043_vector5` | L3 / L3 / L3 / L3 / L1 | L3 / L3 / L3 / L1 / L3 |
| 43 | `Prob044_vectorgates` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 44 | `Prob045_edgedetect2` | L3 / L3 / L1 / L3 / L3 | L1 / L1 / L3 / L3 / L0 |
| 45 | `Prob046_dff8p` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 46 | `Prob047_dff8ar` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L3 / L0 |
| 47 | `Prob048_m2014_q4c` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 48 | `Prob049_m2014_q4b` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 49 | `Prob050_kmap1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 50 | `Prob051_gates4` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 51 | `Prob052_gates100` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 52 | `Prob054_edgedetect` | L1 / L3 / L3 / L1 / L3 | L0 / L0 / L0 / L0 / L0 |
| 53 | `Prob055_conditional` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 54 | `Prob056_ece241_2013_q7` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 55 | `Prob057_kmap2` | L3 / L3 / L3 / L3 / L3 | L0 / L1 / L0 / L3 / L1 |
| 56 | `Prob058_alwaysblock2` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 57 | `Prob059_wire4` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 58 | `Prob060_m2014_q4k` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 59 | `Prob061_2014_q4a` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 60 | `Prob063_review2015_shiftcount` | L3 / L3 / L3 / L3 / L3 | L1 / L1 / L1 / L1 / L1 |
| 61 | `Prob064_vector3` | L3 / L3 / L3 / L1 / L3 | L1 / L1 / L1 / L1 / L1 |
| 62 | `Prob065_7420` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 63 | `Prob066_edgecapture` | L3 / L3 / L3 / L3 / L3 | L0 / L1 / L1 / L1 / L1 |
| 64 | `Prob067_countslow` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L3 |
| 65 | `Prob068_countbcd` | L3 / L3 / L3 / L3 / L3 | L1 / L3 / L3 / L3 / L3 |
| 66 | `Prob069_truthtable1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 67 | `Prob070_ece241_2013_q2` | L1 / L3 / L1 / L1 / L1 | L1 / L1 / L1 / L0 / L1 |
| 68 | `Prob071_always_casez` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L0 / L0 / L3 |
| 69 | `Prob072_thermostat` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 70 | `Prob073_dff16e` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L0 |
| 71 | `Prob074_ece241_2014_q4` | L1 / L1 / L3 / L3 / L3 | L3 / L3 / L1 / L3 / L3 |
| 72 | `Prob075_counter_2bc` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 73 | `Prob076_always_case` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 74 | `Prob077_wire_decl` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 75 | `Prob079_fsm3onehot` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 76 | `Prob080_timer` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 77 | `Prob081_7458` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 78 | `Prob083_mt2015_q4b` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 79 | `Prob084_ece241_2013_q12` | L3 / L3 / L1 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 80 | `Prob085_shift4` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 81 | `Prob086_lfsr5` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 82 | `Prob087_gates` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 83 | `Prob088_ece241_2014_q5b` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 84 | `Prob089_ece241_2014_q5a` | L1 / L1 / L1 / L1 / L1 | L1 / L1 / L3 / L3 / L0 |
| 85 | `Prob090_circuit1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 86 | `Prob091_2012_q2b` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 87 | `Prob092_gatesv100` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L1 / L3 / L3 |
| 88 | `Prob094_gatesv` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 89 | `Prob095_review2015_fsmshift` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L1 / L3 |
| 90 | `Prob096_review2015_fsmseq` | L1 / L3 / L3 / L3 / L1 | L3 / L3 / L1 / L1 / L3 |
| 91 | `Prob097_mux9to1v` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 92 | `Prob098_circuit7` | L1 / L3 / L3 / L3 / L3 | L1 / L0 / L0 / L3 / L3 |
| 93 | `Prob100_fsm3comb` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 94 | `Prob101_circuit4` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 95 | `Prob102_circuit3` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L1 / L1 / L1 |
| 96 | `Prob103_circuit2` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 97 | `Prob105_rotate100` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 98 | `Prob106_always_nolatches` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 99 | `Prob107_fsm1s` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 100 | `Prob108_rule90` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 101 | `Prob109_fsm1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 102 | `Prob110_fsm2` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 103 | `Prob111_fsm2s` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 104 | `Prob112_always_case2` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 105 | `Prob113_2012_q1g` | L3 / L3 / L3 / L3 / L3 | L0 / L1 / L3 / L1 / L1 |
| 106 | `Prob114_bugs_case` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 107 | `Prob115_shift18` | L3 / L3 / L3 / L3 / L3 | L3 / L0 / L0 / L0 / L0 |
| 108 | `Prob116_m2014_q3` | L3 / L3 / L3 / L3 / L3 | L1 / L1 / L1 / L1 / L1 |
| 109 | `Prob117_circuit9` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 110 | `Prob118_history_shift` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L3 / L0 / L0 |
| 111 | `Prob119_fsm3` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 112 | `Prob120_fsm3s` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 113 | `Prob121_2014_q3bfsm` | L3 / L3 / L3 / L3 / L3 | L3 / L0 / L3 / L0 / L0 |
| 114 | `Prob122_kmap4` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 115 | `Prob123_bugs_addsubz` | L3 / L3 / L3 / L3 / L3 | L1 / L1 / L1 / L1 / L1 |
| 116 | `Prob124_rule110` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 117 | `Prob125_kmap3` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L3 / L3 / L1 |
| 118 | `Prob126_circuit6` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 119 | `Prob127_lemmings1` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 120 | `Prob128_fsm_ps2` | L3 / L1 / L3 / L1 / L1 | L3 / L3 / L0 / L3 / L3 |
| 121 | `Prob129_ece241_2013_q8` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 122 | `Prob130_circuit5` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 123 | `Prob131_mt2015_q4` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L0 / L3 |
| 124 | `Prob132_always_if2` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 125 | `Prob133_2014_q3fsm` | L1 / L3 / L1 / L1 / L3 | L3 / L0 / L3 / L1 / L1 |
| 126 | `Prob134_2014_q3c` | L3 / L3 / L3 / L3 / L3 | L0 / L3 / L3 / L3 / L0 |
| 127 | `Prob135_m2014_q6b` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 128 | `Prob136_m2014_q6` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 129 | `Prob137_fsm_serial` | L1 / L3 / L3 / L1 / L3 | L3 / L3 / L1 / L1 / L0 |
| 130 | `Prob138_2012_q2fsm` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 131 | `Prob139_2013_q2bfsm` | L1 / L1 / L1 / L3 / L1 | L1 / L1 / L1 / L1 / L0 |
| 132 | `Prob140_fsm_hdlc` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 133 | `Prob142_lemmings2` | L3 / L1 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 134 | `Prob143_fsm_onehot` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 135 | `Prob144_conwaylife` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 136 | `Prob145_circuit8` | L1 / L3 / L3 / L1 / L1 | L0 / L0 / L0 / L3 / L0 |
| 137 | `Prob146_fsm_serialdata` | L1 / L1 / L1 / L3 / L1 | L1 / L1 / L1 / L1 / L1 |
| 138 | `Prob147_circuit10` | L1 / L3 / L1 / L1 / L3 | L0 / L0 / L0 / L0 / L0 |
| 139 | `Prob148_2013_q2afsm` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 140 | `Prob150_review2015_fsmonehot` | L3 / L3 / L3 / L3 / L3 | L3 / L3 / L3 / L3 / L3 |
| 141 | `Prob151_review2015_fsm` | L3 / L1 / L3 / L1 / L3 | L1 / L1 / L1 / L1 / L1 |
| 142 | `Prob152_lemmings3` | L3 / L3 / L3 / L3 / L3 | L3 / L0 / L3 / L1 / L0 |
| 143 | `Prob153_gshare` | L3 / L3 / L3 / L1 / L3 | L3 / L3 / L3 / L3 / L1 |
| 144 | `Prob154_fsm_ps2data` | L3 / L3 / L3 / L3 / L3 | L0 / L0 / L0 / L0 / L0 |
| 145 | `Prob155_lemmings4` | L1 / L1 / L1 / L1 / L1 | L1 / L1 / L0 / L0 / L0 |

### 13.3 关键的运行记录

本节摘取**同一题 `Prob098_circuit7` 的两次独立采样**，对比相同题面与技能下的成功收敛和失败震荡。

**（1）成功修复：`Prob098_circuit7 / s4`**

```jsonl
{"tool": "agent", "event": "start", "excerpt": "top=TopModule skills=10 deadline=900s"}
{"tool": "ports", "event": "hit", "clock": "clk", "reset": null, "reset_type": null, "inputs": ["a"], "outputs": ["q"], "excerpt": "1 in / 1 out"}
{"tool": "parse", "parser": "waveform", "excerpt": "19 行，信号 ['clk', 'a', 'q']，时钟 clk"}
{"tool": "skills", "names": ["rtl-interface-and-legal-rtl", "rtl-sequential-logic-discipline", "rtl-waveform-trace-semantics"], "from_workflow": 2, "from_llm": 2, "excerpt": "注入 3 条（workflow 2，llm 2）"}
{"tool": "judge", "rc": 0, "event": "construct", "result": "pass", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：200 拍"}
{"tool": "judge", "rc": 0, "event": "validate", "result": "pass", "samples": 200, "reset_probes": 0, "excerpt": "可运行：stub 下 2/200 失配（预期非零）", "round": 1}
{"tool": "llm", "rc": 0, "role": "dut", "tokens_in": 7838, "tokens_out": 3709, "tool_call": null, "excerpt": "199 字符", "round": 1}
{"tool": "interface_guard", "rc": 0, "event": "check", "attempt": 1, "excerpt": "interface ok", "round": 1}
{"tool": "lint", "rc": 0, "attempt": 1, "result": "pass", "excerpt": "pass", "round": 1}
{"tool": "best", "level": "L1", "why": "lint", "mismatches": null, "round": 1}
{"tool": "simulate", "rc": 1, "result": "fail", "attempt": 1, "samples": 200, "mismatches": 1, "excerpt": "MISMATCH cyc=3 exp=0 got=1\nMismatches: 1 in 200 samples", "round": 1}
{"tool": "judge", "rc": 1, "event": "verify", "result": "fail", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：1 个失配", "round": 1}
{"tool": "llm", "rc": 0, "role": "repair", "tokens_in": 8466, "tokens_out": 4597, "tool_call": "diffpatch", "excerpt": "977 字符", "round": 2}
{"tool": "diffpatch", "rc": 0, "edits": 1, "excerpt": "185 -> 142 字符（已应用 1/1 块）", "round": 2}
{"tool": "lint", "rc": 0, "attempt": 1, "result": "pass", "excerpt": "pass", "round": 2}
{"tool": "simulate", "rc": 1, "result": "fail", "attempt": 2, "samples": 200, "mismatches": 98, "excerpt": "MISMATCH cyc=4 exp=0 got=1\nMISMATCH cyc=6 exp=0 got=1\nMISMATCH cyc=8 exp=0 got=1\nMISMATCH cyc=10 exp=0 got=1\nMISMATCH cyc=12 exp=0 got=1\nMISMATCH cyc=14 exp=0 got=1\nMISMATCH cyc=16 exp=0 got=1\nMISMATCH cyc=18 exp=0 got=1\nMismatches: 98 in 200 samples", "round": 2}
{"tool": "judge", "rc": 1, "event": "verify", "result": "fail", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：98 个失配", "round": 2}
{"tool": "llm", "rc": 0, "role": "repair", "tokens_in": 8554, "tokens_out": 4427, "tool_call": "diffpatch", "excerpt": "601 字符", "round": 3}
{"tool": "diffpatch", "rc": 0, "edits": 1, "excerpt": "142 -> 136 字符（已应用 1/1 块）", "round": 3}
{"tool": "lint", "rc": 0, "attempt": 1, "result": "pass", "excerpt": "pass", "round": 3}
{"tool": "simulate", "rc": 0, "result": "pass", "attempt": 3, "samples": 200, "mismatches": 0, "excerpt": "Mismatches: 0 in 200 samples", "round": 3}
{"tool": "judge", "rc": 0, "event": "verify", "result": "pass", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：0 个失配", "round": 3}
{"tool": "agent", "event": "accept", "level": "L2", "excerpt": "判据全部通过", "round": 3}
```

本题命中`waveform`解析器，构造出了`waveform`判据，可以进行仿真测试。第1轮生成，发现1个失配；第2轮修复后，失配数量被扩大至98个；第3轮修复后，成功将失配数量降至0，最终agent交付了L2级的实现。经过官方口径判定，成功达到L3。

**（2）失败震荡：`Prob098_circuit7 / s0`**

```jsonl
{"tool": "agent", "event": "start", "excerpt": "top=TopModule skills=10 deadline=900s"}
{"tool": "ports", "event": "hit", "clock": "clk", "reset": null, "reset_type": null, "inputs": ["a"], "outputs": ["q"], "excerpt": "1 in / 1 out"}
{"tool": "parse", "parser": "waveform", "excerpt": "19 行，信号 ['clk', 'a', 'q']，时钟 clk"}
{"tool": "skills", "names": ["rtl-interface-and-legal-rtl", "rtl-sequential-logic-discipline", "rtl-waveform-trace-semantics"], "from_workflow": 2, "from_llm": 2, "excerpt": "注入 3 条（workflow 2，llm 2）"}
{"tool": "judge", "rc": 0, "event": "construct", "result": "pass", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：200 拍"}
{"tool": "judge", "rc": 0, "event": "validate", "result": "pass", "samples": 200, "reset_probes": 0, "excerpt": "可运行：stub 下 2/200 失配（预期非零）", "round": 1}
{"tool": "llm", "rc": 0, "role": "dut", "tokens_in": 7838, "tokens_out": 4187, "tool_call": null, "excerpt": "249 字符", "round": 1}
{"tool": "interface_guard", "rc": 0, "event": "check", "attempt": 1, "excerpt": "interface ok", "round": 1}
{"tool": "lint", "rc": 0, "attempt": 1, "result": "pass", "excerpt": "pass", "round": 1}
{"tool": "best", "level": "L1", "why": "lint", "mismatches": null, "round": 1}
{"tool": "simulate", "rc": 1, "result": "fail", "attempt": 1, "samples": 200, "mismatches": 1, "excerpt": "MISMATCH cyc=3 exp=0 got=1\nMismatches: 1 in 200 samples", "round": 1}
{"tool": "judge", "rc": 1, "event": "verify", "result": "fail", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：1 个失配", "round": 1}
{"tool": "llm", "rc": 0, "role": "repair", "tokens_in": 8489, "tokens_out": 4642, "tool_call": "diffpatch", "excerpt": "1085 字符", "round": 2}
{"tool": "diffpatch", "rc": 0, "edits": 1, "excerpt": "235 -> 209 字符（已应用 1/1 块）", "round": 2}
{"tool": "lint", "rc": 0, "attempt": 1, "result": "pass", "excerpt": "pass", "round": 2}
{"tool": "simulate", "rc": 1, "result": "fail", "attempt": 2, "samples": 200, "mismatches": 2, "excerpt": "MISMATCH cyc=3 exp=0 got=1\nMISMATCH cyc=4 exp=0 got=1\nMismatches: 2 in 200 samples", "round": 2}
{"tool": "judge", "rc": 1, "event": "verify", "result": "fail", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：2 个失配", "round": 2}
{"tool": "llm", "rc": 0, "role": "repair", "tokens_in": 8501, "tokens_out": 4564, "tool_call": "diffpatch", "excerpt": "847 字符", "round": 3}
{"tool": "diffpatch", "rc": 0, "edits": 1, "excerpt": "209 -> 173 字符（已应用 1/1 块）", "round": 3}
{"tool": "lint", "rc": 0, "attempt": 1, "result": "pass", "excerpt": "pass", "round": 3}
{"tool": "simulate", "rc": 1, "result": "fail", "attempt": 3, "samples": 200, "mismatches": 1, "excerpt": "MISMATCH cyc=3 exp=0 got=1\nMismatches: 1 in 200 samples", "round": 3}
{"tool": "judge", "rc": 1, "event": "verify", "result": "fail", "samples": 200, "reset_probes": 0, "excerpt": "waveform 判据：1 个失配", "round": 3}
{"tool": "agent", "event": "stop", "excerpt": "生成循环用尽（3 轮 × 5 次）", "round": 4}
{"tool": "agent", "event": "done", "level": "L1", "excerpt": "L1 235 bytes (finish)"}
```

可见，3轮仿真失配数分别为1、2、1，经过3轮修复依旧没能收敛，最终修复轮次耗尽，agent提交了一份能够通过L1的实现。官方口径下判定结果为L1。