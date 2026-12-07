import type { HostStatus } from '../runtime/store';

/**
 * Известен ли актор, под которым можно писать в СЭД.
 *
 * `pending` — окно рукопожатия (host ещё не ответил, до 500 мс): актор **неизвестен**,
 * а `mode` в этот момент всё ещё `standalone`. Ход или файл, отправленный в это окно,
 * уходит под сгенерированный `user-…`: в lab это dev-mint и осиротевшие строки,
 * в production-сборке минтить некому и запрос падает `error.embedRequiresHost`, хотя
 * host вот-вот ответит. Оба исхода — не тот актор, которому принадлежит диалог.
 *
 * Поэтому до `connected`/`standalone` виджет не начинает запись; после `standalone`
 * автономная сессия — осознанный режим с собственным (пусть и эфемерным) актором.
 */
export function isActorReady(hostStatus: HostStatus): boolean {
  return hostStatus !== 'pending';
}
