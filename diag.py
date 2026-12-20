# diag.py - test whether Google Flights can be read from this machine (used by diag.yml)
# 1) fast-flights' normal request  2) a real headless browser (Playwright)
import re, sys, time
from fast_flights import FlightQuery, Passengers, create_query
from fast_flights.fetcher import fetch_flights_html
from fast_flights.parser import parse

q = create_query(flights=[FlightQuery(date="2027-04-20", from_airport="DEN", to_airport="TYO")],
                 seat="economy", trip="one-way", passengers=Passengers(adults=1), language="en")
url = q.url()
print("URL:", url[:160])


def describe(label, html):
    title = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.S | re.I)
    print(f"\n== {label}: {len(html or '')} chars, title = {title.group(1).strip()[:100] if title else None!r}")
    low = (html or "").lower()
    for word in ("unusual traffic", "captcha", "consent", "before you continue", "sorry/index", "enable javascript"):
        if word in low:
            print(f"   page mentions: {word!r}")
    try:
        res = parse(html)
        prices = sorted(f.price for f in res if getattr(f, "price", None))
        print(f"   PARSED OK: {len(res)} flights, cheapest {prices[:3]}")
    except Exception as e:
        print(f"   parse failed: {type(e).__name__}: {str(e)[:120]}")
        print("   first 400 chars of text:", re.sub(r"<[^>]+>|\s+", " ", html or "")[:400])


from primp import Client
for i in range(2):
    c = Client(impersonate="chrome_145", impersonate_os="macos", referer=True, cookie_store=True)
    r = c.get(url)
    print(f"\n   plain request ended at: {str(r.url)[:160]} (status {r.status_code})")
    describe(f"plain request #{i+1}", r.text)
    time.sleep(5)

try:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        page = b.new_page(locale="en-US", user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
        urls = [url.replace("&curr=", "&curr=USD&gl=us"),
                "https://www.google.com/travel/flights?q=Flights%20to%20TYO%20from%20DEN%20on%202027-04-20%20oneway&hl=en&gl=us&curr=USD"]
        for i, u in enumerate(urls):
            page.goto(u, wait_until="domcontentloaded", timeout=60000)
            print(f"\n   asked for: {u[:120]}\n   ended at:  {page.url[:160]}")
            for label in ("Accept all", "I agree", "Reject all"):
                btn = page.get_by_role("button", name=label)
                if btn.count():
                    print(f"   clicking consent button {label!r}")
                    btn.first.click()
                    page.wait_for_load_state("domcontentloaded")
                    break
            page.wait_for_timeout(15000)
            print(f"   after wait: {page.url[:160]}")
            page.screenshot(path=f"shot{i+1}.png", full_page=False)
            body = page.inner_text("body")
            print("   visible prices:", re.findall(r"\$\d[\d,]*", body)[:10])
            describe(f"headless browser #{i+1}", page.content())
            time.sleep(5)
        b.close()
except Exception as e:
    print("\nPlaywright test crashed:", type(e).__name__, str(e)[:300])
