import { t } from '../../i18n';

export type ThemePreviewScheme = 'light' | 'system' | 'dark';

/**
 * Artwork for the Appearance → Theme cards.
 *
 * The previous version was a raster PNG with the vendor wordmark baked into the
 * pixels, so scrubbing the brand from copy left it visible on screen. The mock
 * is markup instead: the wordmark comes from `brand.name`, and every surface
 * below is painted from the fixed palette tokens of the theme being previewed
 * (`light` / `dark`), never from the *active* theme — the card must not change
 * appearance when the user switches the theme it describes.
 */
function MockSurface() {
  return (
    <span className="settings-theme-mock__surface">
      <span className="settings-theme-mock__wordmark">{t('brand.name')}</span>
      <span className="settings-theme-mock__composer">
        <span className="settings-theme-mock__composer-line" />
        <span className="settings-theme-mock__composer-send" />
      </span>
      <span className="settings-theme-mock__chips">
        <span className="settings-theme-mock__chip" />
        <span className="settings-theme-mock__chip" />
        <span className="settings-theme-mock__chip" />
        <span className="settings-theme-mock__chip" />
      </span>
    </span>
  );
}

export function ThemePreview({ scheme }: { scheme: ThemePreviewScheme }) {
  if (scheme === 'system') {
    return (
      <span className="settings-theme-mock" data-scheme="light" aria-hidden>
        <MockSurface />
        <span className="settings-theme-mock__overlay" data-scheme="dark">
          <MockSurface />
        </span>
      </span>
    );
  }

  return (
    <span className="settings-theme-mock" data-scheme={scheme} aria-hidden>
      <MockSurface />
    </span>
  );
}
