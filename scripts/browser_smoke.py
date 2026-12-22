"""Headless visual and interaction smoke checks against a running server."""
import asyncio
import os
from pathlib import Path
from playwright.async_api import async_playwright,expect

BASE=os.getenv("UI_BASE_URL","http://127.0.0.1:8000")
OUT=Path("screenshots")
OUT.mkdir(exist_ok=True)

async def main():
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        page=await browser.new_page(viewport={"width":1366,"height":900})
        issues=[]
        page.on("pageerror",lambda err:issues.append(str(err)))
        await page.goto(BASE)
        await expect(page.get_by_role("button",name="Start ordering")).to_be_visible()
        await page.locator("#allergens").fill("peanuts")
        await page.get_by_role("button",name="Start ordering").click()
        await expect(page.locator("#authOverlay")).to_be_hidden()
        await page.get_by_role("button",name="Spicy under ₹300").click()
        await expect(page.locator("#confirmBlock")).to_be_visible(timeout=30000)
        await expect(page.locator("#cartItems")).not_to_contain_text("basket is empty")
        await expect(page.locator("#toolList")).to_contain_text("preview order")
        await page.screenshot(path=OUT/"desktop-preview.png",full_page=True)
        await page.get_by_role("button",name="Confirm order").click()
        await expect(page.locator("#tracking")).to_be_visible(timeout=30000)
        await expect(page.locator("#orderId")).to_contain_text("Order ")
        await expect(page.locator("#cartItems")).to_contain_text("basket is empty")
        await page.screenshot(path=OUT/"desktop-order.png",full_page=True)
        await page.get_by_role("button",name="Edit",exact=True).click()
        await expect(page.get_by_role("button",name="Save profile")).to_be_visible()
        await page.locator("#budget").fill("350")
        await page.get_by_role("button",name="Save profile").click()
        await expect(page.locator("#profileInfo")).to_contain_text("₹350")
        assert not issues,issues
        mobile=await browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
        await mobile.goto(BASE)
        await mobile.get_by_role("button",name="Start ordering").click()
        await expect(mobile.locator("#authOverlay")).to_be_hidden()
        assert await mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        await mobile.screenshot(path=OUT/"mobile.png",full_page=True)
        await browser.close()
        print("Desktop and mobile browser smoke checks passed")

if __name__=="__main__":
    asyncio.run(main())
