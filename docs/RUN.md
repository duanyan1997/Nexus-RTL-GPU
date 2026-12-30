# 从源码构建、核验和恢复

[无需实验室资源的 CPU 回放](../README.md)从 K8 的 LLVM 开始。下文从 Nexus Python 开始。只执行可信的设计和激励。工作目录为本仓根目录，Python 保持断言开启。准备、复查和打包都不连接 GPU。

## 完整构建需要哪些权限

实测 x86-64 Ubuntu 26.04、Python 3.14.4、Git、GCC、Docker Engine。Windows 客户端用 Python 3.12.10、WSL Ubuntu，构建工具装在 Ubuntu 内。Linux 直接用 python3。Windows 由 wsl.exe 启动 Ubuntu 的 python3，要求发行版名 Ubuntu，可通过 /mnt 访问本仓。

首次搭建有两条外部依赖。需要获准取得 Nexus 构建环境和 vdb 源码或冻结工具。镜像 ID 和文件散列只能验货。没有确认可从公共网络取回全套历史二进制的地址，本仓不再分发这些文件。只有展示仓权限时可完整运行首页的 CPU 回放、分区负例和计时复算。

向提供工具的实验室索取以下**按版本标记的目录**及两个 docker save 镜像包。可在授权的现有机器上用只读来源目录建立下表布局，无需改源码或锁。不要用 latest 猜测版本。

