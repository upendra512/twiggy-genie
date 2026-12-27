"""Headless visual and interaction smoke checks against a running server."""
import asyncio
import os
import re
from pathlib import Path
from playwright.async_api import async_playwright,expect

BASE=os.getenv("UI_BASE_URL","http://127.0.0.1:8000")
OUT=Path("screenshots")
OUT.mkdir(exist_ok=True)

# Mock only the operating system speech service. The real Chromium UI,
# HTTP server, Genie/MCP calls and checkout state machine are exercised.
VOICE_MOCK = """() => {
    window.lastVoice = null;
    window.spoken = [];
    window.SpeechRecognition = class {
        start() { window.lastVoice = this; }
        abort() { this.onend?.(); }
        stop() { this.onend?.(); }
    };
    Object.defineProperty(window, "speechSynthesis", {configurable:true, value:{
        speak: utterance => window.spoken.push({text:utterance.text,lang:utterance.lang}),
        cancel: () => {}
    }});
    window.SpeechSynthesisUtterance = class {
        constructor(text) { this.text=text; }
    };
}"""

async def check_voice(browser,issues):
    voice=await browser.new_page(viewport={"width":1280,"height":900})
    voice.on("pageerror",lambda err:issues.append(str(err)))
    await voice.add_init_script(script=f"({VOICE_MOCK})();")
    await voice.goto(BASE)
    await voice.get_by_role("button",name="Start ordering").click()
    await expect(voice.locator("#authOverlay")).to_be_hidden()
    await voice.get_by_label("Voice language").select_option("hi-IN")
    await voice.get_by_label("Read replies aloud").check()
    await voice.get_by_role("button",name="Speak a message").click()
    await expect(voice.locator("#voice")).to_have_attribute("aria-pressed","true")
    assert await voice.evaluate("window.lastVoice.lang")== "hi-IN"
    assert await voice.evaluate("window.lastVoice.continuous && window.lastVoice.interimResults")
    await expect(voice.get_by_role("button",name="Send")).to_be_disabled()
    await voice.get_by_role("button",name="Stop voice input").click()
    await expect(voice.locator("#voice")).to_have_attribute("aria-pressed","false")
    await voice.get_by_role("button",name="Speak a message").click()
    await voice.evaluate("window.lastVoice.onerror({error:'not-allowed'})")
    await expect(voice.locator("#voiceStatus")).to_contain_text("denied")
    await expect(voice.locator("#voice")).to_have_attribute("aria-pressed","false")
    await voice.get_by_role("button",name="Speak a message").click()
    transcript="Mujhe teekha veg khana chahiye 300 ke andar, bina moongphali"
    await voice.evaluate("""() => {
        const result=[{transcript:"Mujhe teekha"}]; result.isFinal=false;
        window.lastVoice.onresult({results:[result]});
    }""")
    await expect(voice.get_by_role("textbox",name="Message Genie")).to_have_value("Mujhe teekha")
    await expect(voice.locator("#voiceStatus")).to_contain_text("provisional")
    await expect(voice.get_by_role("button",name="Send")).to_be_disabled()
    await voice.evaluate("""text => {
        const first=[{transcript:"Mujhe teekha veg khana chahiye"}]; first.isFinal=true;
        const second=[{transcript:text.slice(first[0].transcript.length).trim()}]; second.isFinal=true;
        window.lastVoice.onresult({results:[first,second]});
    }""",transcript)
    await voice.get_by_role("button",name="Stop voice input").click()
    await expect(voice.get_by_role("button",name="Send")).to_be_enabled()
    await expect(voice.get_by_role("textbox",name="Message Genie")).to_have_value(transcript)
    await expect(voice.locator("#voiceStatus")).to_contain_text("Review it")
    await expect(voice.locator("#cartItems")).to_contain_text("basket is empty")
    await expect(voice.locator("#confirmBlock")).to_be_hidden()
    await voice.get_by_role("button",name="Send").click()
    await expect(voice.locator("#confirmBlock")).to_be_visible(timeout=30000)
    await expect(voice.locator("#messages")).to_contain_text("Reply yes")
    assert await voice.evaluate("window.spoken.at(-1).lang")=="hi-IN"
    await expect(voice.locator("#tracking")).to_be_hidden()
    await voice.get_by_role("button",name="Not now",exact=True).click()
    await expect(voice.locator("#messages")).to_contain_text("No order was placed")
    await expect(voice.locator("#tracking")).to_be_hidden()
    await voice.screenshot(path=OUT/"voice-transcript.png",full_page=True)
    await voice.close()

