import { useEffect, useMemo, useState } from "react";
import { Plot } from "./Report";

type ProportionalTunerProps = {
  ks: number | null;
  kv: number | null;
  referenceVoltage: number;
  maxMeasuredSpeed: number;
};

const SPAN_SECONDS = 10;
const DT = 0.05; // 20 Hz sample rate over 10 seconds (201 points)

function simulateStepResponse(
  targetVelocity: number,
  kp: number,
  ks: number,
  kv: number,
  referenceVoltage: number,
): { targetSeries: [number, number][]; currentSeries: [number, number][] } {
  const steps = Math.round(SPAN_SECONDS / DT);
  const targetSeries: [number, number][] = [];
  const currentSeries: [number, number][] = [];

  // First-order plant approximation derived from measured kV/kS:
  // steady-state: V = kS + kV * w  =>  dw/dt = (V - kS - kV * w) / tau
  const tau = 0.25; // mechanical time constant (s)
  let velocity = 0;

  for (let i = 0; i <= steps; i++) {
    const t = Number((i * DT).toFixed(2));
    targetSeries.push([t, targetVelocity]);
    currentSeries.push([t, velocity]);

    const error = targetVelocity - velocity;
    const ffVoltage = targetVelocity > 0 ? ks + kv * targetVelocity : 0;
    const pVoltage = kp * error * referenceVoltage;
    const appliedVoltage = Math.max(-referenceVoltage, Math.min(referenceVoltage, ffVoltage + pVoltage));

    const effectiveKv = kv > 0 ? kv : 0.05;
    const steadyVelocity = Math.max(0, (appliedVoltage - ks) / effectiveKv);
    velocity += ((steadyVelocity - velocity) / tau) * DT;
  }

  return { targetSeries, currentSeries };
}

export function ProportionalTuner({
  ks,
  kv,
  referenceVoltage,
  maxMeasuredSpeed,
}: ProportionalTunerProps) {
  const defaultTarget = maxMeasuredSpeed > 0 ? Math.round(maxMeasuredSpeed * 0.6) : 50;
  const [kp, setKp] = useState(0.01);
  const [targetVelocity, setTargetVelocity] = useState(defaultTarget);
  const [elapsed, setElapsed] = useState(SPAN_SECONDS);
  const [running, setRunning] = useState(false);

  const safeKs = ks ?? 0;
  const safeKv = kv ?? 0.05;

  const { targetSeries, currentSeries } = useMemo(
    () => simulateStepResponse(targetVelocity, kp, safeKs, safeKv, referenceVoltage),
    [targetVelocity, kp, safeKs, safeKv, referenceVoltage],
  );

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      setElapsed(prev => {
        const next = Number((prev + DT).toFixed(2));
        if (next >= SPAN_SECONDS) {
          setRunning(false);
          return SPAN_SECONDS;
        }
        return next;
      });
    }, DT * 1000);
    return () => window.clearInterval(timer);
  }, [running]);

  const visibleCount = Math.max(2, Math.min(targetSeries.length, Math.floor(elapsed / DT) + 1));

  return (
    <section className="dbg-proportional-tuner">
      <h3>Proportional (P) Tuner</h3>
      <p>
        Tune <strong>kP</strong> using the characterized feedforward model (kS = {safeKs.toFixed(4)} V, kV = {safeKv.toFixed(6)} V/(rad/s)).
        Adjust <strong>P</strong> until the current velocity tracks the target velocity over the 10-second span.
      </p>
      <div className="dbg-metrics">
        <label>
          <span>P value (kP)</span>
          <input
            type="number"
            step="0.001"
            min="0"
            value={kp}
            onChange={e => setKp(Math.max(0, Number(e.target.value) || 0))}
          />
        </label>
        <label>
          <span>Target velocity (rad/s)</span>
          <input
            type="number"
            step="5"
            min="0"
            value={targetVelocity}
            onChange={e => setTargetVelocity(Math.max(0, Number(e.target.value) || 0))}
          />
        </label>
        <div className="dbg-actions">
          <button
            type="button"
            onClick={() => {
              setElapsed(0);
              setRunning(true);
            }}
          >
            {running ? "Restart 10s run" : "Run 10s"}
          </button>
          {running && (
            <button type="button" onClick={() => setRunning(false)}>
              Pause
            </button>
          )}
        </div>
      </div>
      <div className="dbg-plots">
        <Plot
          title="Proportional velocity response (10s span)"
          xLabel="Time (s)"
          yLabel="Velocity (rad/s)"
          series={[
            { label: "Target velocity", points: targetSeries.slice(0, visibleCount) },
            { label: "Current velocity", points: currentSeries.slice(0, visibleCount) },
          ]}
        />
      </div>
    </section>
  );
}
