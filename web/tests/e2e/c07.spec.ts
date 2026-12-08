import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';

const storageKey = 'clinical-warrant.mock.v1';
const mockReply = '已收到，感謝補充。此為操作展示回覆。';

async function resetMock(page: Page) {
  await page.goto('/case?mode=mock');
  await page.evaluate((key) => localStorage.removeItem(key), storageKey);
  await page.reload();
}

async function createInterview(page: Page, anonymousId: string) {
  await page.goto('/case/new?mode=mock');
  await page.getByLabel('匿名識別碼').fill(anonymousId);
  await page.getByRole('button', { name: '建立並開始' }).click();
  await expect(page).toHaveURL(/\/interview\//);
  await expect(page.getByRole('textbox', { name: '輸入訊息' })).toBeVisible();
}

async function setMockMode(page: Page, mode: 'normal' | 'failed' | 'interrupted') {
  await page.evaluate(({ key, nextMode }) => {
    const stored = localStorage.getItem(key);
    if (!stored) throw new Error('mock state has not been initialized');
    const state = JSON.parse(stored);
    state.mode = nextMode;
    localStorage.setItem(key, JSON.stringify(state));
  }, { key: storageKey, nextMode: mode });
}

test.beforeEach(async ({ page }) => {
  await resetMock(page);
});

test('duplicate create and submit events do not create duplicate sessions or patient turns', async ({ page }) => {
  const anonymousId = `E2E duplicate ${Date.now()}`;
  await page.goto('/case/new?mode=mock');
  await page.getByLabel('匿名識別碼').fill(anonymousId);
  await page.locator('.interview-form').evaluate((form) => {
    for (let i = 0; i < 2; i += 1) form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  });
  await expect(page).toHaveURL(/\/interview\//);
  await page.getByRole('textbox', { name: '輸入訊息' }).fill('同一則訊息只送出一次');
  await page.locator('.composer').evaluate((form) => {
    for (let i = 0; i < 2; i += 1) form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  });
  await expect(page.locator('.from-patient .message-bubble').filter({ hasText: '同一則訊息只送出一次' })).toHaveCount(1);
  await expect(page.locator('.from-assistant .message-bubble').filter({ hasText: mockReply })).toHaveCount(1, { timeout: 5_000 });
  await page.goto('/case?mode=mock');
  await expect(page.getByRole('link').filter({ hasText: anonymousId })).toHaveCount(1);
});

test('reload recovers an in-flight turn and retry reuses its patient turn', async ({ page }) => {
  await createInterview(page, `E2E reload ${Date.now()}`);
  await page.getByRole('textbox', { name: '輸入訊息' }).fill('刷新後沿用原訊息');
  await page.getByRole('button', { name: '送出', exact: true }).click();
  await expect(page.getByText('正在處理這則訊息。')).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: '使用原訊息重試' })).toBeVisible({ timeout: 5_000 });
  const patientTurn = page.locator('.from-patient .message-bubble').filter({ hasText: '刷新後沿用原訊息' });
  const originalTurnId = await page.evaluate(({ key, text }) => {
    const state = JSON.parse(localStorage.getItem(key) ?? '{}');
    const sessionId = location.pathname.split('/').pop();
    return state.sessions.find((item: { session_id: string }) => item.session_id === sessionId)?.messages.find((item: { role: string; text: string }) => item.role === 'patient' && item.text === text)?.turn_id ?? null;
  }, { key: storageKey, text: '刷新後沿用原訊息' });
  expect(originalTurnId).toBeTruthy();
  await page.getByRole('button', { name: '使用原訊息重試' }).click();
  await expect(page.locator('.from-assistant .message-bubble').filter({ hasText: mockReply })).toHaveCount(1, { timeout: 5_000 });
  await expect(patientTurn).toHaveCount(1);
  const retriedTurnId = await page.evaluate(({ key, text }) => {
    const state = JSON.parse(localStorage.getItem(key) ?? '{}');
    const sessionId = location.pathname.split('/').pop();
    return state.sessions.find((item: { session_id: string }) => item.session_id === sessionId)?.messages.find((item: { role: string; text: string }) => item.role === 'patient' && item.text === text)?.turn_id ?? null;
  }, { key: storageKey, text: '刷新後沿用原訊息' });
  expect(retriedTurnId).toBe(originalTurnId);
  await page.reload();
  await expect(page.locator('.from-patient .message-bubble').filter({ hasText: '刷新後沿用原訊息' })).toHaveCount(1);
});

