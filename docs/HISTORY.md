# 从逐拍正确性到单轨迹并行

[首页](../README.md) · [性能复算](RESULTS.md) · [运行手册](RUN.md)

这里按原计划区分 GEM 里程碑与直接后端的研究分期。编号和作业号供查证。仓内链接指向可读实现，表中历史数字来自文末所列冻结记录。历史测量不自动转移给当前提交。

## M0–M6　先让对照可信

| 原计划 | 发现、实现与边界 |
|---|---|
| M0 | 从 d7d225c 的源码、验证器和实际输出列能力与组合。区分语言不合法、前端导出失败、仅编译、已逐拍验证。一个示例没有出现某操作，不能据此排除该操作。见[版本锁](../sim/nexus-runtime.json)。 |
| M1–M3 | 原计划按能力族闭合，含位宽与聚合、状态与复位、握手、存储、观察及工程接口。普通结构体中的 out_valid 不能屏蔽同级数据。Event 和 Maybe 按类型派生有效域。见[位域检查](../sim/runner/observable_bits.py)、[协议与输入](../sim/runner/stimulus_adapter.py)、[独立模型](../sim/runner/feature_models.py)。 |
| M4 | 在 SCC2 声明范围冻结 21 份归档，含 14 项有限义务、3 项缩减验证、18 项范围外分类。Tiny TPU 作业 2679 恢复前后作业号和归档一致。见[候选补丁](../sim/patches/current-nexus/d7d225c-minfix-scc2.patch)与[身份检查](../sim/runner/runtime_policy.py)。 |
| M5 | 2026-12-05 正式冻结 H100 GEM 五负载。作业 999 等合计单实例计时 100 次，K=1/2/4/8 并行计时 200 次，另有五份冷启动。旧 SCC 候选的作业 475 属预测量。 |
| M6 首轮 | [显式化实例状态](../sim/direct_gpu/lower_device.cpp)，从未综合 RTL 执行。1684 离线复查 52 文件，两设计各 8 实例逐拍吻合。单实例关波形的执行分项，Tiny TPU 4×4 为 45.46×，同步 Memory 为 9.92×。P9 另行配对，不能混用。 |

**为什么要多一个时钟？** GEM 原始输出曾漏掉输入直通端口，1571 被严格检查拒绝。下一次输入稳定后的值也可能与当前沿后值不同。v2 让真实边沿后输入保持稳定，在 2 ns 后用观察寄存器捕获所有输出，固定检查 17 + 10c 时间槽。沿前和沿后分别对照，不搜索偏移。观察寄存器属于插桩，须计入 GEM 的观察成本。参见[观察与端口](../sim/runner/io_contract.py)、[门级处理](../sim/runner/gem_netlist.py)、[离线检查](../sim/runner/offline_verify.py)。

另一个反例是宽无符号除法。部分超过 64 位的 Icarus 参考结果本身有误。[参考选择](../sim/runner/reference_tool.py) 根据实际 comb.divu 宽度选隔离修复包并校验工具闭集，仍保留四态定义域。缺失已定义位、重复端口或未知控制位不能算零差异。

## VSim CPU 和 Nexus 接入

- 上游 Nexus 的 nexus.sim 调用 Icarus 或 Verilator。[Nexus 6eb8256 补丁](../patches/nexus-vsim-integration-6eb8256.patch) 增加显式 simulator="vsim"。交互接口需要区分推进状态与只读求值，否则读取输出就可能多推进一拍。4774 保留重建联测和 Tiny TPU 顶层波形。这是候选接入。
- [VSim 累积补丁](../patches/vsim-76418c0-to-514a6b3.patch) 中 f3becbc 处理多输出 ABI 和失败传播，5db25f2 增加聚合支持，a516474 修复内存初值与写入时刻，ad50c5f 处理位重解释、算术保护和存储通道。4757–4760 留有 CPU 回归。9835aa3 导出交互运行时，514a6b3 固定脚本行尾。实际 GPU 准备以工具散列为准。
- 76418c0 的五个合成长档相对单线程 Verilator 5.054 的进程墙时比为 1.45–1.95×，有同轮 Icarus 13.0 数据的四项为 20.68–586.38×。修复后的完整矩阵未重测。不能把这些数字作为新接入的性能。

## P0–P10　哪些电路能被安全地并行化

