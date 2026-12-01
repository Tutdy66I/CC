# Phase 2 验收与远端归档

原提交 `f90a811224411faaaa3b19ed854d2f2c14219603`，父提交 `731db82f92ce5cc5b335ba8df3f7a68da313c750`。相对 Phase 1B 归档 `905e288599234096d2ca447f9607872350220035` 共 30 个文件，全部位于 Phase 2 研究目录。总文件大小 5,051,471 字节，最大单文件 1,114,961 字节。凭据、私有数据、个人路径、联系地址与 SVG 外部引用检查未发现待清理项。检查点均为本地生成的合成研究件；12 个序列化文件无静态报告的 unsafe globals，以 `weights_only=True` 在 CPU 成功加载。所有 CNN 工件严格匹配模型键和形状，权重均有限。该检查范围为这批工件。

实际核对 CPython 3.14.10 的基解释器 SHA-256、PyTorch 2.15.0+cpu、10 个 wheel 的摘要与已装版本，`pip check` 无问题，19,234 参数，5 项固定测试通过。按原训练日志复核第 11 个 epoch 为最早的全局验证集最小值。验证原 Epoch 11 SHA-256，再把冻结输入复制到独立重放目录，只有为预算计时而重设的起点发生变化。重放 512 帧的全部非计时字段和汇总与留存值逐项一致，五方法各有 319,488 位计划分母、零擦除。重放未训练或重选 checkpoint。

检查 PR #38 的两个工程工作流。`verify` 均通过，Pages 作业跳过。上述研究重放独立于工程工作流。已推送 Phase 2 原提交并创建 Draft PR #39，基线为 Phase 1B 归档分支，无合并。[Draft PR #39](https://github.com/Tutdy66I/CC/pull/39) · [PR #38 PR CI](https://github.com/Tutdy66I/CC/actions/runs/46569453256) · [PR #38 Push CI](https://github.com/Tutdy66I/CC/actions/runs/46569419534)
