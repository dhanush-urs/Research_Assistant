import { test, expect } from '@playwright/test';

const BASE_URL = process.env.FRONTEND_URL || 'http://127.0.0.1:3000';

test('Research OS - UI Loads, Provider Health, Tabs & Cancel', async ({ page }) => {
  test.setTimeout(120000);

  await page.goto(BASE_URL);
  await page.waitForSelector('input[placeholder="Ask a complex question..."]', { timeout: 15000 });
  await expect(page.locator('text=Research Anything.')).toBeVisible();

  // Check backend health proxy returns real status
  const provResp = await page.request.get(`${BASE_URL}/api/providers`);
  expect(provResp.ok()).toBe(true);
  const provData = await provResp.json();
  expect(['healthy', 'degraded', 'unconfigured']).toContain(provData.overall);

  // Start a research query
  const query = 'Compare transformer architectures and state-space models';
  await page.fill('input[placeholder="Ask a complex question..."]', query);
  await page.press('input[placeholder="Ask a complex question..."]', 'Enter');

  // Workspace should appear with status, live metrics, Stop button, and all 5 tabs
  await expect(page.locator('text=Execution Status')).toBeVisible({ timeout: 20000 });
  await expect(page.locator('text=Live Metrics')).toBeVisible();
  await expect(page.locator('[data-testid="elapsed-time"]')).toBeVisible({ timeout: 20000 });

  await expect(page.getByRole('tab', { name: 'Final Report' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Sources Explorer' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Analysis Findings' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Evidence Graph' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Follow-up Chat' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Hypotheses' })).toBeVisible();

  // Confirm Session History drawer opens and searches cleanly
  await page.getByTestId('open-history-btn').click();
  await expect(page.getByText('Session History')).toBeVisible();
  await expect(page.getByTestId('session-search-input')).toBeVisible();
  await page.keyboard.press('Escape');

  // Confirm Evidence Graph empty state renders cleanly before graph construction
  await page.getByRole('tab', { name: 'Evidence Graph' }).click();
  await expect(page.getByText('No evidence graph nodes available yet')).toBeVisible();

  // Confirm status stays Running (NOT falsely Complete!) while Planner is running
  await expect(page.locator('header').getByText('Running', { exact: true })).toBeVisible({ timeout: 10000 });
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible();

  // Click into new tabs before completion to confirm ONLY the active tab panel is visible
  await page.getByRole('tab', { name: 'Follow-up Chat' }).click();
  await expect(page.getByText('ask evidence-grounded follow-up questions')).toBeVisible();
  await expect(page.getByText('generate proposed follow-up hypotheses')).not.toBeVisible();

  await page.getByRole('tab', { name: 'Hypotheses' }).click();
  await expect(page.getByText('generate proposed follow-up hypotheses')).toBeVisible();
  await expect(page.getByText('ask evidence-grounded follow-up questions')).not.toBeVisible();

  // Test explicit Stop / Cancel flow
  await page.getByRole('button', { name: 'Stop' }).click();
  await expect(page.locator('header').getByText('Cancelled', { exact: true })).toBeVisible({ timeout: 15000 });
});

test('Research OS - No False USER_ABORT on Slow Calls', async ({ page }) => {
  test.setTimeout(180000);

  await page.goto(BASE_URL);
  await page.waitForSelector('input[placeholder="Ask a complex question..."]', { timeout: 15000 });

  await page.fill('input[placeholder="Ask a complex question..."]', 'What is the impact of AI on software engineering?');
  await page.press('input[placeholder="Ask a complex question..."]', 'Enter');

  await expect(page.locator('text=Execution Status')).toBeVisible({ timeout: 20000 });

  // Wait 65s across multiple 15s SSE heartbeats and confirm no false USER_ABORT occurs
  await page.waitForTimeout(65000);

  await expect(page.locator('text=USER_ABORT')).not.toBeVisible();
  await expect(page.locator('text=Research cancelled by user')).not.toBeVisible();

  // Stop cleanly so backend doesn't waste provider quota
  const stopBtn = page.getByRole('button', { name: 'Stop' });
  if (await stopBtn.isVisible()) {
    await stopBtn.click();
  }
});