async def check_gnani_recording(browser,issues):
    page=await browser.new_page(viewport={"width":1280,"height":900})
    page.on("pageerror",lambda err:issues.append(str(err)))
    # Real recorder/PCM encoding; synthetic audio and a mocked transcription
    # response deliberately avoid microphone permissions and provider credits.
    await page.add_init_script(script="""(() => {
        Object.defineProperty(navigator.mediaDevices,"getUserMedia",{value:async ()=>{
            const context=new AudioContext();
            await context.resume();
            const tone=context.createOscillator(),dest=context.createMediaStreamDestination();
            tone.connect(dest);tone.start();
            window.syntheticAudio=context;
            return dest.stream;
        }});
    })()""")
    async def status(route):
        await route.fulfill(json={"gnani_enabled":True})
    await page.route("**/api/voice/status",status)
    calls=[]
    async def transcribe(route):
        raw=route.request.post_data_buffer
        assert raw[:4]==b"RIFF" and raw[8:12]==b"WAVE" and len(raw)>44
        assert route.request.headers["content-type"]=="audio/wav"
        calls.append(route.request.url)
        await route.fulfill(json={"transcript":"Order paneer under 300"})
    await page.route("**/api/voice/transcribe?*",transcribe)
    await page.goto(BASE)
    await page.get_by_role("button",name="Start ordering").click()
    await expect(page.get_by_label("Speech input provider")).to_have_value("gnani")
    await page.get_by_role("button",name="Speak a message").click()
    await expect(page.locator("#voiceStatus")).to_contain_text("Recording for Gnani")
    await expect(page.get_by_role("button",name="Send")).to_be_disabled()
    await page.wait_for_timeout(500)
    await page.get_by_role("button",name="Stop voice input").click()
    await expect(page.get_by_role("textbox",name="Message Genie")).to_have_value("Order paneer under 300",timeout=15000)
    await expect(page.locator("#voiceStatus")).to_contain_text("Review it")
    assert len(calls)==1 and "language=indic-auto" in calls[0]
    await expect(page.locator("#cartItems")).to_contain_text("basket is empty")
    await expect(page.locator("#confirmBlock")).to_be_hidden()
    await page.close()

async def check_read_only(browser,issues):
    page=await browser.new_page(viewport={"width":1280,"height":900})
    page.on("pageerror",lambda err:issues.append(str(err)))
    await page.goto(BASE)
    await page.get_by_role("button",name="Start ordering").click()
    await expect(page.locator("#authOverlay")).to_be_hidden()
    await page.get_by_role("textbox",name="Message Genie").fill("Can I order paneer?")
    await page.get_by_role("button",name="Send").click()
    await expect(page.locator("#messages")).to_contain_text("Here are safe options",timeout=30000)
    await expect(page.get_by_role("button",name="Send")).to_be_enabled()
    await expect(page.locator("#cartItems")).to_contain_text("basket is empty")
    await expect(page.locator("#confirmBlock")).to_be_hidden()
    await page.get_by_role("textbox",name="Message Genie").fill("Please order something")
    await page.get_by_role("button",name="Send").click()
    await expect(page.locator("#messages")).to_contain_text("What kind of food are you craving",timeout=30000)
    await expect(page.get_by_role("button",name="Send")).to_be_enabled()
    await expect(page.locator("#cartItems")).to_contain_text("basket is empty")
    await expect(page.locator("#tracking")).to_be_hidden()
    await page.screenshot(path=OUT/"read-only-clarification.png",full_page=True)
    await page.close()

