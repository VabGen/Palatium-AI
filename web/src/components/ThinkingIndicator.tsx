import { useEffect, useRef, useState } from 'react';
import { MODE_DRAWS, resolvePreset, type OrbSize } from 'thinking-orbs';
import { t } from '../i18n';
import {
  type PendingOrbState,
  type PendingPhase,
  orbSpeedScale,
  readCssTimeMs,
} from '../lib/pendingOrb';
import { useAppTheme } from '../lib/theme';

const ORB_SIZE: OrbSize = 64;
/** Значение `--duration-fast`: подхватывается из CSS, это только fallback (jsdom). */
const FALLBACK_FADE_MS = 150;

/** Один слой canvas'а: режим и номер, чтобы отличить два слоя одного режима. */
interface OrbLayer {
  readonly id: number;
  readonly state: PendingOrbState;
}

/**
 * Один слой орба: своя RAF-петля, своя геометрия.
 *
 * «Отдельный слой на режим» — потому что у каждого пресета свои `speed` и
 * раскладка точек: кадр нового режима в той же точке времени ставит все точки в
 * другие места. Смена режима = новый слой проявляется поверх старого, старый
 * гаснет; интерполяцию `opacity` ведёт CSS (`transition`), а не JS-микс в canvas
 * — так переход идёт на GPU и переживает занятый main thread
 * (`.cursor/skills/animate` §3).
 */
function OrbLayerCanvas({
  state,
  active,
  dark,
}: {
  state: PendingOrbState;
  active: boolean;
  dark: boolean;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = Math.min(2, typeof devicePixelRatio !== 'undefined' ? devicePixelRatio : 1);
    canvas.width = Math.round(ORB_SIZE * dpr);
    canvas.height = Math.round(ORB_SIZE * dpr);

    const { mode, speed, opts } = resolvePreset(state, ORB_SIZE);
    const draw = MODE_DRAWS[mode];
    /**
     * Темп = пресетный `speed` × поправка режима.
     *
     * Время — абсолютное (`performance.now()`), а не «от монтирования»: слой,
     * пришедший на смену, продолжает общий ход времени, а не начинает с нуля.
     */
    const tempo = speed * orbSpeedScale(state);

    const paint = (nowMs: number) => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, ORB_SIZE, ORB_SIZE);
      draw(ctx, ORB_SIZE, (nowMs / 1000) * tempo, dark, opts);
    };

    let raf = 0;
    let running = false;

    const loop = () => {
      paint(performance.now());
      if (running) raf = requestAnimationFrame(loop);
    };

    const start = () => {
      if (running) return;
      running = true;
      raf = requestAnimationFrame(loop);
    };

    const stop = () => {
      running = false;
      cancelAnimationFrame(raf);
    };

    const onVis = () => {
      if (document.visibilityState === 'hidden') stop();
      else start();
    };

    document.addEventListener('visibilitychange', onVis);
    if (document.visibilityState !== 'hidden') start();
    else paint(0);

    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [state, dark]);

  return (
    <canvas
      ref={canvasRef}
      className={
        active
          ? 'thinking-indicator__orb-layer thinking-indicator__orb-layer--active'
          : 'thinking-indicator__orb-layer'
      }
      aria-hidden="true"
      width={ORB_SIZE}
      height={ORB_SIZE}
      style={{ width: ORB_SIZE, height: ORB_SIZE }}
    />
  );
}

/**
 * Орб фазы: стопка слоёв, активен последний.
 *
 * Уходящий слой живёт ровно `--duration-fast` после потери активности — столько
 * же, сколько длится его CSS-переход. Таймер, а не `transitionend`: событие не
 * придёт, если слой так и не сменил computed-opacity (например, при повторном
 * hop в том же кадре), а слой без таймера остался бы в DOM навсегда.
 *
 * EXCEPTION: prefers-reduced-motion (084) — подтверждено пользователем 2026-11-12.
 * Заморозка орба между hop читалась как зависание; статус уже в видимой подписи
 * `role="status"`, орб остаётся непрерывным сигналом прогресса. Сам кроссфейд —
 * `opacity`, то есть именно та часть движения, которую reduced motion сохраняет.
 */
function PendingOrbCanvas({ state }: { state: PendingOrbState }) {
  const anchorRef = useRef<HTMLSpanElement>(null);
  const theme = useAppTheme(anchorRef);
  const dark = theme === 'dark';
  const layerSeqRef = useRef(0);
  const [layers, setLayers] = useState<readonly OrbLayer[]>(() => [{ id: 0, state }]);

  const activeId = layers[layers.length - 1]?.id;

  useEffect(() => {
    setLayers(prev => {
      if (prev[prev.length - 1]?.state === state) return prev;
      layerSeqRef.current += 1;
      return [...prev, { id: layerSeqRef.current, state }];
    });
  }, [state]);

  useEffect(() => {
    if (activeId === undefined) return;
    // Длительность читается из токена в момент перехода, а не в рендере:
    // иначе `getComputedStyle` считается на каждый кадр подписи.
    const fadeMs = readCssTimeMs(
      anchorRef.current
        ? getComputedStyle(anchorRef.current).getPropertyValue('--duration-fast')
        : '',
      FALLBACK_FADE_MS
    );
    const timer = setTimeout(() => {
      setLayers(prev => (prev.length > 1 ? prev.filter(layer => layer.id === activeId) : prev));
    }, fadeMs);
    return () => clearTimeout(timer);
  }, [activeId]);

  return (
    <span className="thinking-indicator__orb" ref={anchorRef}>
      {layers.map(layer => (
        <OrbLayerCanvas
          key={layer.id}
          state={layer.state}
          active={layer.id === activeId}
          dark={dark}
        />
      ))}
    </span>
  );
}

/**
 * Индикатор работы агента: непрерывный орб текущей фазы + видимая подпись
 * шага графа (`hop` → `pendingPhaseForNode`).
 *
 * `lead` — детерминированная строка «что понял / что делаю», которую сервер
 * отдаёт до первого воркера (A5). Она точнее нейтрального «думаю» и живёт до
 * первого контентного кадра, поэтому вытесняет подпись фазы; орб при этом
 * продолжает меняться по `hop`. Ходы без `lead` (не-стриминг, карточки) видят
 * прежнюю подпись — это fallback, а не второй текстовый контракт.
 *
 * `theme` через `useAppTheme` (не `auto` библиотеки): Shadow DOM + `data-theme`.
 */
export function ThinkingIndicator({ phase, lead }: { phase: PendingPhase; lead?: string | null }) {
  const caption = lead?.trim();
  return (
    <span className="thinking-indicator">
      <PendingOrbCanvas state={phase.state} />
      {/*
        `aria-live` задан явно: лента — `aria-live="off"`, смена фазы обязана
        звучать. `key` — перезапуск fade подписи без рестарта орба.
      */}
      <span
        key={caption || phase.label}
        className="thinking-indicator__label"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        {caption || t(phase.label)}
      </span>
    </span>
  );
}
