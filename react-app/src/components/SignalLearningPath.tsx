import { useState } from 'react'
import './SignalLearningPath.css'

interface ExperimentLink {
  label: string
  target: string
}

interface LearningUnit {
  title: string
  goal: string
  prerequisite: string
  experiments: readonly ExperimentLink[]
  observe: string
  check: string
}

const ofdm: ExperimentLink = {
  label: '前往 OFDM 实验模式',
  target: 'ofdm-experiment',
}

const units: readonly LearningUnit[] = [
  {
    title: '数字调制与星座图',
    goal: '把比特映射到符号，并从星座图识别 BPSK、QPSK 与 16QAM。',
    prerequisite: '二进制比特、直角坐标。',
    experiments: [
      { label: '前往 BPSK 比特与波形', target: 'bpsk-controls' },
      { label: '前往 QPSK 星座图', target: 'qpsk-title' },
      { label: '前往 16QAM 星座图', target: 'qam-title' },
    ],
    observe: '关闭噪声，用覆盖完整映射的输入观察理想符号、判决坐标与恢复比特。',
    check:
      '分别指出 2、4、16 个理想符号位置，说明每符号承载 1、2、4 个比特，并核对合法输入的无噪声恢复。',
  },
  {
    title: '信道、噪声与误码率',
    goal: '区分加性噪声与衰落，并解释实测 BER 和理论 BER 的差异。',
    prerequisite: '符号映射、硬判决及比特计数。',
    experiments: [
      { label: '前往 BER 曲线实验', target: 'signal-sweep-title' },
      { label: '前往无线衰落实验', target: 'channel-title' },
    ],
    observe:
      '先用 AWGN 曲线比较不同 Eb/N₀ 下的误码数和总比特数，再观察无线衰落实验的信道与估计条件。',
    check:
      '用一组实测计数算出 BER，并解释有限样本的零误码为何不能推出真实 BER 为零。',
  },
  {
    title: '载波频偏与同步',
    goal: '识别固定相偏与随时间累积的频偏，理解接收机同步的作用。',
    prerequisite: '复平面相位、星座图及判决。',
    experiments: [
      { label: '前往相位与频率偏移实验', target: 'carrier-title' },
      { label: '前往 OFDM 接收同步', target: 'joint-sync-title' },
    ],
    observe:
      '固定种子和调制，分别改变相位与频率偏移；在 OFDM 同步对照中查看偏移对接收端的影响。',
    check:
      '从符号序列描述固定旋转与累积旋转的区别，并说出同步估计和补偿分别解决什么。',
  },
  {
    title: 'OFDM 基本原理',
    goal: '理解 IFFT 合成与 FFT 分离子载波，以及训练符号和数据符号的分工。',
    prerequisite: '复数符号、频域表示及正交性。',
    experiments: [ofdm],
    observe:
      '手动选择全训练模式，先用 AWGN 查看 FFT 长度、每侧活动载波、训练和数据符号。一次只改一个参数。',
    check:
      '画出一帧中的训练和数据符号，给定每侧活动载波数能算出两侧活动载波总数，并说明 DC 为何不计入。',
  },
  {
    title: '多径信道与循环前缀',
    goal: '用最大有效抽头时延判断循环前缀（CP）是否足够。',
    prerequisite: 'OFDM 帧、离散采样时延及多径叠加。',
    experiments: [ofdm],
    observe:
      '在梳状导频的「交互可视化」中选择「循环前缀」，让 CP 跨过最远非零抽头的时延。再从「实验引导」填入 CP0 对照，手动运行后在「解读所选结果」中比较 AWGN 与多径。',
    check:
      '给定最大有效时延 7 个采样，能判断 CP=6 不足、CP=7 足够，并解释 CP 不足时为何不能沿用标量理论项。',
  },
  {
    title: '信道估计、导频插值及均衡',
    goal: '用导频重建复数信道，区分均衡原始输出、判决坐标和 BER。',
    prerequisite: '有符号频率坐标、复数线性插值及单抽头信道模型。',
    experiments: [ofdm],
    observe:
      '在梳状导频的「交互可视化」中观察跨 DC 插值和深衰落均衡，再从「实验引导」运行导频密度对照。在结果表中分别比较原始输出误差、判决坐标 EVM 和信道估计 NMSE。',
    check:
      '能分别按实部、虚部计算插值，指出零信道时判决不可用，并说明同 CSI 的增益感知硬判决为何不能单凭原始输出幅度判定谁的 BER 更低。',
  },
  {
    title: '高级 OFDM 实验与研究边界',
    goal: '读懂可复现的配对实验记录，说明证据支持的范围。',
    prerequisite: 'CP、信道估计、能量口径和有限样本统计。',
    experiments: [ofdm],
    observe:
      '在梳状导频模式展开「实验引导」，手动运行一组对照。在「解读所选结果」核对该记录的能量口径，到 BER 表查看总位数与擦除；跨布局时选择共同数据位置。',
    check:
      '能写出包含对照条件、配对差及逐格区间的观察，或在配对差不可估计时注明逻辑界限与原因。教学夹具、开发性对照和冻结科研结论有各自的证据范围。',
  },
]

export default function SignalLearningPath({
  onOpenExperiment,
}: {
  onOpenExperiment: (target: string) => boolean
}) {
  const [unavailable, setUnavailable] = useState(false)

  return (
    <details className="signal-learning">
      <summary>通信工程学习路径</summary>
      <p className="signal-learning-intro">
        从星座图到 OFDM 对照实验。可从任一主题开始，每个单元都有实验和自检。
      </p>
      <ol className="signal-learning-units" aria-label="学习单元">
        {units.map((unit) => (
          <li key={unit.title}>
            <details name="signal-learning-unit">
              <summary onClick={() => setUnavailable(false)}>
                {unit.title}
              </summary>
              <dl>
                <div>
                  <dt>学习目标</dt>
                  <dd>{unit.goal}</dd>
                </div>
                <div>
                  <dt>前置知识</dt>
                  <dd>{unit.prerequisite}</dd>
                </div>
                <div>
                  <dt>推荐实验</dt>
                  <dd className="signal-learning-actions">
                    {unit.experiments.map(({ label, target }) => (
                      <button
                        key={target}
                        type="button"
                        onClick={() =>
                          setUnavailable(!onOpenExperiment(target))
                        }
                      >
                        {label}
                      </button>
                    ))}
                  </dd>
                </div>
                <div>
                  <dt>观察重点</dt>
                  <dd>{unit.observe}</dd>
                </div>
                <div>
                  <dt>可检验成果</dt>
                  <dd>{unit.check}</dd>
                </div>
              </dl>
            </details>
          </li>
        ))}
      </ol>
      <p className="signal-learning-status" role="status">
        {unavailable && '实验区尚未加载完成，请稍后再打开。'}
      </p>
    </details>
  )
}
