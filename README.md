# 基于 AMD 的 RTL 设计智能体

**🏆 第九届（2026 年）全国大学生嵌入式芯片与系统设计竞赛 · FPGA 创新设计赛道 · 全国总决赛三等奖**

这套智能体在单张 AMD Radeon 显卡上读取硬件规格，生成 Verilog 或 SystemVerilog。题面给出真值表、波形或状态转移表时，它还能把表里的数据变成测试用例。比如波形要求某个输出在下一拍拉高，生成的电路却提前了一拍，智能体就可以把仿真中不一致的那一拍交给本地模型，让它修改 RTL。

**哈尔滨工业大学（深圳）**　高呈歌、林恩哲、郭佳蕊 ｜ 指导教师　薛睿、江仲鸣

[校方获奖名单](https://www.hitsz.edu.cn/news/2026/1214/c6a19166/page.htm) · [团队设计报告](REPORT.md) · [模型与权重说明](model/MODEL.md)

## 赛题要求

本作品参加 AMD **RTL/HLS 本地智能体设计赛道**的 **RTL 方向**。赛题要求在断网、单卡环境中使用本地模型，根据自然语言规格实现硬件模块。赛事评测逐级检查能否编译（L1）、能否通过功能仿真（L2）、能否综合（L3），并用同一模型单次生成的结果作为基线，衡量智能体带来的增益。官网 2026 年 8 月 31 日发布的《2026 FPGA 赛道选题指南－AMD》第 3.1 节给出了这一方向的完整说明。[竞赛官网下载中心](http://www.fpgachina.cn/?page=download) · [AMD 赛题指南](https://gitee.com/Vickyiii/fpgachina26-amd/blob/master/tracks/rtl-hls-agent/GUIDE.md) · [RTL 官方参考仓库](https://gitee.com/Vickyiii/rtlagent2026)

## 从题面到电路

```mermaid
flowchart LR
    A["读取题面与端口"] --> B["选择 RTL 技能"]
    B --> C["本地模型生成 RTL"]
    A --> D["从图表构造测试用例"]
    C --> E["检查接口并编译"]
    E -->|有测试用例| F["运行 xsim 仿真"]
    E -->|接口或编译错误| C
    F -->|回传差异并修复| C
    E -->|无测试用例且编译通过| G["交付最佳候选"]
    F -->|通过| G
```

- **从题面提取判据。** 端口解析器提取模块名、方向与位宽。对于可解析的真值表、卡诺图、波形和状态转移表，程序用题面中的数据构造 testbench，让期望值独立于模型生成的电路。[题面解析与工具](agent/tools.py) · [测试计划构造](agent/judge.py)
- **按题选择技能。** 关键词、图表类型与模型选择共同决定加载哪些 RTL 设计知识。仓库中有 10 个技能包，覆盖有限状态机、计数器、移位、流水线等问题。[技能目录](skill/)
- **在时限内修复。** 智能体先核对接口，再调用 Vivado 的 `xvlog` 和 `xelab` 检查编译与展开。有测试判据时，它继续用 `xsim` 回放，对照期望输出修复差异。运行中保留已验证程度最高的候选，预算将尽时优先交付。综合等级由外部评测给出。[求解主循环](agent/main.py)

## 团队自测

团队在 **AMD Radeon PRO W7900D（48 GB）** 上使用 Vivado 2026.1 测试 VerilogEval v2。按赛题自测口径剔除 11 道缺陷题后，余下 145 题各采样 5 次，每种方案各得到 **725 个样本**。下表摘自参赛设计报告第 6 节。[测试环境、计分方法与逐题结果](REPORT.md)

| 指标 | 同模型单次生成基线 | RTL 智能体 |
| --- | ---: | ---: |
| 达到 L3 的样本 | 475 / 725（65.52%） | **674 / 725（92.97%）** |
| 停在 L0 的样本 | 176 | **0** |
| 分级加权得分 | 0.676 | **0.944** |

## 运行一个与门示例

以下命令在仓库根目录、Linux Bash 中执行。参赛环境使用 ROCm、Vivado 2026.1 和有效的 Vivado 许可证，`xvlog`、`xelab`、`xsim` 需要在 `PATH` 中。仓库随附适配 RDNA 的 llama.cpp 后端。GGUF 权重需提前下载，版本、文件名和 SHA-256 见模型清单。赛事基础镜像来自平台私有仓库。[运行环境](Dockerfile) · [模型清单](manifest.json) · [权重来源与校验值](model/MODEL.md)

**1. 启动本地模型。** 将下面的 `MODEL` 指向已下载的 GGUF 文件。`LLM_BACKEND=openai` 表示使用 OpenAI 兼容协议，请求发往本机的 llama.cpp 服务。

```bash
python3 -m pip install -r requirements.txt
export MODEL=/workspace/models/Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf
export LLM_BACKEND=openai
export LLM_BASE_URL=http://127.0.0.1:8000/v1
export LLM_MODEL=Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp
export MODEL_NAME="$LLM_MODEL"
export AGENT_TMP=/var/tmp EDA_TMP=/var/tmp/eda
./serve/start.sh
```

**2. 写入题面并生成 RTL。** 下面的题面规定了模块名、端口和与门的行为。

```bash
demo_dir="$(mktemp -d)"
mkdir -p "$demo_dir/input"
cat > "$demo_dir/input/prompt.txt" <<'EOF'
Implement a module named TopModule with the following ports:
- input a
- input b
- output y
Drive y high if and only if both inputs are high.
EOF

./run.sh "$demo_dir/input" "$demo_dir/agent"
if test -s "$demo_dir/agent/solution.v"; then
    cat "$demo_dir/agent/solution.v"
else
    cat "$demo_dir/agent/trace.jsonl"
fi
```

`solution.v` 是交付的电路，`trace.jsonl` 记录模型与工具调用。求解失败时也可能生成空的 `solution.v`，可以从轨迹里查看原因。要用相同题面运行基线，可在同一终端执行以下命令。

```bash
./run_baseline.sh "$demo_dir/input" "$demo_dir/baseline"
```

## 仓库导航

| 入口 | 内容 |
| --- | --- |
| [agent/](agent/) | 主循环、提示词、题面解析、仿真判据与修复逻辑 |
| [skill/](skill/) | 10 个 RTL 设计技能包及随附参考材料 |
| [serve/](serve/) | 本地模型服务、比赛投题 API、RDNA 后端及校验文件 |
| [run.sh](run.sh) · [run_baseline.sh](run_baseline.sh) | 智能体与同模型基线的单题入口 |
| [REPORT.md](REPORT.md) · [model/MODEL.md](model/MODEL.md) | 设计取舍、自测数据、模型版本及推理配置 |

本仓库收录了 Gitee 参赛仓库截至 2026 年 11 月 4 日报告提交时的完整文件。可在 Gitee 查看 10 月 31 日的代码封存记录和后续报告提交。[Gitee 源仓库](https://gitee.com/gcgstar/46633_rtlagent)
