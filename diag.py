# diag.py - can a headless browser on GitHub get Google Flights results by filling in the form?
import re, time
from fast_flights import FlightQuery, Passengers, create_query

q = create_query(flights=[FlightQuery(date="2027-04-20", from_airport="DEN", to_airport="TYO")],
                 seat="economy", trip="one-way", passengers=Passengers(adults=1), language="en")
url = q.url().replace("&curr=", "&curr=USD&gl=us")

from playwright.sync_api import sync_playwright


def pick(page, label, text, shot):
    box = page.locator(f'input[aria-label*="{label}"]').first
    box.click()
    page.wait_for_timeout(800)
    active = page.locator(f'input[aria-label*="{label}"]').last   # a popup input may open
    active.fill(text)
    page.wait_for_timeout(2500)
    opts = page.get_by_role("option")
    print(f"   {label}: typed {text!r}, {opts.count()} suggestions:",
          [o.inner_text()[:40].replace('\n', ' ') for o in opts.all()[:4]])
    page.screenshot(path=shot)
    if opts.count():
        opts.first.click()
    else:
        page.keyboard.press("Enter")
    page.wait_for_timeout(1200)


with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    page = b.new_page(locale="en-US", viewport={"width": 1280, "height": 900}, user_agent=(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
    t0 = time.time()
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)
    try:
        pick(page, "Where from", "DEN", "shot1.png")
        pick(page, "Where to", "Tokyo", "shot2.png")
        btn = page.get_by_role("button", name=re.compile("^Search", re.I))
        print("   search buttons:", btn.count())
        if btn.count():
            btn.first.click()
        page.wait_for_timeout(10000)
    except Exception as e:
        print("   form step failed:", type(e).__name__, str(e)[:200])
    page.screenshot(path="shot3.png")
    print("   ended at:", page.url[:200])
    print("   title:", page.title())
    body = page.inner_text("body")
    print("   visible prices:", re.findall(r"\$\d[\d,]*", body)[:12])
    print(f"   took {time.time() - t0:.0f} s")
    b.close()
