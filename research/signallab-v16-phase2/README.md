# SignalLab AI v1.6 Phase 2 CPU 开发结果

**Phase 2A 和 Phase 2B 完成。Phase 3 尚未授权。**

基线是 Phase 1B 归档提交 `905e288599234096d2ca447f9607872350220035`。本地研究分支为 `codex/signallab-v16-phase2`。执行前登记和模型源固定在 `731db82f92ce5cc5b335ba8df3f7a68da313c750`。[登记说明](preregistration.md) · [机器配置](plan.json)

## 环境验收

| 项目       | 通过证据                                                                                                                                                                                                                                                      |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| CPython    | Windows x64 CPython 3.14.10。官方安装包 SHA-256 `92480239264744fe0386a1bd8275786fefa126e3129e56a68e22b52c73329965` 一致。Windows Authenticode 验证为 Valid，签发对象为 Python Software Foundation，并识别 Microsoft 时间戳签名。独立 Sigstore bundle 未验证。 |
| 隔离       | 安装目录 `output/signallab-v16-phase2-runtime/cpython-3.14.10`，虚拟环境在同级 `venv`。用户及系统 PATH 摘要安装前后一致。旧 Python 3.9.12 仍可启动，Store Python 和旧启动器保留。                                                                             |
| PyTorch    | `torch==2.15.0+cpu`。按官方 CPU 索引与 PyPI 的报告解析，下载核对 10 个发行物的 SHA-256，再从本地 wheelhouse 离线采用 required hashes 安装。pip 26.2.2 来自 CPython 安装包，`pip check` 通过。CUDA 编译及设备可用性均为空或 false。                            |
| 硬件及线程 | AMD Ryzen 9 6900HX，16 逻辑处理器，物理内存 33,567,866,880 B（约 31.26 GiB），探测时可用 17,473,314,816 B。4 intra-op、1 inter-op，开启 PyTorch 确定性算法。                                                                                                  |
| 固定验收   | CPU 张量乘法、Conv1D、自动微分和 AdamW 更新通过。两次相同初始化更新逐值一致，保存并重载模型和 AdamW 状态后继续更新也逐值一致。环境探测峰值工作集 296,554,496 B。                                                                                              |

