import { spawn, spawnSync, type ChildProcess } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { expect, test, type Page } from '@playwright/test';

const repoRoot = path.resolve('..');
const apiOrigin = process.env.C12_API_BASE_URL ?? 'http://127.0.0.1:8001';
const apiPort = new URL(apiOrigin).port || '8001';
const python = process.env.C12_PYTHON ?? path.join(process.env.TEMP ?? tmpdir(), 'clinical-warrant-c12-venv', 'Scripts', 'python.exe');
const participantText = `C12 real HTTP interview ${Date.now()}`;

let tempRoot: string;
let databasePath: string;
let backend: ChildProcess | null = null;

async function waitForHealth() {
  const deadline = Date.now() + 30_000;
  let lastError = 'server did not start';
  while (Date.now() < deadline) {
    if (backend?.exitCode !== null && backend?.exitCode !== undefined) {
      throw new Error(`Mock HTTP server exited with code ${backend.exitCode}: ${lastError}`);
    }
    try {
      const response = await fetch(`${apiOrigin}/api/v1/health`);
      if (response.ok) return;
      lastError = `health status ${response.status}`;
    } catch (error) { lastError = String(error); }
    await delay(250);
  }
  throw new Error(`Timed out waiting for isolated mock HTTP server: ${lastError}`);
}

async function startBackend() {
  if (backend) throw new Error('C12 backend process is already running');
  backend = spawn(python, ['-m', 'clinical_warrant.interfaces.http', '--mode', 'mock', '--db', databasePath,
    '--host', '127.0.0.1', '--port', apiPort], {
    cwd: repoRoot,
    env: { ...process.env, PYTHONPATH: path.join(repoRoot, 'src') },
    stdio: 'ignore',
    windowsHide: true,
  });
  await waitForHealth();
}

function injectSummaryFailure(sessionId: string) {
  const script = [
    'import json, sqlite3, sys',
    'db, sid = sys.argv[1:]',
    'connection = sqlite3.connect(db)',
    'row = connection.execute("SELECT payload FROM sessions WHERE id=?", (sid,)).fetchone()',
    'assert row is not None, "fixture session not found"',
    'payload = json.loads(row[0])',
    'payload["summary_status"] = "failed"',
    'payload["summary"] = None',
    'payload["summary_error"] = "c12_fault_injected"',
    'connection.execute("UPDATE sessions SET payload=? WHERE id=?", (json.dumps(payload, ensure_ascii=False), sid))',
    'connection.commit()',
    'connection.close()',
  ].join('; ');
  const result = spawnSync(python, ['-c', script, databasePath, sessionId], { cwd: repoRoot, encoding: 'utf8', windowsHide: true });
  if (result.status !== 0) throw new Error(`Could not seed the isolated summary-failure fixture: ${result.stderr || result.error}`);
}

async function stopBackend() {
  const child = backend;
  if (!child) return;
  backend = null;
  if (child.exitCode === null && child.signalCode === null) {
    child.kill();
    await Promise.race([
      new Promise<void>((resolve) => child.once('exit', () => resolve())),
      delay(5_000).then(() => { throw new Error('Timed out stopping the C12-owned HTTP server process'); }),
    ]);
  }
}

