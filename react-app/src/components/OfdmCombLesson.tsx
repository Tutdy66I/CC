import type { OfdmCombSummary } from "../lib/ofdmCombResearch";
import type { OfdmCombPlan } from "../lib/ofdmCombTypes";
import "./OfdmCombLesson.css";

interface GuideProps {
  plan: OfdmCombPlan | null;
  disabled: boolean;
  onChoosePlan: (shortPrefix: boolean) => void;
}

export function OfdmCombLesson({ plan, disabled, onChoosePlan }: GuideProps) {
  const maximumDelay = plan?.taps.reduce(
    (maximum, tap) => Math.max(maximum, tap.delay),
    0,
  );
  return (
    <details className="ofdm-lesson">
      <summary>实验引导</summary>
      <div className="ofdm-lesson-body">
        <h3>用导频估计各载波的信道</h3>
        <p>
          先理解复数调制、FFT 和循环前缀，再用相同波形比较全训练 LS 与梳状
          LS。运行前写下预期，完成后在相同信道、布局、信噪比和统计范围下解释结果。
        </p>
        <h4>选择一组对照</h4>
        <ul>
          <li>
            从 QPSK、N128、CP16、4/8 个导频开始。先看 AWGN，再选 Rayleigh
            对照共同位置：更密的导频可能减小频率选择性信道的插值偏差，但也占用更多数据载波。
          </li>
          <li>
            保持其他参数相同，将 CP16 改为 CP0。在默认多径上预期出现
            ISI/ICI，核对理想 CSI 的标量理论项是否变为不适用。在 AWGN 下， CP0
            仍足够。
          </li>
        </ul>
        <div className="ofdm-lesson-actions">
          <button
            type="button"
            disabled={disabled}
            onClick={() => onChoosePlan(false)}
          >
            填入导频密度对照
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => onChoosePlan(true)}
          >
            填入 CP0 对照
          </button>
        </div>
        <h4>运行前检查</h4>
        <p>
          {plan && maximumDelay !== undefined ? (
            <>
              当前 CP 为 {plan.cp}，配置抽头的最大时延为 {maximumDelay} 个采样。
              {plan.cp >= maximumDelay
                ? "按时延上界，CP 对配置的多径模型充分。"
                : "若最远抽头非零，当前 CP 可能不足；以结果的模型标记为准。"}{" "}
              已选择 {plan.pilotLayouts.length} 个布局，使用{" "}
              {plan.energyBasis === "data-eb" ? "data Eb/N₀" : "total Eb/N₀"}。
            </>
          ) : (
            "请先修正表单中的无效参数，再用当前方案形成预期。"
          )}
        </p>
        <details>
          <summary>参数怎么影响结果</summary>
          <dl className="ofdm-lesson-terms">
            <dt>训练符号、导频密度与插值</dt>
            <dd>
              全训练 LS 使用每帧开头的全带宽训练符号；梳状 LS 每个数据符号用
              Yₚ/Pₚ
              在导频处估计，并对实部、虚部按实际频率坐标插值。布局必须覆盖两端，跨
              DC 仍用真实距离。三种 CSI 共用含全训练符号的发送帧和接收波形。
            </dd>
            <dt>CP、时延、FFT 与数据符号数</dt>
            <dd>
              CP 至少覆盖最大有效抽头时延时，可使用逐载波模型。CP 不足时连续 FIR
              保留 ISI/ICI，单抽头理想 CSI 也无法消除它们。FFT
              长度、活动载波和数据符号数决定栅格与训练摊销，一次只改要研究的参数。
            </dd>
            <dt>均衡与误差指标</dt>
            <dd>
              ZF 在深衰落处可能放大噪声。这里的标量 MMSE 使用仿真 N₀
              并收缩增益； 同 CSI 的增益感知未编码硬判决应一致。BER
              数硬判决错误，判决坐标 EVM 衡量星座的连续偏差，信道估计 MSE/NMSE
              衡量 CSI 误差，三者可能给出不同排序。
            </dd>
            <dt>能量口径与公平比较</dt>
            <dd>
              data Eb/N₀ 以数据位能量归一化。total Eb/N₀ 将训练、导频及 CP
              计入每个数据位的期望总能量，同标称 dB 下不同布局的实际 N₀
              可能不同。
              跨布局使用共同数据位置，配对帧共用抽头、虚拟载荷和标准噪声。
            </dd>
          </dl>
        </details>
      </div>
    </details>
  );
}

