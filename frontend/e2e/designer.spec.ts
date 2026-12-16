import { expect, test, type Page } from "@playwright/test";

const BAD = /NaN|undefined|Infinity|\[object Object\]/;
async function noBad(page: Page) { expect(await page.locator("body").innerText()).not.toMatch(BAD); }
// Real users click the visible label; the radio itself is visually hidden.
const answer = (page: Page, text: string) => page.locator("label", { has: page.getByRole("radio", { name: text, exact: true }) }).click();

test("risk profiler: answers give a profile and a model portfolio with a risk check", async ({ page }) => {
  await page.goto("/portfolio/designer");
  await expect(page.getByRole("heading", { name: /Risk\s*Profiler/ })).toBeVisible();
  await expect(page.getByText("No portfolio designed yet")).toBeVisible();
  const submit = page.getByRole("button", { name: "Design my portfolio" });
  await expect(submit).toBeDisabled();
  for (const t of ["In 5 to 10 years", "Hold calmly", "Growth", "Over 6 months saved and a stable income", "Yes, and I held on"]) await answer(page, t);
  // an amount that is not a round step must still submit (a step attribute once blocked it silently)
  await page.getByLabel("Amount to invest (₹, optional)").fill("523456");
  await submit.click();
  // the API may be waking up: the wait must be visible, never a page that looks unchanged
  await expect(page.getByRole("button", { name: "Designing…" }).or(page.getByText("Suggested funds"))).toBeVisible();
  await expect(page).toHaveURL(/answers=3%2C3%2C3%2C3%2C3.*amount=523456/, { timeout: 25_000 });
  await expect(page.getByText("Suggested funds")).toBeVisible({ timeout: 25_000 });
  await expect(page.getByText("Model portfolio, not investment advice.")).toBeVisible();
  await expect(page.getByText("score 15 of 20")).toBeVisible();
  await expect(page.getByText(/Within the target range|Above the target range|Below the target range/)).toBeVisible();
  await expect(page.getByRole("row", { name: /Total/ })).toContainText("₹5,23,456");
  const rows = page.locator("table").filter({ hasText: "Building block" }).locator("tbody tr");
  expect(await rows.count()).toBeGreaterThanOrEqual(5);
  await noBad(page);
  // the result opens in the other portfolio tools
  const link = page.getByRole("link", { name: /Open in Portfolio Builder/ });
  await expect(link).toHaveAttribute("href", /\/portfolio\/builder\?p=\d+:/);
  await link.click();
  await expect(page.getByText("Where the risk comes from")).toBeVisible({ timeout: 25_000 });
});

test("risk profiler: a short horizon caps the profile and says why", async ({ page }) => {
  await page.goto("/portfolio/designer?answers=0,4,4,4,4");
  await expect(page.getByText(/It was lowered to Conservative/)).toBeVisible({ timeout: 25_000 });
  await expect(page.getByRole("row", { name: /Conservative/ }).first()).toContainText("Shown above");
});

test("risk profiler: each profile on the ladder can be used directly", async ({ page }) => {
  await page.goto("/portfolio/designer");
  await page.getByRole("row", { name: /Aggressive/ }).getByRole("link", { name: "Use this profile" }).click();
  await expect(page).toHaveURL(/profile=aggressive/, { timeout: 25_000 });
  await expect(page.getByText("chosen directly")).toBeVisible({ timeout: 25_000 });
  await expect(page.getByText("85 / 15")).toBeVisible();
});

test("builder empty state points to the risk profiler", async ({ page }) => {
  await page.goto("/portfolio/builder");
  await page.getByRole("link", { name: /Answer five questions in the Risk Profiler/ }).click();
  await expect(page).toHaveURL(/\/portfolio\/designer/);
});

for (const w of [375, 1280, 1920]) {
  test(`no horizontal overflow on the risk profiler at ${w}px`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: 900 });
    await page.goto("/portfolio/designer?profile=balanced&amount=100000");
    await expect(page.getByText("Suggested funds")).toBeVisible({ timeout: 25_000 });
    const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(over).toBeLessThanOrEqual(1);
  });
}