[发行物、来源和 SHA-256](environment-artifacts.json) · [CPU 验收 JSON](environment-smoke.json) · [CPython 官方发布](https://www.python.org/downloads/release/python-31410/) · [PyTorch 官方 CPU wheel](https://download.pytorch.org/whl/cpu/torch/)

初次探测发现沙箱内的 `platform.machine()` 为空。保留失败日志后改读实际解释器的 PE 机器码 `0x8664`，并核对 64 位指针。PyTorch 日志提示虚拟环境没有可选 NumPy，项目张量路径和纯 Python DSP 夹具均通过，未为此增加依赖。

## 训练、冻结与评估

5 项模型测试通过。测试覆盖张量尺寸、19,234 个参数、两布局零修正与原 LS 精确等价、梯度和异常输入、评分标签变更及三组来源门禁、训练协方差的独立参考对照。固定训练数据共 2,048 帧，验证 512 帧。在第 12 个 epoch 达到登记上限，共 384 次更新。最小验证 MSE 为 **0.0365497057**，选定最早达到最小值的第 **11** 个 epoch。第 12 个 epoch 的验证损失为 0.0374116923，完整保留。环境验证及训练测试无非有限梯度或异常退出。

训练 22.26 秒，峰值工作集 346,931,200 B。选定检查点 SHA-256 为 `fa60d0ea5531deee4c9d0e6994f968a8a8772c863e5ec5a73633e99203400f65`。随后一次固定记录的 512 帧开发留出评估，16 格各 32 帧，耗时 25.07 秒，峰值工作集 305,913,856 B。两阶段的时间和内存均低于登记上限。

- [完整训练日志](run-01/training.jsonl) · [选择和冻结记录](run-01/selected.json) · [选定模型与 AdamW 状态](run-01/epoch-11.pt) · [训练集 LMMSE 先验](run-01/lmmse-training-only.pt)
- [逐帧留出原始记录](run-01/holdout.jsonl) · [五分支完整统计与配对差](run-01/summary.json) · [五分支 BER、EVM、NMSE 曲线](run-01/curves.svg)

## 描述性结果

| Rayleigh，导频间距 8 |  CNN BER | LS + 线性 BER | DFT-LS BER | LMMSE BER |        CNN−DFT-LS |
| -------------------- | -------: | ------------: | ---------: | --------: | ----------------: |
| 0 dB                 | 19.5080% |      19.9637% |   18.8942% |  18.2478% | +0.61384 个百分点 |
| 10 dB                |  3.8086% |       4.3759% |    2.9204% |   2.7995% | +0.88821 个百分点 |
| 20 dB                |  1.0789% |       1.4788% |    0.2976% |   0.2883% | +0.78125 个百分点 |
| 30 dB                |  1.6881% |       2.8599% |    0.0465% |   0.0512% | +1.64156 个百分点 |

CNN 在上述四格均降低了 LS + 线性插值的观测 BER，仍落后于 DFT-LS 与训练集拟合 LMMSE。30 dB 的 CNN NMSE 为 0.036465，DFT-LS 约为 0.000085，提示高 SNR 估计误差需继续定位。四格是不同独立父组的小样本，不能把 20–30 dB 的观测差当成受控 SNR 趋势。Rayleigh、间距 8、0 dB 的 CNN RMS EVM 为 19.31。其中 `holdout/rayleigh/8/0/14` 一帧贡献该格 98.62% 的 EVM 误差平方和。该帧未触发当前擦除规则，保留在原分母；单凭现有计数不足以判定误差的物理原因。

单帧计时包括 CPU 估计、共同 ZF/QPSK 检测及误码计数，不包括共同波形仿真或额外 EVM/NMSE 评分。全留出 p50/p95 为 Perfect CSI 0.366/0.578 ms，线性插值 0.420/0.640 ms，DFT-LS 1.325/2.076 ms，LMMSE 1.414/2.204 ms，CNN 1.412/1.858 ms。CNN 已计入合法特征构造，网络理论为 2,433,024 实 MAC/帧。耗时用于描述本机本轮。

## 公平性和失败审计

- 注册的训练、验证和留出分别具备 2,048、512 和 512 个独立身份。分组根、父组、CSI 内容和 payload/噪声指纹都核对。仅 AWGN 的常数 CSI 自然重复。留出帧由单独评估进程在 checkpoint、训练清单和训练先验摘要固定后生成。训练没有访问评估标签或统计量。LMMSE 只用 CNN 的同一组 2,048 个 Rayleigh 训练信道重新拟合。AWGN 为相对训练分布的独立诊断。
- 五分支处理单份带噪 FFT 观测和公开导频，采用相同能量定义、QPSK、ZF 及误码计数。核对了每格总发送能量、N0 及位数，实测噪声轴能量相对理论范围 0.97642–1.01740。真实 CSI 进入目标、评分和 Perfect CSI 适配。替换评分标签的固定夹具不会改变实用分支预测。
- 每个方法的完整计划分母为 319,488 位，实际各分支失败帧及擦除均为 0。按登记保留未知位计数、原因、有效覆盖率和 BER 可识别区间。所有原始样本和极端 EVM 均保留。数据摘要是开发性证据，仅支持描述性比较。

PR #38 的 PR 和 push 工程 CI 最终均成功，两者 `verify` 成功，Pages 作业跳过。训练和开发留出核验来自本地证据，与工程 CI 分开。既有 TypeScript 两个配置用已装依赖执行 `--noEmit` 也通过。[PR CI](https://github.com/Tutdy66I/CC/actions/runs/46569453256) · [Push CI](https://github.com/Tutdy66I/CC/actions/runs/46569419534)

**Phase 3 建议 Conditional Go，限另行授权的泛化与失效边界研究。** 优先预登记稀疏导频高 SNR 的偏差与深衰落 EVM 尾部问题，并用新的随机域进行验证。当前开发留出组已查看。PR #30、#36 维持 Draft、未合并及 No-Go，v1.5 的 73 项仍为 `not-executed`。本轮未启动 Phase 3、正式研究或部署。
