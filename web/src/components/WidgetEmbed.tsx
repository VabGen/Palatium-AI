import { TokenIcon } from '../icons/TokenIcon';
import { t } from '../i18n';
import type { WidgetBlock } from '../types/contentDocument';

type WidgetSurface = 'inline' | 'pane';

type WidgetEmbedProps = {
  block: WidgetBlock;
  /**
   * `inline` — карточка-указатель внутри ответа (ссылка на объект, `ref_id`
   * остаётся видимой); `pane` — сам объект в правой панели: Kimi Work открывает
   * созданный объект, а не повторяет карточку из ленты, поэтому подпись-адрес
   * (`ref_id`) там лишняя, а заголовок и CTA — крупнее (ADR 0006 §2).
   */
  surface?: WidgetSurface;
};

function safeHttpHref(href: string): string | null {
  try {
    const parsed = new URL(href);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return href;
  } catch {
    // Unparseable href is unsafe by definition — same rejection as an unsupported scheme.
    return null;
  }
  return null;
}

export function WidgetEmbed({ block, surface = 'inline' }: WidgetEmbedProps) {
  const label = block.title ?? block.ref_id;
  const ctaHref = block.href?.trim() ? safeHttpHref(block.href.trim()) : null;
  const pane = surface === 'pane';

  return (
    <div className={`widget-embed kind-generic${pane ? ' widget-embed--pane' : ''}`}>
      <div className="widget-icon">
        <TokenIcon token="link" size={pane ? 28 : 22} />
      </div>
      <div className="widget-body">
        <p className="widget-kind">{block.kind}</p>
        <strong>{label}</strong>
        {pane ? null : <p className="widget-ref">{block.ref_id}</p>}
      </div>
      {ctaHref && (
        <a
          className="widget-cta"
          href={ctaHref}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={
            block.title ? t('widget.openNamed', { title: block.title }) : t('widget.open')
          }
        >
          {t('widget.open')}
        </a>
      )}
    </div>
  );
}