| 阶段 | 原问题与证据 |
|---|---|
| P0 生成范围 | 核查 43 个 HIR 分派、27 个枚举运算与 20 个 TOIR 操作。45 个 RTL 名称中 41 个见于出口，4 个仅见于中间态。各层分母不同。 |
| P1 断点 | 同一批 45 份边界输入，原版 76418c0 仅 2 份产出 LLVM，9835aa3 为 35 份。没有把产出 LLVM 当成执行正确。 |
| P2 准入 | [消费分析](../sim/direct_gpu/p2/consumption.py) 在信息丢失前分开无效负载与可见 X，另保护 S[1] 除余。45 份中 42 份通过，两个定义位 X 和一个无类型参考保留。6515、6531 含补充样本，共 43 设计、45 次回放、28,280 拍。额外 i257 未通过。 |
| P3 组合 | [布尔条件检查](../sim/direct_gpu/p3/domain.py) 补上 5 个有符号除余漏接。两个存储握手控制枚举 96 条可达转换。校内 6536 失败保留，H100 7626 验收 9 设计 12 日程。 |
| P4 统一候选 | [冻结输入与源码参考](../sim/direct_gpu/p4/prepare.py)。6573 在同一 SCC2 身份下核验 5 个迁移设计、3 个预登记留出，共 2,234 拍、47,714 位、8 份波形。 |
| P5 慢例 | agg 每相位 270 个输出、44,430 位。原版单实例主要由一个执行主体推进，直接 16.929 ms、GEM 9.329 ms，配对比 0.551×。资源报告有寄存器溢出，单凭它不能证明原因。 |
| P6 分区实验 | 在冻结 agg 上按归属表从 LLVM 反向切出 135 区。逐拍核对原版与分区的字节输出和全部状态。7860 曾测得 39.208×，8094 为 6.156×，相同设备程序也有显著跨时段波动。 |
| P7 自动判别 | [自动分析](../sim/direct_gpu/p7/plan7.py) 在 agg 恢复 135 区、720 状态，生成的两种 IR 与 P6 一致。留出 delay4/32、mixed4、linked2 分别检验多区、局部合并、全耦合回退。作业 8091。 |
| P8 工程入口 | [统一提交和复核](../sim/direct_gpu/p8/flow8.py)。8092 含 K8、linked2、memory_w3，三份 VCD。恢复得到同一回执，截短 PTX 被拒。当前示例取其中 c000、c002，重新编译全部 PTX。 |
| P9 匹配对照 | [8094 和 8097](RESULTS.md) 计时。8098 批量从源码调用的客户端耗时 117.937 s，分配 7 s，缺少公平的 GEM 全流程配对。双实例聚合慢例仍在。 |
| P10 交付门槛 | 原计划为独立复跑、恢复与负例、清理、可复核图表、演示及组会材料。此仓的整理和 CPU 验收不能据此宣告 P10 完成。 |

**分区判据。** 同时检查 step 和 eval。从每个写回与输出追踪 SSA 操作数，把旧状态和共享的非复位输入连接到相应结果。连通分量决定归属。检查读取先于写入、写入唯一、输出完整、状态均有可观察归属，再按分量[生成代码](../sim/direct_gpu/support/vsim-p6/regions.py)。各区内部仍按时间顺序推进。[CPU 对拍](../sim/direct_gpu/p7/build7.py)比较沿前、沿后、状态快照及只读求值的副作用。单分量、有效域超出规则、在线反馈或多实例均不采用这项优化。输入损坏应报错。

**覆盖边界。** 历史 42 份见过 41 个准入操作名。8098 五例只覆盖其中 27 个，加上 8092、8091、6573 累计 32 个。其余 9 个在这组作业中未见。名称计数不能证明参数与组合覆盖。

**接口反例。** P9 的原始 SV 在 WSL CPU 上核对了 50 次行输出和 10 份 VCD。项目 API 实际调用 Icarus 11 或 Verilator 5.026，16 份匹配、2 份按预期停止。Event 交换在复位时 kick_valid 为 1、ready 为 0，索引 2 解除复位并撤下请求，两端都报告 ready 前输入改变。DUT 在复位沿取消传输与驱动端是否必须保持请求是两个问题。保留原刺激，不混入双相原始 SV 排名。VCS 缺实测。

## 原始记录索引

有权限时可在[冻结档案](https://github.com/duanyan1997/Nexus-VSim-GPU/tree/2abbf2d462f1d8ac3bc929a2a72ed11a08370af0)核对以下相对路径。无需这些文件即可执行首页命令。

- M0–M5 见 `gpu-sim-study/notes/history/DEEPSEEK_HANDOFF.md` 和 `gpu-sim-study/notes/results/current-nexus/upstream-d7d225c/SCC2-CLOSURE-2026-12-02/M5-SCC2-BASELINE-REPORT.md`。
- CPU、接入与 M6 见 `vsim-study/CLOSEOUT-2026-12-05.md`、`vsim-study/nexus-sim-integration/` 和 `gpu-sim-study/direct_gpu/README.md`。
- 在 `gpu-sim-study/notes/results/` 下，查 `vsim-p4/roadmap.md`、`vsim-p5` 至 `vsim-p9` 各目录的 README、`vsim-p9/coverage9.json` 及 `receipt-8094.tgz`、`receipt-8097.tgz`。P10 的原定内容见 `vsim-p7/README.md` 开头。
