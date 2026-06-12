const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  
  page.on('console', msg => console.log('BROWSER_LOG:', msg.text()));
  page.on('pageerror', err => console.log('BROWSER_ERROR:', err.message));
  page.on('requestfailed', request => console.log('BROWSER_NETWORK_FAILED:', request.url(), request.failure().errorText));
  
  await page.goto('http://localhost:3000');
  console.log("Page loaded.");
  
  await page.fill('input[placeholder="Enter your research topic..."]', 'quantum computing');
  console.log("Filled input.");
  
  await page.click('button:has-text("Research")');
  console.log("Clicked research button. Waiting 5s for logs...");
  
  await page.waitForTimeout(5000);
  
  await browser.close();
})();
