import { test, expect } from '@playwright/test';

test('Research OS - UI Loads and Pipeline Starts', async ({ page }) => {
  test.setTimeout(120000);
  
  await page.goto('http://localhost:3000');
  
  await page.waitForSelector('input[placeholder="Ask a complex question..."]', { timeout: 10000 });
  
  await expect(page.locator('text=Research Anything')).toBeVisible();
  
  const query = 'What is the impact of AI on software engineering?';
  await page.fill('input[placeholder="Ask a complex question..."]', query);
  
  await page.press('input[placeholder="Ask a complex question..."]', 'Enter');
  
  // Wait for pipeline to start - check for any status change
  await page.waitForFunction(() => {
    const statusElement = document.querySelector('[class*="bg-red-950"]');
    return statusElement && (statusElement.textContent?.includes('Initializing') || statusElement.textContent?.includes('Running') || statusElement.textContent?.includes('Complete'));
  }, { timeout: 60000 });
  
  // Verify elapsed time element exists
  await page.waitForSelector('[data-testid="elapsed-time"]', { timeout: 30000 });
  
  console.log('Basic UI flow and pipeline start verified!');
});

test('Research OS - No False USER_ABORT on Slow Calls', async ({ page }) => {
  test.setTimeout(300000);
  
  await page.goto('http://localhost:3000');
  
  await page.waitForSelector('input[placeholder="Ask a complex question..."]', { timeout: 10000 });
  
  const query = 'What is the impact of AI on software engineering?';
  await page.fill('input[placeholder="Ask a complex question..."]', query);
  
  await page.press('input[placeholder="Ask a complex question..."]', 'Enter');
  
  // Wait for pipeline to start (any status change from IDLE)
  await page.waitForFunction(() => {
    const statusElement = document.querySelector('[class*="bg-red-950"]');
    return statusElement && (statusElement.textContent?.includes('Initializing') || statusElement.textContent?.includes('Running') || statusElement.textContent?.includes('Complete'));
  }, { timeout: 60000 });
  
  // Wait long enough to catch any false USER_ABORT during slow provider calls
  await page.waitForTimeout(120000);
  
  const errorVisible = await page.locator('text=USER_ABORT').isVisible();
  expect(errorVisible).toBe(false);
  
  const abortVisible = await page.locator('text=Research cancelled by user').isVisible();
  expect(abortVisible).toBe(false);
  
  console.log('No false USER_ABORT during slow operation!');
});
