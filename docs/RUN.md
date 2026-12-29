# 从两个示例重新运行

## 环境分层

| 操作 | 依赖 | 可观察结果 |
|---|---|---|
| `python -B demo.py` | Git、Python 3.12，默认开启断言 | 核验输入清单和版本声明，打印 PREFLIGHT_OK |
| `python -B demo.py --prepare` | Windows、PowerShell 7、WSL Ubuntu、Docker 及下列已配置编译环境 | 新生成四态参考、CPU 回放、LLVM 和 PTX，打印 DEMO_OK |
| 服务器执行 | 上一步的工作目录、OpenSSH、授权服务器和 Slurm | 逐拍核验 GPU 输出，打印 P8_VERIFIED 和 VCD 路径 |

实测客户端为 Windows Python 3.12.10。CPU 编译与服务器执行使用课题组的固定工具链。仓库没有捆绑容器镜像、预编译的 Nexus 或 VSim、GPU 驱动和登录凭据。从空白机器安装全部外部工具尚未自动化。

## 准备工作

1. 在 WSL Ubuntu 检查 Docker、Git 和 Python 3。参照 [Nexus 版本锁](../sim/nexus-runtime.json) 放置 d7d225c 的完整源码、Python 环境及原生库。保留源文件和已加载库检查，不要通过修改期望指纹适配未知版本。
2. [SCC2 配置](../sim/runtime-variants/d7d225c-minfix-scc2.json) 指向最小修复补丁与必要的构建身份记录。容器挂载隔离版本，原生构建位于 WSL 的 `/root/nexus-m6-toolchain/d7d225c-minfix-scc2`。运行中使用 [锁定的 LLVM 21](../sim/direct_gpu/compiler.json)。
3. [容器入口](../sim/direct_gpu/build.py) 定义 VSIM 工具目录、依赖挂载、镜像与四态工具包位置。VSim 需包含 `--out-runtime` 与对应桥接脚本。[Nexus 补丁](../patches/nexus-vsim-integration-6eb8256.patch) 和 [VSim 累积补丁](../patches/vsim-76418c0-to-514a6b3.patch) 分别以 d7d225c、76418c0 为基准。文本补丁可应用不能保证二进制身份一致。
4. 用有权限的实验机执行时，保持受信任的设计和激励。仿真会执行 Python 输入代码。此仓不含旧设计的 PTX 缓存，非分区设计也从本轮生成的 LLVM 编译。

## 首次运行与核验

在仓库根目录执行以下命令。保留终端输出中的 `WORK` 路径，每次运行都会生成独立目录。

```powershell
python -B demo.py --prepare
```

- 两个 `CPU_MATCH` 表示已通过 CPU 和原始 RTL 对照。第一个示例为 8 区，第二个示例由于有效性条件保持原路径。
- `P8_READY` 表示本次准备完成。查看工作目录中的 `cpu/c000/reference`、`cpu/c001/reference`、`stage/lowering.json`、`stage/c000/device.ptx` 和 `stage/c001/device.ptx`。
- `DEMO_OK` 表示两个示例的 case、runtime 和 PTX 与参考指纹一致。要检查已经生成的目录，将 `$work` 设为上述 WORK 路径，执行 `python -B demo.py --check-work $work`。

## 提交 H100 作业

这一步需要服务器授权，会申请 Slurm 资源。使用者应先确认自己的配额与队列，配置 SSH 别名 `h100`，并核对 [作业模板](../sim/direct_gpu/support/vsim-p3/job.sh) 的设备、分区、工具路径。客户端还支持另一个独立的 `nexus-campus` 环境，配置不能互换。本版本没有重新提交实卡作业。

```powershell
$flow = "sim/direct_gpu/p8/flow8.py"
$work = Read-Host "粘贴 DEMO_OK 下方的 WORK 路径"
$run = "nexus-p3-p8-" + [guid]::NewGuid().ToString("N")
python -B $flow --work $work --send --run $run
```

已有运行状态不明时保留工作目录和原作业号。核对服务器实际状态，仅恢复原任务，勿重新提交。

```powershell
python -B $flow --work $work --resume
```

完整回执到达后，以下命令只核对本地结果。成功时打印 `P8_VERIFIED`，可用 GTKWave 打开输出的 `c000.vcd` 和 `c001.vcd`。

```powershell
python -B $flow --work $work --verify
```

## 换用自己的电路

从 [三写口存储器清单](../sim/examples/user-memory-w3/stimulus.json) 复制一份独立目录，保持文件列表、入口、激励函数和目标周期数与源码一致。用下面的命令先完成 CPU 准备。自定义输入需要独立的正确性预期，不使用双示例的固定指纹。

```powershell
$flow = "sim/direct_gpu/p8/flow8.py"
$work = "/var/tmp/nexus-design-" + [guid]::NewGuid().ToString("N")
python -B $flow --work $work --backend auto --repeats 3 --stimulus sim/examples/user-memory-w3/stimulus.json
```

`auto` 尝试按依赖做安全分区，`original` 保持未分区。重复次数表示相同初态的重放次数。单实例离线流程不能替代在线反馈、多实例并发或全部语义的独立验收。
