import { useState } from "react";
import {
  teachingBins,
  teachingEqualizers,
  teachingPilots,
  teachingPrefix,
} from "./ofdmTeachingModels";
import "./OfdmConceptExplorer.css";

const number = (value: number, digits = 2) => value.toFixed(digits);
const metric = (value: number | null, digits = 2) =>
  value === null ? "不适用" : number(value, digits);
const signed = (value: number) => (value > 0 ? "+" + value : String(value));
const complex = (value: readonly number[]) =>
  number(value[0], 3) +
  (value[1] < 0 ? " − " : " + ") +
  number(Math.abs(value[1]), 3) +
  "j";

function PilotExplorer() {
  const [density, setDensity] = useState(4);
  const [target, setTarget] = useState(-1);
  const data = teachingPilots(density, target);
  const x = (bin: number) => 36 + (bin + 8) * 20.5;
  return (
    <section aria-labelledby="ofdm-demo-pilots">
      <h3 id="ofdm-demo-pilots">复数插值与导频密度</h3>
      <div className="ofdm-demo-controls">
        <label>
          教学导频数量
          <select
            value={density}
            onChange={(e) => setDensity(Number(e.target.value))}
          >
            {[4, 8, 12].map((count) => (
              <option value={count} key={count}>
                {count} / 16
              </option>
            ))}
          </select>
        </label>
        <label>
          目标子载波
          <select
            value={target}
            onChange={(e) => setTarget(Number(e.target.value))}
          >
            {teachingBins.map((bin) => (
              <option value={bin} key={bin}>
                k = {signed(bin)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <figure>
        <figcaption>
          <span className="demo-reference">参考频响</span>
          <span className="demo-interpolated">线性插值</span>
          <span className="demo-pilot">导频</span>
          <span className="demo-selected">目标估计</span>
        </figcaption>
        <div className="ofdm-demo-pilot-plots">
          {([0, 1] as const).map((part) => {
            const title = part === 0 ? "实部" : "虚部";
            const y = (value: number) =>
              part === 0 ? 106 - value * 41 : 62 - value * 60;
            const points = (samples: typeof data.pilots) =>
              samples
                .map(({ bin, value }) => x(bin) + "," + y(value[part]))
                .join(" ");
            return (
              <svg
                viewBox="0 0 400 140"
                key={part}
                role="img"
                aria-label={"频响" + title + "，真实有符号子载波坐标"}
              >
                <text x="12" y="16">
                  {title}
                </text>
                {(part === 0 ? [0, 1, 2] : [-0.5, 0, 0.5]).map((tick) => (
                  <g key={tick}>
                    <line
                      x1="36"
                      x2="364"
                      y1={y(tick)}
                      y2={y(tick)}
                      className="demo-grid"
                    />
                    <text x="32" y={y(tick) + 4} textAnchor="end">
                      {tick}
                    </text>
                  </g>
                ))}
                <line
                  x1={x(0)}
                  x2={x(0)}
                  y1="17"
                  y2="113"
                  className="demo-dc"
                />
                <line
                  x1={x(target)}
                  x2={x(target)}
                  y1="17"
                  y2="113"
                  className="demo-target"
                />
                <polyline
                  points={points(data.reference)}
                  className="demo-reference"
                />
                <polyline
                  points={points(data.pilots)}
                  className="demo-interpolated"
                />
                {data.pilots.map(({ bin, value }) => (
                  <circle
                    cx={x(bin)}
                    cy={y(value[part])}
                    r="3.5"
                    className="demo-pilot"
                    key={bin}
                  />
                ))}
                <circle
                  cx={x(target)}
                  cy={y(data.estimate[part])}
                  r="5"
                  className="demo-selected"
                />
                {[-8, -4, 0, 4, 8].map((bin) => (
                  <text x={x(bin)} y="130" textAnchor="middle" key={bin}>
                    {bin === 0 ? "0 · DC" : signed(bin)}
                  </text>
                ))}
                <text x="378" y="130">
                  k
                </text>
              </svg>
            );
          })}
        </div>
      </figure>
      <div className="ofdm-demo-readout" role="status">
        <strong>k = {signed(target)}</strong>
        <span>
          左导频 {signed(data.left)}，权重 {number(data.a, 3)} · 右导频{" "}
          {signed(data.right)}，权重 {number(data.b, 3)}
        </span>
        <span>
          估计 {complex(data.estimate)} · 参考 {complex(data.truth)} ·
          复误差幅度 {number(data.error, 3)}
        </span>
        <span>
          导频 {data.positions.length} 个，数据位置{" "}
          {teachingBins.length - data.positions.length} 个
        </span>
      </div>
      <p>DC 留空且占一个坐标。实部与虚部分别使用相同权重，未插值相位角。</p>
    </section>
  );
}

function PrefixExplorer() {
  const [cp, setCp] = useState(4);
  const [delay, setDelay] = useState(7);
  const [active, setActive] = useState(true);
  const model = teachingPrefix(cp, delay, active);
  const x = (value: number) => 34 + value * 27.5;
  return (
    <section aria-labelledby="ofdm-demo-prefix">
      <h3 id="ofdm-demo-prefix">CP 长度与有效抽头</h3>
      <div className="ofdm-demo-controls">
        <label>
          教学 CP 长度（采样）
          <input
            type="range"
            min="0"
            max="12"
            value={cp}
            onChange={(e) => setCp(e.target.valueAsNumber)}
          />
        </label>
        <label>
          最远路径时延（采样）
          <input
            type="range"
            min="3"
            max="12"
            value={delay}
            onChange={(e) => setDelay(e.target.valueAsNumber)}
          />
        </label>
        <label className="ofdm-demo-check">
          <input
            type="checkbox"
            checked={active}
            onChange={(e) => setActive(e.target.checked)}
          />
          启用最远抽头
        </label>
      </div>
      <figure>
        <figcaption>
          <span className="demo-reference">CP 覆盖范围</span>
          <span className="demo-pilot">超出 CP 的有效抽头</span>
        </figcaption>
        <svg
          viewBox="0 0 400 136"
          role="img"
          aria-label="抽头幅度随时延的分布及 CP 截止位置"
        >
          <rect
            x={x(0)}
            y="17"
            width={x(cp) - x(0)}
            height="76"
            className="demo-shade"
          />
          <line x1={x(0)} x2={x(12)} y1="93" y2="93" className="demo-grid" />
          <line x1={x(cp)} x2={x(cp)} y1="17" y2="93" className="demo-target" />
          {model.taps.map(({ delay, amplitude }) => (
            <g
              key={delay}
              className={
                amplitude === 0
                  ? "demo-off"
                  : delay > cp
                    ? "demo-pilot"
                    : "demo-reference"
              }
            >
              <line
                x1={x(delay)}
                x2={x(delay)}
                y1="93"
                y2={93 - amplitude * 62}
              />
              <circle cx={x(delay)} cy={93 - amplitude * 62} r="4" />
            </g>
          ))}
          {[0, 2, 4, 6, 8, 10, 12].map((tick) => (
            <text x={x(tick)} y="112" key={tick} textAnchor="middle">
              {tick}
            </text>
          ))}
          <text x="10" y="23">
            |h|
          </text>
          <text x="364" y="129" textAnchor="end">
            时延
          </text>
        </svg>
      </figure>
      <div className="ofdm-demo-readout" role="status">
        <strong>{model.sufficient ? "CP 充分" : "CP 不足"}</strong>
        <span>
          CP {cp} · 最大有效时延 {model.maxDelay} · 最远路径 {delay}（
          {active ? "有效" : "零增益"}）
        </span>
      </div>
      <p>
        {model.sufficient
          ? "在此帧内静态信道与正确定时下，CP 已覆盖有效时延，可采用逐子载波模型。"
          : "有效抽头跨越保护范围，可能使前符号混入并破坏子载波正交性（ISI/ICI）。逐载波理论不适用。"}
      </p>
    </section>
  );
}

function EqualizerExplorer() {
  const [h, setH] = useState(0.25);
  const [n0, setN0] = useState(0.1);
  const { symbol, branches } = teachingEqualizers(h, n0);
  const [zf, mmse] = branches;
  const decision = zf.decision;
  const limit =
    Math.max(
      1.25,
      ...branches.flatMap((branch) => branch.raw?.map(Math.abs) ?? []),
    ) * 1.12;
  const x = (value: number) => 180 + (65 * value) / limit;
  const y = (value: number) => 84 - (65 * value) / limit;
  return (
    <section aria-labelledby="ofdm-demo-equalizer">
      <h3 id="ofdm-demo-equalizer">ZF 与 MMSE 的原始输出</h3>
      <div className="ofdm-demo-controls">
        <label>
          教学信道幅度 |H|
          <select value={h} onChange={(e) => setH(Number(e.target.value))}>
            {[1, 0.5, 0.25, 0.1, 0.05, 0].map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          教学噪声功率 N₀
          <select value={n0} onChange={(e) => setN0(Number(e.target.value))}>
            {[0, 0.02, 0.1, 0.4].map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </label>
      </div>
      <figure>
        <figcaption>
          <span className="demo-selected">发送符号</span>
          <span className="demo-pilot">ZF 原始值</span>
          <span className="demo-mmse">MMSE 原始值</span>
        </figcaption>
        <svg
          viewBox="0 0 360 165"
          role="img"
          aria-label="发送与均衡原始输出的 I/Q 坐标"
        >
          <line x1="42" x2="318" y1={y(0)} y2={y(0)} className="demo-grid" />
          <line x1={x(0)} x2={x(0)} y1="16" y2="149" className="demo-grid" />
          <text x="324" y="88">
            I
          </text>
          <text x="186" y="16">
            Q
          </text>
          <text x={x(1)} y="103" textAnchor="middle">
            1
          </text>
          <text x="160" y={y(1) + 4}>
            1
          </text>
          <circle
            cx={x(symbol[0])}
            cy={y(symbol[1])}
            r="8"
            className="demo-selected"
          />
          {zf.raw && (
            <circle
              cx={x(zf.raw[0])}
              cy={y(zf.raw[1])}
              r="5"
              className="demo-pilot"
            />
          )}
          {mmse.raw && (
            <rect
              x={x(mmse.raw[0]) - 3}
              y={y(mmse.raw[1]) - 3}
              width="6"
              height="6"
              className="demo-mmse"
            />
          )}
        </svg>
      </figure>
      <table className="ofdm-demo-metrics" aria-label="确定性均衡指标">
        <thead>
          <tr>
            <th scope="col">指标</th>
            <th scope="col">ZF</th>
            <th scope="col">MMSE</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">均衡器系数 |W|</th>
            <td>{metric(zf.coefficient)}</td>
            <td>{metric(mmse.coefficient)}</td>
          </tr>
          <tr>
            <th scope="row">有效增益 α</th>
            <td>{metric(zf.gain, 3)}</td>
            <td>{metric(mmse.gain, 3)}</td>
          </tr>
          <tr>
            <th scope="row">原始输出噪声功率 |W|²N₀</th>
            <td>{metric(zf.outputNoise, 3)}</td>
            <td>{metric(mmse.outputNoise, 3)}</td>
          </tr>
          <tr>
            <th scope="row">原始输出误差平方</th>
            <td>{metric(zf.rawErrorSquared, 3)}</td>
            <td>{metric(mmse.rawErrorSquared, 3)}</td>
          </tr>
          <tr>
            <th scope="row">判决坐标 EVM（单符号）</th>
            <td>{metric(zf.decisionEvm, 3)}</td>
            <td>{metric(mmse.decisionEvm, 3)}</td>
          </tr>
        </tbody>
      </table>
      <p className="ofdm-demo-readout" role="status">
        {decision
          ? "两法共用判决坐标 " +
            complex(decision) +
            "。同 CSI 下增益感知的未编码硬判决一致。"
          : "CSI 为零，两法均擦除，判决坐标和 EVM 不适用。"}
      </p>
      <p>
        固定 QPSK 符号和同一个确定性噪声向量。MMSE 的收缩影响原始输出。BER
        需要实际比特统计。
      </p>
    </section>
  );
}

const concepts = [
  ["pilots", "导频插值"],
  ["prefix", "循环前缀"],
  ["equalizer", "均衡增益"],
] as const;

export default function OfdmConceptExplorer() {
  const [selected, setSelected] =
    useState<(typeof concepts)[number][0]>("pilots");
  return (
    <div className="ofdm-demo">
      <p>确定性教学夹具。参数与下方实验分开，图中数值不写入实验结果。</p>
      <fieldset className="ofdm-demo-topics">
        <legend>选择主题</legend>
        {concepts.map(([key, label]) => (
          <label key={key}>
            <input
              type="radio"
              name="ofdm-teaching-topic"
              checked={selected === key}
              onChange={() => setSelected(key)}
            />
            {label}
          </label>
        ))}
      </fieldset>
      {selected === "pilots" && <PilotExplorer />}
      {selected === "prefix" && <PrefixExplorer />}
      {selected === "equalizer" && <EqualizerExplorer />}
    </div>
  );
}
