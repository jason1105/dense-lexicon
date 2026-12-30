"""Assert that the published daily lexicon matches the checked-out content."""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION = "https://dense-lexicon.vercel.app"
DATE_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.json")
WORD_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def expected_day() -> dict:
    files = sorted(p for p in (ROOT / "content/days").iterdir()
                   if DATE_FILE.fullmatch(p.name))
    require(bool(files), "No daily content found in checkout")
    day = json.loads(files[-1].read_text(encoding="utf-8"))
    require(day["date"] == files[-1].stem, "Date and file name differ")
    ids = [word["id"] for word in day["words"]]
    require(len(ids) == 3 and len(set(ids)) == 3, "Expected three distinct words")
    require(all(WORD_ID.fullmatch(word_id) for word_id in ids),
            "Unexpected word id")
    return day


def verify_index(index: dict, day: dict) -> None:
    date = day["date"]
    words = day["words"]
    ids = [word["id"] for word in words]
    require(index["latest"] == date, f"Index latest date is not {date}")
    matching_days = [row for row in index["days"] if row["date"] == date]
    require(len(matching_days) == 1 and matching_days[0]["ids"] == ids,
            "Index daily word ids differ")
    matching = [word for word in index["words"] if word["date"] == date]
    require([word["id"] for word in matching] == ids,
            "Index has missing, extra, or reordered words for the date")
    for actual, wanted in zip(matching, words):
        for field in ("id", "term", "termZh", "hook", "definition"):
            require(actual[field] == wanted[field],
                    f"Index differs for {wanted['id']}: {field}")


def smoke(browser, base: str, day: dict) -> None:
    from playwright.sync_api import expect

    context = browser.new_context()
    try:
        page = context.new_page()
        page.set_default_timeout(10_000)
        page.set_default_navigation_timeout(25_000)
        expect.set_options(timeout=10_000)
        date = day["date"]
        origin = urlsplit(base)

        response = context.request.get(base + "/index.json", timeout=20_000,
                                       max_redirects=0)
        require(response.status == 200, f"Index HTTP {response.status}")
        require("application/json" in response.headers.get("content-type", ""),
                "Index is not JSON")
        verify_index(response.json(), day)
        print(f"PASS /index.json: {date}, all three words", flush=True)

        def visit(path: str) -> None:
            result = page.goto(base + path, wait_until="domcontentloaded")
            require(result is not None and result.status == 200,
                    f"Expected HTTP 200 at {path}; got "
                    f"{None if result is None else result.status}")
            actual = urlsplit(page.url)
            require((actual.scheme, actual.netloc, actual.path.rstrip("/")) ==
                    (origin.scheme, origin.netloc, path.rstrip("/")),
                    f"Unexpected final URL for {path}: {page.url}")

        def check_day(path: str, expand: bool) -> None:
            visit(path)
            expect(page.locator(".dayhead h1")).to_have_text(
                re.compile(rf"^{re.escape(date)}\s*·"))
            expect(page.locator("article.card")).to_have_count(3)
            for word in day["words"]:
                card = page.locator(f"article.card#{word['id']}")
                expect(card).to_be_visible()
                expect(card.locator("h2")).to_have_text(word["term"])
                expect(card.locator(".zh")).to_have_text(word["termZh"])
                expect(card.locator(".def")).to_have_text(word["definition"])
                expect(card.get_by_role("link", name="完整介绍 →")).to_have_attribute(
                    "href", f"/w/{word['id']}")
                if expand:
                    button = card.get_by_role("button", name="展开 ▾")
                    button.click()
                    expect(card.locator("button")).to_have_attribute(
                        "aria-expanded", "true")
                    expect(card.locator(".hookline")).to_have_text(word["hook"])
                    expect(card.locator(".hookline")).to_be_visible()
            print(f"PASS {path}: date, three rendered cards, terms and links",
                  flush=True)

        check_day("/", expand=True)
        check_day(f"/d/{date}", expand=False)
        for word in day["words"]:
            path = f"/w/{word['id']}"
            visit(path)
            expect(page.locator("h1")).to_have_text(word["term"])
            expect(page.locator(".wmeta")).to_have_text(word["termZh"])
            expect(page.locator(".whook")).to_have_text(word["hook"])
            expect(page.locator(".wdef")).to_have_text(word["definition"])
            expect(page.locator(".back")).to_have_attribute("href", f"/d/{date}")
            print(f"PASS {path}: rendered term, translation, hook, definition",
                  flush=True)
    finally:
        context.close()


def main() -> None:
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", choices=(PRODUCTION, "http://127.0.0.1:3000"),
                        default=PRODUCTION)
    parser.add_argument("--attempts", type=int, choices=(1, 2, 3), default=3)
    args = parser.parse_args()
    day = expected_day()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for attempt in range(1, args.attempts + 1):
                try:
                    smoke(browser, args.base_url, day)
                    print(f"VERIFIED {args.base_url} date={day['date']} "
                          f"ids={','.join(w['id'] for w in day['words'])}", flush=True)
                    return
                except Exception as error:
                    print(f"Attempt {attempt}/{args.attempts} FAILED: {error}",
                          flush=True)
                    if attempt == args.attempts:
                        raise
                    time.sleep(10)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