async def main():
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        host_context=await browser.new_context(viewport={"width":1366,"height":900})
        page=await host_context.new_page()
        issues=[]
        page.on("pageerror",lambda err:issues.append(str(err)))
        response=await page.goto(BASE)
        assert response.headers["x-frame-options"]=="DENY"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert response.headers["referrer-policy"]=="no-referrer"
        await expect(page.get_by_role("button",name="Start ordering")).to_be_visible()
        await page.locator("#allergens").fill("peanuts")
        await page.get_by_role("button",name="Start ordering").click()
        await expect(page.locator("#authOverlay")).to_be_hidden()
        await page.get_by_role("button",name="Spicy under ₹300").click()
        await expect(page.locator("#confirmBlock")).to_be_visible(timeout=30000)
        await expect(page.locator("#cartItems")).not_to_contain_text("basket is empty")
        await expect(page.locator("#toolList")).to_contain_text("preview order")
        await expect(page.locator("#safetyReceipt")).to_be_visible()
        await expect(page.locator("#safetyReceipt")).to_contain_text("peanut")
        await expect(page.locator("#safetyReceipt")).to_contain_text("cross-contact is not verified")
        await page.screenshot(path=OUT/"desktop-preview.png",full_page=True)
        # Same authenticated user, different tab: showing a newer preview
        # must not allow a click on the old one to place the order.
        review_tab=await page.context.new_page()
        review_tab.on("pageerror",lambda err:issues.append(str(err)))
        await review_tab.goto(BASE)
        await expect(review_tab.locator("#authOverlay")).to_be_hidden(timeout=30000)
        await review_tab.get_by_role("button",name="Preview cart").click()
        await expect(review_tab.locator("#confirmBlock")).to_be_visible(timeout=30000)
        await page.get_by_role("button",name="Confirm order").click()
        await expect(page.locator("#messages")).to_contain_text("no longer current",timeout=30000)
        await expect(page.locator("#tracking")).to_be_hidden()
        await review_tab.get_by_role("button",name="Not now",exact=True).click()
        await expect(review_tab.locator("#messages")).to_contain_text("No order was placed")
        await review_tab.close()
        await page.get_by_role("button",name="Preview cart").click()
        await expect(page.locator("#confirmBlock")).to_be_visible(timeout=30000)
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
        # Contextual suggestions must not mutate without an explicit selection.
        # Keep the group scenario's explicit chat limit aligned with the
        # host's saved cap. An earlier tighter chat cap correctly blocks
        # previewing guest additions above that cap.
        await page.locator("#input").fill("Suggest breakfast under ₹350")
        await page.locator("#send").click()
        await expect(page.locator("#messages")).to_contain_text("Nothing has been added",timeout=30000)
        await expect(page.locator("#cartItems")).to_contain_text("basket is empty")
        await page.get_by_role("button",name="Create invite").click()
        await expect(page.locator("#groupLinkBox")).to_be_visible()
        invite=await page.locator("#groupLink").input_value()
        assert "/group#invite=" in invite
        guest=await browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
        guest.on("pageerror",lambda err:issues.append(str(err)))
        response=await guest.goto(invite)
        assert response.headers["cache-control"]=="no-store"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        await expect(guest.locator("#guestStatus")).to_contain_text("Invitation active",timeout=30000)
        await guest.get_by_label("My diet").select_option("veg")
        await guest.get_by_label("My allergens").fill("unverified ingredient")
        await expect(guest.get_by_role("button",name=re.compile("^Add "))).to_have_count(0)
        await guest.get_by_role("button",name="Search safe options").click()
        await expect(guest.locator("#results")).to_contain_text("No eligible dishes",timeout=30000)
        await guest.get_by_label("My allergens").fill("dairy")
        await guest.get_by_role("button",name="Search safe options").click()
        await expect(guest.get_by_role("button",name=re.compile("^Add ")).first).to_be_visible(timeout=30000)
        await guest.get_by_role("button",name=re.compile("^Add ")).first.click()
        await expect(guest.locator("#guestStatus")).to_contain_text("added",timeout=30000)
        await expect(guest.locator("#items")).not_to_contain_text("No items yet.")
        await guest.screenshot(path=OUT/"group-guest.png",full_page=True)
        await page.get_by_role("button",name="Refresh cart").click()
        await expect(page.locator("#cartItems")).not_to_contain_text("basket is empty")
        await page.get_by_role("button",name="Preview cart").click()
        await expect(page.locator("#confirmBlock")).to_be_visible(timeout=30000)
        await page.get_by_role("button",name="Not now",exact=True).click()
        await expect(page.locator("#confirmBlock")).to_be_hidden()
        await page.get_by_role("button",name="Revoke link").click()
        await expect(page.locator("#groupStatus")).to_contain_text("Invite revoked")
        await guest.get_by_role("button",name="Refresh",exact=True).click()
        await expect(guest.locator("#guestStatus")).to_contain_text("invalid or expired")
        await page.screenshot(path=OUT/"group-host.png",full_page=True)
        await guest.close()
        await check_voice(browser,issues)
        await check_gnani_recording(browser,issues)
        await check_read_only(browser,issues)
        assert not issues,issues
        mobile=await browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
        await mobile.goto(BASE)
        await mobile.get_by_role("button",name="Start ordering").click()
        await expect(mobile.locator("#authOverlay")).to_be_hidden()
        assert await mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        await mobile.screenshot(path=OUT/"mobile.png",full_page=True)
        quality_response=await mobile.goto(BASE+"/quality")
        assert quality_response.headers["x-frame-options"]=="DENY"
        await expect(mobile.get_by_role("heading",name="Quality and safety report")).to_be_visible()
        await expect(mobile.get_by_text("35/40",exact=True)).to_be_visible()
        await expect(mobile.get_by_text("5/5",exact=True)).to_be_visible()
        await expect(mobile.get_by_text("historical measurements",exact=False)).to_be_visible()
        assert await mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        await mobile.screenshot(path=OUT/"quality-report.png",full_page=True)
        await mobile.get_by_role("link",name="Back to Genie").click()
        await expect(mobile.locator("#authOverlay")).to_be_hidden()
        await browser.close()
        print("Desktop, mobile, host/guest group, read-only/clarification and mocked speech/Hinglish browser smoke checks passed")

if __name__=="__main__":
    asyncio.run(main())