| Linux 资产根下的相对位置 | 必要内容及来源 |
|---|---|
| nexus/ | [Nexus](https://github.com/circt-goods/Nexus) d7d225c 的 Linux 构建树，含 source-snapshot.json、.venv-new、mlir/build。容器内 Python 3.12 和 CIRCT 5306f6f，按[锁](../sim/nexus-runtime.json)检查源文件和 6 个原生库。只有 Git 源码不足以运行此项。 |
| d7d225c-minfix-scc2/ | [SCC2 构建回执](../sim/runtime-variants/scc2-build.json)对应的覆盖目录，保留 nexus 和 mlir 相对层级。基准源码、[补丁](../sim/patches/current-nexus/d7d225c-minfix-scc2.patch)、覆盖内容分别验证。 |
| pin/ | VSim 用的 [CIRCT firtool 1.74.0](https://github.com/llvm/circt/releases/tag/firtool-1.74.0) 开发包，含 include、lib 和 CMake 配置。历史构建在 lib/cmake/mlir/MLIRTargets.cmake 检查跨导出集目标前加入 `include("${CMAKE_CURRENT_LIST_DIR}/../circt/CIRCTTargets.cmake")`。检查 lib 直接子目录的 582 个共享库名和内容。 |
| llvm/bin/ | Ubuntu 的 llvm-21 版本 1:21.1.8-6ubuntu1 amd64，需匹配的系统动态库。放置能运行的 llc、opt，核对[编译器散列](../sim/direct_gpu/compiler.json)。 |
| iverilog/ | [Icarus 13 宽除法包](../sim/runner/iverilog-tool.json) 的 deployment-package 内容，包括构建证据和完整前缀。系统 Icarus 不能替代。 |
| vsim/bin/ | 需要 vsim-tool 和 bridge_nexus_seq.py。可用下面的构建脚本生成，不能直接替换成其他发行版。 |

已获授权的接收方在 Linux 执行下列命令。输入工具包所在绝对目录，目录下应有表中各目录、capture.tar 和 lower.tar。仅首次导入镜像时运行两条 load，已安装可直接检查。可通过 NEXUS_ASSETS 指向其他绝对路径。默认根为 `$HOME/.local/share/nexus-rtl-gpu`，Windows 调用 WSL 时推荐用此默认位置或在该位置建立指向工具目录的链接。

```bash
read -r -p 'Linux asset directory: ' NEXUS_ASSETS
export NEXUS_ASSETS
docker load -i "$NEXUS_ASSETS/capture.tar"
docker load -i "$NEXUS_ASSETS/lower.tar"
python3 -B doctor.py
```

捕获镜像 ID 为 `sha256:72dfe5b0e9fcc20390d9ee7c75eabcf0d4462c65c0ec880e8137de4e1f8ccd4a`。降级编译镜像 ID 为 `sha256:0b1f2772fb2be24229172cdd24e86da4d19bc23889031912d7d94cd69b973d49`，历史仓名 ghcr.io/circt-goods/nexus-lang。实测复用了已导入镜像，未在新主机重装 Docker 或验证镜像分发。

`DOCTOR_OK` 只确认本机依赖。出现 FAIL 时按行检查目录、读取权限、Docker 服务、动态库或版本，禁止改散列放行。锁内的原主机路径用于保留版本身份，实际挂载从[当前目录配置](../sim/direct_gpu/build.py)解析。宿主端 stimulus.py 的位置读取变化使 P2 脚本清单由 2a07f1e7 变为 a707ea47，仍按全散列验证。请使用新的工作目录，历史回执配历史代码。

### 从基准构建 VSim

已有匹配的工具可跳过此节。需要上述 pin、降级编译镜像、[vdb](https://github.com/circt-goods/vdb) 的独立读取权限及 gecko 子模块。使用 Linux 文件系统和新输出目录，避免自动转换行尾。以下最后一步仅在资产根尚无 vsim 时建立链接，保留构建目录。

```bash
work=$(mktemp -d)
git -c core.autocrlf=false clone --no-checkout https://github.com/circt-goods/vdb.git "$work/vdb"
git -C "$work/vdb" -c core.autocrlf=false checkout --detach 76418c0fac9659648814100c894acefb248a22a6
git -C "$work/vdb" submodule update --init vsim/3rdparty/gecko
bash build-vsim.sh "$work/vdb" "$work/output" && ln -sT "$work/output/build" "$NEXUS_ASSETS/vsim"
python3 -B doctor.py
```

[脚本](../build-vsim.sh)只改新副本，应用仓内累积补丁，跳过独立 LLDB 调试器，按冻结构建还原源码行尾。成功需见运行接口测试、两个 OK 和 VSIM_BUILD_OK。实测输入为本机 Git 的原始 LF 文件及已准备的 gecko，未重新下载私有源码。历史发布构建出现过 3680cb6b / 47bbe950，当前必须是 fe0a422b / b14500fd。两套工具不能互认。

## 首次运行与核验

在 Linux 同一终端执行。Windows 可在 PowerShell 用 python 替换 python3。

```bash
python3 -B demo.py --prepare
read -r -p 'WORK path: ' work
python3 -B demo.py --check-work "$work"
```

看到两次 CPU_MATCH、K8 的 candidate 8、memory_w3 的 original validity domain 和 DEMO_OK。取终端最后一行 WORK 后的绝对路径。复查不重新编译。比较 K8 的 design.ll 和两例各自 case.json、runtime.json、device.ptx 的[固定散列](../tests/reference-8092.json)。查看 WORK 下 cpu/c000、cpu/c001 中的 identity.log、reference、cpu 以及 stage/lowering.json。只读检查无法证明 GPU 已运行。

## 授权服务器上的直接路径

以下实卡命令保留给已授权的用户，本轮没有重新提交作业。先查询自己的 Slurm 队列与预算。客户端需 PowerShell 7、OpenSSH 和已有的主机密钥验证。用 SSH 配置指定 Host、HostName 和 User。默认别名 h100，可在 PowerShell 用 `$env:NEXUS_H100_HOST = Read-Host 'SSH alias'` 指定。仅使用有效 Slurm 分配。需要 gpu 分区、H100 计算能力 9.0、[作业模板](../sim/direct_gpu/support/vsim-p3/job.sh)指定的 Python、CUDA 13.0 ptxas 与驱动。旧校内模板使用 nexus-p2- 前缀、NEXUS_CAMPUS_HOST 和 NEXUS_CAMPUS_PYTHON，对应计算能力 12.0 与 CUDA 13.4，不能混用。提交后别名及指向均应保持不变。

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

## GEM 对照

在另一个空目录取得有权限的 Nexus 克隆，按原始 LF 字节检出 d7d225c。回到本仓，在 PowerShell 输入该路径。该步骤已用独立本地克隆验证，不需要 WSL 或 SSH。

```powershell
$src = Read-Host "Nexus checkout at d7d225c"
python -B sim/run_gpu.py --reference $src --pack-only --runtime-variant d7d225c-minfix-scc2 --stimulus sim/examples/user-multi-state-k8/stimulus.json
```

`GEM_PAYLOAD_OK` 后应出现 d7d225c 和策略 478299a4 的完整散列。只打包的目录不能恢复为在线作业。正式连接使用 NEXUS_CAMPUS_HOST 指定 SSH 别名，默认 nexus-campus，普通 SSH 无需 Windows WLAN。服务端使用账户 HOME 下的 nexus-upstream-d7d225c、nexus-gpu-variants/d7d225c-minfix-scc2/overlay、edatools-eda/bin、edatools/bin、GEM/target/release、gem-admission/lib、gem-research-20261112/perf/device_info、[sv2v](../sim/runner/sv2v-tool.json)和[参考包](../sim/runner/iverilog-tool.json)。还须提供锁定的 Podman 镜像、PDK、Slurm 及 CUDA 13.4。详见[服务端入口](../sim/runner/server_workflow.py)。本仓未提供这些外部安装包。

上述依赖齐全时，把 --pack-only 换成 --prepare-only 将连接服务器只做 CPU 准备，成功标志 PREPARED_CPU_ONLY。移除该开关会实际提交 GPU 作业。运行中断用 `python -B sim/run_gpu.py --resume <原运行号>`，只使用本版本创建的在线任务。成功后检查 VERIFIED_CURRENT_NEXUS_GPU_SOURCE_EQUIVALENCE 和回执中的 observed.vcd。实际远程步骤本轮未重验。默认两个服务器模板不是同卡，不能将各自日志直接拼成 P9 对照。
