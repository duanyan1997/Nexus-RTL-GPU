# Nexus RTL GPU

把 Nexus Python 生成的未综合 RTL 编译成 GPU 仿真程序，逐拍核对输出，并与综合后的 GEM 进行同卡对照。核心问题是**一个电路内部哪些状态可以同时推进**。把独立更新分开执行，能改善大电路的单轨迹仿真。遇到耦合或无法证明独立的输入，后端保留原执行路径。

[研究历程和反例](docs/HISTORY.md) · [H100 测量与复算](docs/RESULTS.md) · [从源码编译和上卡](docs/RUN.md)

## 先跑一次真实分区

只需本仓读取权限、Git、64 位 Python 3.12 和一个 CPU 编译依赖。在 Windows 或 Linux 的新目录执行，保持 Python 断言开启。程序会编译和执行仓内 LLVM，请使用可信的检出版本。

```sh
git clone https://github.com/duanyan1997/Nexus-RTL-GPU.git
cd Nexus-RTL-GPU
python -m venv .venv
```

在 PowerShell 运行 `.\.venv\Scripts\Activate.ps1`，在 Linux 运行 `source .venv/bin/activate`。也可直接用虚拟环境里的 Python 完整路径。

```sh
python -m pip install --only-binary=:all: llvmlite==0.47.0
python -B replay.py --trace k8.csv
python -B check_table.py
python -B -m unittest discover -s tests
```

1. 看到 `PLAN_OK 8 regions` 后，[分区器](sim/direct_gpu/p7/plan7.py) 已从真实 [K8 LLVM](tests/k8/design.ll) 找到 8 个独立区域。把各路改为读取同一数据输入的负例会退回原路径。
2. `REPLAY_OK` 表示 CPU 即时编译的原版和分区版对上了 130 帧、两相 16,640 个输出位和逐拍状态。另有 1 帧复位预热及 10 帧非零初态压力测试。程序重放[刺激](sim/examples/user-multi-state-k8/stimulus.py)，用[独立模型](sim/examples/user-multi-state-k8/model.py)和冻结四态参考交叉检查。打开 `k8.csv`，第 70 帧能看到复位前后的 8 个输出。重复执行请换新文件名，或省略 `--trace k8.csv`。
3. `TABLE_OK` 表示从两份 H100 回执摘取的 70 对正式测量重算出表中 20 项。11 个测试应以 `OK` 结束，包括故意翻转最后一位的拒绝测试。

无 pip 时可直接运行 `python -B replay.py --plan` 和 `python -B check_table.py`，覆盖依赖分析、生成设备 IR、回退和复算。此模式不执行编译出的电路。上面的 CPU 实跑从编译中间产物开始，不需要私有编译器、实验室网络、GPU 或旧档案。

## 从电路走到设备

```text
Nexus Python + 类型化刺激
 ├─ simulation SV → 四态参考 → 边沿前后有定义的输出
 ├─ design.circt → VSim → LLVM → 依赖分析 → 原版或分区 PTX → Slurm → VCD
 └─ 同源 RTL → 综合、映射和观察寄存器 → GEM → Slurm → VCD
```

已配置工具链的 Linux 或 Windows + WSL 用户可按[环境手册](docs/RUN.md)执行 `python -B demo.py --prepare`。这会从源码生成 K8 和三写口存储器，核验 K8 的 LLVM 以及历史 H100 作业 8092 中两例的 6 项指纹。单独执行 `demo.py` 只做预检。

| 想检查什么 | 入口 |
|---|---|
| 哪些 X、除余和存储行为能进入后端 | [准入与消费](sim/direct_gpu/p2/) · [有符号除余](sim/direct_gpu/p3/domain.py) · [有效位](sim/runner/observable_bits.py) |
| 如何避免把耦合状态拆开 | [依赖图](sim/direct_gpu/p7/plan7.py) · [生成代码](sim/direct_gpu/support/vsim-p6/regions.py) · [逐拍比较](sim/direct_gpu/p7/build7.py) |
| 如何复核设备执行、失败和恢复 | [统一入口](sim/direct_gpu/p8/flow8.py) · [回执和波形](sim/direct_gpu/p8/verify8.py) · [GEM](sim/run_gpu.py) |
| 为什么还保留慢例 | [配对数据](docs/pairs.json) · [实测口径](docs/RESULTS.md) |

8094 的五个单实例负载中，直接仿真用时均短于 GEM。8097 的双实例聚合更新只有 **0.662×**，Event 交换也出现过内核更快、进程更慢的情况。没有确证普遍加速或全流程加速。性能表的五个负载与上面的功能演示输入分开，仓内可复算历史测量，不能凭两个演示重测整张表。
