import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { MessageActions } from '../../src/components/MessageChrome';
import { t } from '../../src/i18n';

/**
 * 084 / ADR 0006 §2: экспорт файла принадлежит ОТВЕТУ, поэтому кнопка стоит в
 * ленте под ответом, а не в панели артефакта (панель рисует объект, и «выгрузить
 * PDF» оттуда отдавал файл текста, которого пользователь не видит).
 */
describe('MessageActions export menu', () => {
  it('offers PDF and DOCX from the answer row', () => {
    const onExportPdf = vi.fn();
    const onExportDocx = vi.fn();
    render(
      <MessageActions onCopy={vi.fn()} onExportPdf={onExportPdf} onExportDocx={onExportDocx} />
    );

    // Меню закрыто до клика: пункты не должны существовать в DOM раньше времени.
    expect(screen.queryByRole('menuitem', { name: t('action.exportPdf') })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: t('action.download') }));
    fireEvent.click(screen.getByRole('menuitem', { name: t('action.exportPdf') }));
    expect(onExportPdf).toHaveBeenCalledTimes(1);
    expect(onExportDocx).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: t('action.download') }));
    fireEvent.click(screen.getByRole('menuitem', { name: t('action.exportDocx') }));
    expect(onExportDocx).toHaveBeenCalledTimes(1);
  });

  it('offers the spreadsheet format as a third item', () => {
    const onExportXlsx = vi.fn();
    render(<MessageActions onCopy={vi.fn()} onExportDocx={vi.fn()} onExportXlsx={onExportXlsx} />);

    fireEvent.click(screen.getByRole('button', { name: t('action.download') }));
    expect(screen.getByRole('menuitem', { name: t('action.exportDocx') })).toBeTruthy();
    fireEvent.click(screen.getByRole('menuitem', { name: t('action.exportXlsx') }));

    expect(onExportXlsx).toHaveBeenCalledTimes(1);
  });

  it('renders a single format when only one is wired', () => {
    render(<MessageActions onCopy={vi.fn()} onExportPdf={vi.fn()} />);

    fireEvent.click(screen.getByRole('button', { name: t('action.download') }));
    expect(screen.getByRole('menuitem', { name: t('action.exportPdf') })).toBeTruthy();
    expect(screen.queryByRole('menuitem', { name: t('action.exportDocx') })).toBeNull();
  });

  it('shows no export trigger when the answer cannot be exported', () => {
    render(<MessageActions onCopy={vi.fn()} />);

    expect(screen.queryByRole('button', { name: t('action.download') })).toBeNull();
  });
});