test('finish during processing stops the pending assistant follow-up', async ({ page }) => {
  await createInterview(page, `E2E finish ${Date.now()}`);
  await page.getByRole('textbox', { name: '輸入訊息' }).fill('處理中要求結束');
  await page.getByRole('button', { name: '送出', exact: true }).click();
  await expect(page.getByText('正在處理這則訊息。')).toBeVisible();
  await page.getByRole('button', { name: '結束並停止後續提問' }).click();
  await expect(page.getByRole('status').getByText('已收到結束要求；目前訊息完成後會停止後續提問。')).toBeVisible();
  await expect(page.getByRole('heading', { name: '訪談已結束' })).toBeVisible({ timeout: 7_000 });
  await expect(page.locator('.from-assistant .message-bubble').filter({ hasText: mockReply })).toHaveCount(0);
  await expect(page.getByText('處理中要求結束', { exact: true })).toHaveCount(1);
});

test('failed operation remains retryable and completes without duplicating the patient turn', async ({ page }) => {
  await createInterview(page, `E2E failed ${Date.now()}`);
  await setMockMode(page, 'failed');
  await page.getByRole('textbox', { name: '輸入訊息' }).fill('模型失敗後重試原文');
  await page.getByRole('button', { name: '送出', exact: true }).click();
  await expect(page.getByText('處理失敗', { exact: true })).toBeVisible({ timeout: 5_000 });
  await expect(page.getByRole('button', { name: '使用原訊息重試' })).toBeVisible();
  await setMockMode(page, 'normal');
  await page.getByRole('button', { name: '使用原訊息重試' }).click();
  await expect(page.locator('.from-assistant .message-bubble').filter({ hasText: mockReply })).toHaveCount(1, { timeout: 5_000 });
  await expect(page.locator('.from-patient .message-bubble').filter({ hasText: '模型失敗後重試原文' })).toHaveCount(1);
});

test('interrupted operation is recovered from persisted state and can be retried', async ({ page }) => {
  await createInterview(page, `E2E interrupted ${Date.now()}`);
  await setMockMode(page, 'interrupted');
  await page.getByRole('textbox', { name: '輸入訊息' }).fill('中斷後仍可重試');
  await page.getByRole('button', { name: '送出', exact: true }).click();
  await expect(page.getByText('處理中斷', { exact: true })).toBeVisible({ timeout: 5_000 });
  await expect(page.getByRole('button', { name: '使用原訊息重試' })).toBeVisible();
  await setMockMode(page, 'normal');
  await page.getByRole('button', { name: '使用原訊息重試' }).click();
  await expect(page.locator('.from-assistant .message-bubble').filter({ hasText: mockReply })).toHaveCount(1, { timeout: 5_000 });
  await expect(page.locator('.from-patient .message-bubble').filter({ hasText: '中斷後仍可重試' })).toHaveCount(1);
});

test('captures desktop and mobile interview screenshots without exposing research controls', async ({ page }) => {
  await createInterview(page, `E2E screenshot ${Date.now()}`);
  const screenshotDir = path.resolve('docs/screenshots');
  await mkdir(screenshotDir, { recursive: true });
  await expect(page.getByRole('textbox', { name: '輸入訊息' })).toBeVisible();
  await expect(page.getByText(/system prompt|模型設定|研究控制/i)).toHaveCount(0);
  await page.screenshot({ path: path.join(screenshotDir, 'c07-interview-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(screenshotDir, 'c07-interview-mobile.png'), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto('/staff/sessions/session-review-demo');
  await expect(page.locator('.handoff-page')).toBeVisible();
  await page.screenshot({ path: path.join(screenshotDir, 'c08-handoff-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(screenshotDir, 'c08-handoff-mobile.png'), fullPage: true });
});