async function createInterview(page: Page) {
  await page.goto('/case/new?mode=real');
  const anonymousId = `C12 browser ${Date.now()}`;
  await page.locator('.interview-form input').nth(0).fill(anonymousId);
  await page.locator('.interview-form input').nth(1).fill('not-provided');
  const createResponse = page.waitForResponse((response) => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
  await page.locator('.interview-form button.button-primary').click();
  expect((await createResponse).status()).toBe(201);
  await expect(page).toHaveURL(/\/interview\/[0-9a-f-]+(?:\?mode=real)?$/i);
  await expect(page.locator('.interview-toolbar h2')).toHaveText(anonymousId);
  return { sessionId: new URL(page.url()).pathname.split('/').pop()! };
}

async function finishInterview(page: Page) {
  await page.locator('.finish-button').click();
  await expect(page.locator('.finish-result h3')).toBeVisible();
  await page.locator('.finish-result a').click();
  await expect(page.locator('.handoff-page')).toBeVisible();
}

test.describe('Real HTTP and SQLite acceptance (isolated mock engine)', () => {
  test.beforeAll(async () => {
    tempRoot = await mkdtemp(path.join(tmpdir(), 'clinical-warrant-c12-real-http-'));
    databasePath = path.join(tempRoot, 'interview.sqlite3');
    await startBackend();
  });

  test.afterAll(async () => {
    await stopBackend();
    if (tempRoot) await rm(tempRoot, { recursive: true, force: true });
  });

  test('create, send, restart, finish, locate a source, save review, export, and reload', async ({ page }, testInfo) => {
    const { sessionId } = await createInterview(page);
    await page.locator('#message-input').fill(participantText);
    const sendResponse = page.waitForResponse((response) => response.url().endsWith(`/api/v1/sessions/${sessionId}/messages`) && response.request().method() === 'POST');
    await page.locator('.composer button.button-primary').click();
    expect((await sendResponse).ok()).toBeTruthy();
    await expect(page.locator('.from-patient .message-bubble').filter({ hasText: participantText })).toHaveCount(1);
    await expect(page.locator('.from-assistant .message-bubble')).toHaveCount(2);

    // Stop and relaunch only this test's server; both boots use the same unique temporary SQLite database.
    await stopBackend();
    await startBackend();
    await page.reload();
    await expect(page.locator('.from-patient .message-bubble').filter({ hasText: participantText })).toHaveCount(1);
    await expect(page.locator('.from-assistant .message-bubble')).toHaveCount(2);

    await finishInterview(page);
    const handoff = await page.evaluate(async (id) => (await fetch(`/api/v1/sessions/${id}/handoff`)).json(), sessionId);
    expect(handoff.session.session_id).toBe(sessionId);
    expect(handoff.summary.summary_id).toBeTruthy();
    const exactSource = handoff.summary.claims.flatMap((claim: { source_refs: Array<{ kind: string; source_id: string; quote: string }> }) => claim.source_refs)
      .find((source: { kind: string; source_id: string; quote: string }) => source.kind === 'dialogue' && source.quote === participantText);
    expect(exactSource, 'HTTP summary should carry the submitted turn as an exact source').toBeTruthy();
    const sourceButton = page.locator('.handoff-source-button').filter({ hasText: participantText }).first();
    await expect(sourceButton).toBeVisible();
    await sourceButton.click();
    const target = page.locator('.handoff-message.is-source-target');
    await expect(target).toHaveCount(1);
    await expect(target.locator('mark')).toHaveText(participantText);

    const reviewText = `C12 human review ${Date.now()}`;
    await page.locator('.handoff-review .handoff-field textarea').nth(2).fill(reviewText);
    await page.locator('.handoff-review button.handoff-button-primary').click();
    await expect(page.locator('.handoff-switcher button').nth(1)).toBeVisible();
    await page.locator('.handoff-switcher button').nth(1).click();
    await expect(page.locator('.handoff-revised-view')).toContainText(reviewText);
    const pageText = await page.locator('body').innerText();
    expect(pageText).not.toMatch(/\bundefined\b|\bNaN\b|network_error/i);
    await page.screenshot({ path: testInfo.outputPath('c12-handoff-desktop.png'), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    const mobileWidth = await page.evaluate(() => ({ viewport: window.innerWidth, document: document.documentElement.scrollWidth }));
    expect(mobileWidth.document).toBeLessThanOrEqual(mobileWidth.viewport);
    await page.screenshot({ path: testInfo.outputPath('c12-handoff-mobile.png'), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.locator('.handoff-switcher button').first().click();
    await expect(page.locator('.handoff-revised-view')).toHaveCount(0);

    const downloadPromise = page.waitForEvent('download');
    await page.locator('.handoff-overview button').click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe(`handoff-${sessionId}.json`);
    const exportPath = testInfo.outputPath('real-http-handoff.json');
    await download.saveAs(exportPath);
    const exported = JSON.parse(await readFile(exportPath, 'utf8'));
    expect(exported.session.session_id).toBe(sessionId);
    expect(exported.reviews.some((review: { text: string }) => review.text.includes(reviewText))).toBeTruthy();

    await page.reload();
    await page.locator('.handoff-switcher button').nth(1).click();
    await expect(page.locator('.handoff-revised-view')).toContainText(reviewText);
  });

  test('fault-injected summary failure still permits an HTTP-backed human note with no AI summary', async ({ page }) => {
    const { sessionId } = await createInterview(page);
    await finishInterview(page);
    injectSummaryFailure(sessionId);
    await page.reload();
    await expect(page.locator('.handoff-empty-summary')).toBeVisible();
    const note = `C12 no-summary note ${Date.now()}`;
    await page.locator('.handoff-review .handoff-field textarea').nth(2).fill(note);
    await page.locator('.handoff-review button.handoff-button-primary').click();
    await expect(page.locator('.handoff-switcher button').nth(1)).toBeVisible();
    const session = await page.evaluate(async (id) => (await fetch(`/api/v1/sessions/${id}`)).json(), sessionId);
    expect(session.summary).toBeNull();
    expect(session.reviews).toHaveLength(1);
    expect(session.reviews[0].based_on_summary).toBeNull();
    expect(session.reviews[0].text).toContain(note);
    await page.reload();
    await page.locator('.handoff-switcher button').nth(1).click();
    await expect(page.locator('.handoff-empty-summary')).toContainText(note);
  });

  test('a review committed before a lost response retries with the same request and creates one version', async ({ page }) => {
    const { sessionId } = await createInterview(page);
    await finishInterview(page);
    const note = `C12 lost-response review ${Date.now()}`;
    const submittedBodies: unknown[] = [];
    await page.route(`**/api/v1/sessions/${sessionId}/reviews`, async (route) => {
      submittedBodies.push(route.request().postDataJSON());
      const actual = await route.fetch();
      expect(actual.status()).toBe(201);
      if (submittedBodies.length === 1) {
        // The real HTTP request has committed; only its first response is dropped to simulate a connection loss.
        await route.abort('failed');
      } else {
        await route.fulfill({ response: actual });
      }
    });

    await page.locator('.handoff-review .handoff-field textarea').nth(2).fill(note);
    await page.locator('.handoff-review button.handoff-button-primary').click();
    await expect(page.locator('.handoff-alert button')).toBeVisible();
    const committed = await page.evaluate(async (id) => (await fetch(`/api/v1/sessions/${id}`)).json(), sessionId);
    expect(committed.reviews).toHaveLength(1);
    expect(committed.reviews[0].text).toContain(note);

    await page.locator('.handoff-alert button').click();
    await expect(page.locator('.handoff-switcher button').nth(1)).toBeVisible();
    expect(submittedBodies).toHaveLength(2);
    expect(submittedBodies[1]).toEqual(submittedBodies[0]);
    const finalState = await page.evaluate(async (id) => (await fetch(`/api/v1/sessions/${id}`)).json(), sessionId);
    expect(finalState.reviews).toHaveLength(1);
    expect(finalState.reviews[0].text).toContain(note);
  });

  test('revision conflict preserves the unsaved draft until explicit reload', async ({ page, request }) => {
    const { sessionId } = await createInterview(page);
    await finishInterview(page);
    const current = await page.evaluate(async (id) => (await fetch(`/api/v1/sessions/${id}`)).json(), sessionId);
    const competingText = `C12 competing review ${Date.now()}`;
    const competingReview = await request.post(`${apiOrigin}/api/v1/sessions/${sessionId}/reviews`, { data: {
      client_request_id: `c12-competing-${Date.now()}`, expected_revision: current.revision,
      session_revision: current.revision, based_on_summary: current.summary.summary_id, text: competingText,
    } });
    expect(competingReview.status()).toBe(201);

    const rawConflict = await request.post(`${apiOrigin}/api/v1/sessions/${sessionId}/reviews`, { data: {
      client_request_id: `c12-diagnostic-${Date.now()}`, expected_revision: current.revision,
      session_revision: current.revision, based_on_summary: current.summary.summary_id, text: 'diagnostic stale review',
    } });
    const rawConflictBody = await rawConflict.json();
    console.log('Raw stale HTTP review response', rawConflict.status(), JSON.stringify(rawConflictBody));
    expect(rawConflict.status()).toBe(409);
    expect(rawConflictBody.error.code).toBe('revision_conflict');

    const draft = `C12 stale draft ${Date.now()}`;
    await page.locator('.handoff-review .handoff-field textarea').nth(2).fill(draft);
    await page.locator('.handoff-review button.handoff-button-primary').click();
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.locator('.handoff-review .handoff-field textarea').nth(2)).toHaveValue(draft);
    await page.locator('.handoff-alert button').click();
    await expect(page.getByRole('alert')).toHaveCount(0);
    const refreshed = await page.evaluate(async (id) => (await fetch(`/api/v1/sessions/${id}`)).json(), sessionId);
    expect(refreshed.reviews).toHaveLength(1);
    expect(refreshed.reviews[0].text).toContain(competingText);
    expect(refreshed.reviews[0].text).not.toContain(draft);
  });
});
