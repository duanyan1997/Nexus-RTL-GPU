# Nexus RTL GPU

把 Nexus Python 电路生成的**未综合 RTL**编译成 GPU 仿真程序。VSim 负责保留字级运算与状态更新，后端根据数据依赖选择并行区域。用同源四态参考、独立模型和 GEM 对照检查结果。

[运行环境与实卡流程](docs/RUN.md) · [H100 结果和限制](docs/RESULTS.md) · [仿真入口](sim/direct_gpu/p8/flow8.py) · [两组示例](sim/examples/)

## 从哪里开始

有 Python 3.12 和 Git 即可检查项目文件、输入与失败处理。无需 GPU、SSH 或第三方 Python 包。

```sh
git clone https://github.com/duanyan1997/Nexus-RTL-GPU.git
cd Nexus-RTL-GPU
python -B demo.py
python -B -m unittest discover -s tests
```

第一条 Python 命令会打印两个电路和 `PREFLIGHT_OK`。第二条运行 5 个测试，包含修改载荷、重复归档成员、非法后端和重复提交等负例。预检不执行 RTL 仿真。

### 从源码重新构建

在[已配置的 Windows + WSL 环境](docs/RUN.md)执行

```powershell
python -B demo.py --prepare
```

程序将重新运行两个 Python 设计和刺激，导出 CIRCT 与仿真 SV，逐拍检查 CPU 输出，生成 LLVM 和 PTX，最后核对六个文件的 SHA-256。不下载历史实验包，不提交 GPU 作业。

| 输入 | 要验证的行为 | 预期 |
|---|---|---|
| [8 路累加器](sim/examples/user-multi-state-k8/) | 状态独立时能否自动分区 | 8 区，130 帧 |
| [三写口存储器](sim/examples/user-memory-w3/) | 有效性域不满足分区条件时能否保留原路径 | 原路径，1,164 帧 |

成功末行附近会打印 `DEMO_OK 2 designs, 6 matching files` 和新的 `WORK` 路径。参照值为历史 H100 作业 8092 的两个输入，每例仅保留 [case、runtime 和 PTX 的指纹](tests/reference-8092.json)。重新上卡和查看波形见[运行说明](docs/RUN.md)。

## 实现

```text
Nexus Python + stimulus
  ├─ simulation SV → 四态参考与有效位检查
  ├─ design.circt → VSim → LLVM → 依赖分析 → PTX → Slurm GPU
  └─ 同源 RTL → 综合与门级转换 → GEM 对照
```

| 模块 | 作用 |
|---|---|
| [语义准入](sim/direct_gpu/p2/) 和 [补丁](sim/direct_gpu/p3/) | 在信息丢失前检查未知值、位宽和除余等条件 |
| [输入与验证](sim/direct_gpu/p4/) | 绑定设计、激励、时序、工具身份和参考输出 |
| [区域划分](sim/direct_gpu/p7/plan7.py) | 检查实际状态、输入和输出依赖，对适用电路生成独立区域 |
| [执行和恢复](sim/direct_gpu/p8/) | 生成任务、核验服务器回执和波形，区分新任务与恢复 |
| [GEM](sim/run_gpu.py) · [集成补丁](patches/) | 独立对照与 Nexus/VSim 接入工作 |

## 已取得的结果

历史 H100 单实例对照中，五个冻结负载的直接仿真时间都短于 GEM。双实例聚合更新曾慢于 GEM。覆盖、失败案例、实测口径及本仓版本与历史测量版本的差异见 [结果说明](docs/RESULTS.md)。

当前仓库保留运行代码、必要配置、最小示例、测试和结果摘要。历史实验目录、编译缓存、完整日志和波形独立归档。
