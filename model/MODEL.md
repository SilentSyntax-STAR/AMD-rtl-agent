# MODEL.md

> 本文件声明 RTL Agent 使用的实际模型、量化方式、推理配置及运行环境，内容与 `manifest.json`、`REPORT.md`一致。

---

## 1. 模型

| 项           | 内容                                    |
| ------------ | --------------------------------------- |
| 模型名称     | ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp |
| 来源         | https://huggingface.co/ukisai/Swift-1.5-Qwen3.8-27B-GSQ-RCO-GGUF |
| 版本号 / SHA | `d74895bbe5db4bec1e0024e7cc87d59c02d7631a` |
| 权重校验和   | `sha256:9aecf1cd41b2cb2f32a74e0d889e33855ebef43b26f43b43feb5720239e677e5` |
| 参数量       | 约 27B   |
| 许可证       | Swift Open License v1.0   |

## 2. 量化与显存

| 项           | 内容                        |
| ------------ | --------------------------- |
| 量化方式     |GGUF GSQ-RCO IQ3_S ，含 MTP head|
| 量化工具与版本 |使用 UkisAI 发布的预量化权重，未自行量化|
| **实测显存占用** | `15.2 GB`（`31% of 48GB`，单卡，加载后稳态） |
| 测量方式     | `rocm-smi --showmemuse`     |
| 测量硬件     | W7900                       |

## 3. 上下文配置

| 项                 | 值    |
| ------------------ | ----- |
| `max_model_len`    | 32768 |
| 单次输出上限       | 16384 |
| RoPE 外推方式      | 无外推|
| 思考设置           | `manifest.json` → `generation.reasoning_effort = medium` |

## 4. 推理栈

| 项           | 内容                    |
| ------------ | ----------------------- |
| 后端         |llama.cpp HIP + RDNA Boosts r156|
| 版本         | `0.7.0-dev (build 16, commit 1d100cc)` |
| 关键启动参数 | 见 `serve/llama.sh`      |
| 并发策略     | 单卡单实例，单推理 Slot（-np 1），串行 |

## 5. 微调

否

## 6. 辅助模型

无

## 7. 声明

- [x] 上述模型为可本地部署的开源权重，非商用 API
- [x] 实测显存占用（含辅助模型）不超过 32 GB，单卡运行
- [x] `run_baseline.sh` 使用与 `run.sh` 完全相同的模型、量化方式与上下文配置
- [x] 若经微调，权重已开源且链接可达
- [x] 本文件内容与 `manifest.json`、`REPORT.md` 一致
