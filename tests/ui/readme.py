"""Capture the Now playing screen using fictional metadata and original local art."""
from pathlib import Path

from playwright.sync_api import sync_playwright

from mock_api import Mock


def main():
    mock = Mock()
    mock.state.update(title="After the Lanterns", artist="Mossglass Quartet", album="Paper Constellations",
                      art="/mock-art.svg", name="Kitchen radio")
    mock.stations = [{"id": "larkspur", "name": "Larkspur Night Radio", "url": "https://radio.example/live",
                      "favicon": "/mock-art.svg", "country": "", "codec": "FLAC", "bitrate": 192}]
    try:
        base = mock.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 1090}, color_scheme="light",
                                    locale="en-GB", service_workers="block")
            def request(route):
                url = route.request.url
                if url == base + "/api/attention":
                    route.fulfill(json={"level": "green", "red": 0, "yellow": 0, "items": []})
                elif url.startswith(base + "/"):
                    route.continue_()
                else:
                    route.abort()

            page.route("**/*", request)
            page.goto(base + "/#/now")
            for text in ("After the Lanterns", "Mossglass Quartet", "Paper Constellations"):
                page.get_by_text(text, exact=True).wait_for(state="visible")
            page.wait_for_function("document.querySelector('.art img')?.naturalWidth > 0")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            # Leave the alarm summary visible and its form below the bottom navigation.
            alarm_form = page.locator(".alarm .field").first.bounding_box()
            bottom_bar = page.locator("#tabs").bounding_box()
            page.set_viewport_size({"width": 390, "height": int(alarm_form["y"] + bottom_bar["height"] - 4)})
            page.screenshot(path=Path(__file__).resolve().parents[2] / "docs/images/main.png", animations="disabled")
            browser.close()
    finally:
        mock.close()


if __name__ == "__main__":
    main()
