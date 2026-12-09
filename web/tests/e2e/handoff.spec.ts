import { expect, test } from '@playwright/test';

const resetMock = async (page: import('@playwright/test').Page) => {
  await page.addInitScript(() => {
    if (sessionStorage.getItem('handoff-test-initialized')) return;
    localStorage.removeItem('clinical-warrant.mock.v1');
    sessionStorage.setItem('handoff-test-initialized', 'true');
  });
};

test.describe('C08 個管師交接審閱', () => {
  test.beforeEach(async ({ page }) => {
    await resetMock(page);
    await page.goto('/staff/sessions/session-review-demo');
    await expect(page.getByRole('heading', { name: 'AI 原始摘要' })).toBeVisible();
  });

  test('依明確事件分組，六種狀態與無法精確定位的來源均清楚呈現', async ({ page }) => {
    await expect(page.getByRole('heading', { name: '範例事件一' })).toBeVisible();
    await expect(page.getByRole('heading', { name: '範例事件二' })).toBeVisible();
    for (const label of ['已取得', '尚未取得', '不知道／不記得', '不願回答', '不適用', '待釐清／有矛盾']) {
      await expect(page.getByText(label, { exact: true }).first()).toBeVisible();
    }
    await expect(page.getByText(/無法精確定位：找不到回合/)).toBeVisible();
    await expect(page.getByRole('button', { name: /定位原句.*missing-turn/ })).toHaveCount(0);
    await expect(page.locator('.handoff-kind-group').getByRole('heading', { name: '衛教範圍與限制' }).first()).toBeVisible();
  });

  test('只定位 turn_id 與原文片段相符的對話，並提供完整逐字稿', async ({ page }) => {
    const source = page.locator('.handoff-source-button').filter({ hasText: '您好，這是介面操作用的虛構範例。' }).first();
    await expect(source).toBeVisible();
    await source.focus();
    await expect(source).toBeFocused();
    await source.press('Enter');
    const target = page.locator('.handoff-message').filter({ has: page.getByText('您好，這是介面操作用的虛構範例。請依您的步調開始說明。') });
    await expect(target).toHaveClass(/is-source-target/);
    await expect(target.locator('mark')).toHaveText('您好，這是介面操作用的虛構範例。');
    await expect(page.getByRole('heading', { name: '完整對話' })).toBeVisible();
    await expect(page.locator('.handoff-message')).toHaveCount(1);
  });

  test('兩端事件標記不一致時不建立錯誤定位；衛教只連到安全 HTTP(S) URL', async ({ page }) => {
    await page.evaluate(() => {
      const key = 'clinical-warrant.mock.v1';
      const state = JSON.parse(localStorage.getItem(key) ?? '{}');
      const session = state.sessions.find((item: { session_id: string }) => item.session_id === 'session-review-demo');
      const known = session.summary.claims.find((claim: { claim_id: string }) => claim.claim_id === 'claim-known');
      known.source_refs[0].event_id = 'event-demo-2';
      session.summary.claims.push({
        claim_id: 'claim-education-test', event_id: 'event-demo-1', kind: 'education', label: '衛教來源測試', value: null, status: 'known',
        source_refs: [{ kind: 'education', reference_id: 'ref-1', title: '示例衛教來源', version: '1.2', url: 'https://example.org/guide', passage: '一般展示文字' }],
      });
      session.summary.claims.push({
        claim_id: 'claim-unsafe-link-test', event_id: 'event-demo-1', kind: 'education', label: '不安全連結測試', value: null, status: 'known',
        source_refs: [{ kind: 'education', reference_id: 'ref-2', title: '不安全來源', version: '1', url: 'javascript:alert(1)', passage: '' }],
      });
      localStorage.setItem(key, JSON.stringify(state));
    });
    await page.reload();
    await expect(page.getByText(/來源事件與主張所屬事件不同/)).toBeVisible();
    await expect(page.locator('.handoff-source-error .handoff-source-button')).toHaveCount(0);
    const safeLink = page.getByRole('link', { name: '示例衛教來源' });
    await expect(safeLink).toHaveAttribute('href', 'https://example.org/guide');
    await expect(safeLink).toHaveAttribute('rel', 'noopener noreferrer');
    await expect(page.getByText('不安全來源', { exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: '不安全來源' })).toHaveCount(0);
  });

  test('人工修訂、註記與追蹤事項另存版本，AI 原稿維持可切換查看', async ({ page }) => {
    await page.getByLabel('人工修訂摘要').fill('人工整理版本 A');
    await page.getByLabel('新增追蹤事項').fill('人工新增追蹤項目');
    await page.getByLabel('人工註記').fill('交班時再次確認來源。');
    await page.getByRole('button', { name: '另存人工版本' }).click();
    await expect(page.getByRole('status')).toContainText('人工審閱已另存為新版本');
    await expect(page.getByRole('button', { name: '人工版本 1' })).toBeVisible();
    await expect(page.locator('.handoff-revised-view p').first()).toHaveText('人工整理版本 A');

    await page.getByRole('button', { name: 'AI 原稿' }).click();
    await expect(page.getByText('純介面示例')).toBeVisible();
    await expect(page.locator('.handoff-revised-view')).toHaveCount(0);
    await page.getByRole('button', { name: '人工版本 1' }).click();
    await expect(page.getByLabel('人工修訂摘要')).toHaveValue('人工整理版本 A');
    await expect(page.getByLabel('人工註記')).toHaveValue('交班時再次確認來源。');
    await expect(page.getByLabel('人工新增追蹤項目')).toBeChecked();
  });

  test('摘要未產生時仍可保存綁定 session revision 的人工註記', async ({ page }) => {
    await page.goto('/staff/sessions/session-summary-failed');
    await expect(page.getByText('無 AI 摘要的人工註記')).toBeVisible();
    await page.getByLabel('人工註記').fill('保留原文供後續接手。');
    await page.getByRole('button', { name: '另存人工版本' }).click();
    await expect(page.getByRole('status')).toContainText('無 AI 摘要的人工註記已綁定目前訪談版本');
    const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('clinical-warrant.mock.v1') ?? '{}'));
    const review = saved.sessions.find((item: { session_id: string }) => item.session_id === 'session-summary-failed').reviews[0];
    expect(review.based_on_summary).toBeNull();
    expect(review.note).toBe('保留原文供後續接手。');
    expect(review.session_revision).toBe(3);
  });

  test('版本衝突時保留草稿，明確重新載入後仍不會靜默覆蓋', async ({ page }) => {
    await page.getByLabel('人工註記').fill('請保留此衝突草稿。');
    await page.evaluate(() => {
      const key = 'clinical-warrant.mock.v1';
      const state = JSON.parse(localStorage.getItem(key) ?? '{}');
      const session = state.sessions.find((item: { session_id: string }) => item.session_id === 'session-review-demo');
      session.revision += 1;
      localStorage.setItem(key, JSON.stringify(state));
    });
    await page.getByRole('button', { name: '另存人工版本' }).click();
    await expect(page.getByRole('alert')).toContainText('資料版本已有更新');
    await expect(page.getByLabel('人工註記')).toHaveValue('請保留此衝突草稿。');
    await page.getByRole('button', { name: '重新載入最新資料' }).click();
    await expect(page.getByLabel('人工註記')).toHaveValue('請保留此衝突草稿。');
    await expect(page.getByRole('status')).toContainText('原草稿仍保留');
  });

  test('匯出提供 JSON 檔案', async ({ page }) => {
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: '匯出 JSON' }).click();
    expect((await download).suggestedFilename()).toBe('handoff-session-review-demo.json');
  });
});