const metric = (value: number | null) =>
  value === null ? "不适用" : value.toExponential(3);

export function OfdmPairedBer({
  pair,
  formatBound = metric,
}: {
  pair: OfdmCombSummary["pairedDifference"];
  formatBound?: (value: number) => string;
}) {
  const [low, high] = pair.interval;
  if (pair.mean === null) {
    return (
      <>
        配对 BER 差不可估计，逻辑界限为 [{low}, {high}]。
      </>
    );
  }
  return (
    <>
      配对 BER 差为 {metric(pair.mean)}，逐格 95% 区间为 [{formatBound(low)},{" "}
      {formatBound(high)}]。
    </>
  );
}

export function OfdmCombResultLesson({
  comb,
  training,
  ideal,
  energyBasis,
}: {
  comb: OfdmCombSummary;
  training: OfdmCombSummary;
  ideal: OfdmCombSummary;
  energyBasis: OfdmCombPlan["energyBasis"];
}) {
  const pair = comb.pairedDifference;
  const incomplete = [comb, training, ideal].some(
    (row) => row.failedFrames > 0 || row.erasedBits > 0 || row.ber === null,
  );
  const intervalContainsZero = pair.interval[0] <= 0 && pair.interval[1] >= 0;

  return (
    <details className="ofdm-lesson">
      <summary>解读所选结果</summary>
      <div className="ofdm-lesson-body">
        <p>
          布局 {comb.layout + 1} / {comb.channel} / {comb.ebN0Db} dB /{" "}
          {comb.scope === "common" ? "共同数据位置" : "本布局全部数据位置"} /{" "}
          {comb.frames} 个计划帧的汇总，含失败帧。
        </p>
        <p>
          所选记录能量口径：
          {energyBasis === "data-eb"
            ? "data Eb/N₀"
            : "total Eb/N₀（计入训练、导频和 CP）"}
        </p>
        <dl className="ofdm-lesson-terms">
          <dt>同一均衡器下比较信道估计</dt>
          <dd>
            同用 ZF 时，全训练 BER 为 {metric(training.ber)}，梳状 BER 为{" "}
            {metric(comb.ber)}；梳状判决坐标 EVM 为{" "}
            {metric(comb.decisionEvmRms)}， 信道估计 NMSE 为{" "}
            {metric(comb.channelNmse)}。同 CSI 的 ZF 与 MMSE
            可在下方表格核对硬判决和原始输出。
          </dd>
          <dt>配对差与不确定性</dt>
          <dd>
            梳状 ZF 减全训练 ZF。
            <OfdmPairedBer pair={pair} />
            {pair.mean === null ? (
              <ul>
                <li>
                  梳状 ZF：计划 {comb.bits} 位，擦除 {comb.erasedBits} 位，失败{" "}
                  {comb.failedFrames} 帧。
                </li>
                <li>
                  全训练 ZF：计划 {training.bits} 位，擦除 {training.erasedBits}{" "}
                  位，失败 {training.failedFrames} 帧。
                </li>
              </ul>
            ) : incomplete ? (
              "本格有失败、擦除或缺失指标；查看原分母及界限，不据此给出性能排名。"
            ) : intervalContainsZero ? (
              "区间包含零，此格未给出明确的差异方向。"
            ) : (
              "区间未包含零；差异只适用于本格的条件和样本。"
            )}
          </dd>
          <dt>理论与实测</dt>
          <dd>
            {!comb.cpSufficient ? (
              "CP 不足，标量 BER 理论及插值偏差/导频噪声分解不适用。保留实测 ISI/ICI 与单抽头对照。"
            ) : (
              <>
                理想 CSI 的实测 ZF BER 为 {metric(ideal.ber)}；其理论 BER 为{" "}
                {metric(ideal.idealTheoryBer)}。
                当该理论项适用时，有限帧、噪声和信道抽样可能导致差异。CP
                充分时还可对照梳状实测估计 MSE {metric(comb.lsMse)}
                、条件插值偏差 {metric(
                  comb.interpolationBias,
                )} 与导频噪声项 {metric(comb.pilotNoise)}。
              </>
            )}
          </dd>
        </dl>
        <p>
          统计单位为帧，区间不校正多重比较。EVM 与估计误差沿用原描述性口径。
          本实验使用帧内静态 SISO 模型，适用于教学与工程筛查。
        </p>
      </div>
    </details>
  );
}
