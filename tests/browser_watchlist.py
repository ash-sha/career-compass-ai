"""Drive real Chrome through the saved-fixture Watchlist UI and save local evidence."""

import base64
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

import websocket

from tests.test_watchlist import CONFIG
from tests.watchlist_demo import CARDS, FAILED, UNSUPPORTED


def exercise(port, output):
    """Perform the browser workflow using Chrome's documented DevTools protocol."""
    with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
        target = next(tab for tab in json.load(response) if tab["type"] == "page")
    socket = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=20, suppress_origin=True)
    events = []
    serial = 0

    def send(method, **parameters):
        """Send a DevTools command and collect intervening browser events."""
        nonlocal serial
        serial += 1
        socket.send(json.dumps({"id": serial, "method": method, "params": parameters}))
        while True:
            response = json.loads(socket.recv())
            if response.get("id") == serial:
                if "error" in response:
                    raise AssertionError(response["error"])
                return response.get("result", {})
            if "method" in response:
                events.append(response)

    def evaluate(expression):
        """Read or interact with the actual browser DOM."""
        result = send("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in result:
            raise AssertionError(result["exceptionDetails"])
        return result.get("result", {}).get("value")

    def wait(expression):
        """Wait briefly for a DOM predicate after asynchronous requests."""
        for _ in range(100):
            if evaluate(expression):
                return
            time.sleep(0.12)
        raise AssertionError(f"Timed out: {expression}\n" + str(evaluate("document.body.innerText.slice(-1000)")))

    def click(selector):
        evaluate(f"document.querySelector({json.dumps(selector)}).click()")

    def fill(selector, value):
        evaluate(f"document.querySelector({json.dumps(selector)}).value = {json.dumps(value)}")

    def button(text, container=""):
        evaluate(f"[...document.querySelectorAll({json.dumps(container + ' button')})]"
                 f".find(button => button.textContent === {json.dumps(text)}).click()")

    def content(selector, text):
        wait(f"document.querySelector({json.dumps(selector)})?.textContent.includes({json.dumps(text)})")

    def screenshot(name):
        data = send("Page.captureScreenshot", format="png")["data"]
        (output / name).write_bytes(base64.b64decode(data))

    def employer(name, url, subscribe=False):
        evaluate("document.querySelector('#add-employer').open = true")
        for key, value in {"name": name, "kind": "research", "country": "GB", "homepage": "https://example.org",
                           "career_url": url}.items():
            fill(f"#employer-form [name={key}]", value)
        evaluate(f"document.querySelector('#employer-form [name=subscribe]').checked = {json.dumps(subscribe)}")
        click("#employer-form button")
        content("#watch-status", "Source registered")

    def inspect(container, result):
        click(container + ' input[type="checkbox"]')
        button("Inspect source", container)
        content("#watch-dialog-body", result)
        click("#watch-close")

    try:
        for domain in ("Page", "Runtime", "Network", "Log"):
            send(domain + ".enable")
        send("Emulation.setDeviceMetricsOverride", width=1440, height=1050, deviceScaleFactor=1, mobile=False)
        send("Page.navigate", url=os.environ.get("COMPASS_BROWSER_URL", "http://127.0.0.1:8771/"))
        content("#postCount", "24")
        click("#openProfile")
        fill("#fullName", "Fictional Stage 21 Profile")
        fill("#dateOfBirth", "2001-07-01")
        fill("#location", "Tamil Nadu")
        click("#profileForm button[type=submit]")
        content("#profileName", "Fictional Stage 21 Profile")
        click('a[href="/watchlist"]')
        wait("!document.querySelector('#fixture-banner')?.hidden && !!document.querySelector('#fixture-banner')")
        content("#watch-sources", "No employers registered.")
        click("#new-watchlist")
        fill("#watchlist-form [name=name]", "Research and AI")
        fill("#watchlist-form [name=titles]", "Data Scientist, KTP Associate")
        fill("#watchlist-form [name=skills]", "Python, SQL")
        fill("#watchlist-form [name=locations]", "London")
        click("#watchlist-form button")
        content("#watch-results", "No collected vacancies")
        employer("Example Research Lab", CARDS, subscribe=True)
        group = ".watch-employer:nth-child(1)"
        inspect(group, "HTTP 200")
        evaluate("document.querySelector('.watch-card form').closest('details').open = true")
        wait("document.querySelector('.watch-card input[name=rows]').value === '.job-card'")
        for field in ("rows", "title", "detail"):
            fill(f".watch-card [name={field}]", CONFIG[field])
        fill(".watch-card [name=fields]", json.dumps(CONFIG["fields"]))
        button("Save selector revision")
        content("#watch-status", "Configuration saved")
        button("Preview vacancies")
        content("#watch-dialog-body", "Data Scientist")
        content("#watch-dialog-body", "KTP Associate")
        click("#watch-close")
        button("Approve configuration")
        content("#watch-status", "Source approved")
        button("Enable source")
        content("#watch-status", "Source enabled")
        button("Collect now")
        content("#watch-dialog-body", "2 new")
        click("#watch-close")
        content("#watch-results", "Exact target title")
        button("Collect now")
        content("#watch-dialog-body", "2 known")
        click("#watch-close")
        assert evaluate("document.querySelectorAll('#watch-results article').length") == 2
        button("Vacancy details", "#watch-results")
        content("#watch-dialog-body", "Sponsorship: Visa sponsorship is not available.")
        assert evaluate("""[...document.querySelectorAll('#watch-dialog-body a')].some(link =>
            link.textContent === 'Official application' && link.href === 'https://careers.example.org/apply/17'
            && link.target === '_blank')""")
        screenshot("stage21-vacancy-details.png")
        click("#watch-close")
        employer("Example Unavailable", FAILED)
        inspect(".watch-employer:nth-child(2)", "temporary_failure")
        content("#watch-sources", "No saved fixture is available for this URL.")
        employer("Example JavaScript Portal", UNSUPPORTED)
        inspect(".watch-employer:nth-child(1)", "unsupported")
        click('a[href="/"]')
        content("#postCount", "24")
        content("#profileName", "Fictional Stage 21 Profile")
        click('a[href="/watchlist"]')
        wait("document.querySelector('#watchlist-select').options.length === 2")
        evaluate("""const select = document.querySelector('#watchlist-select'); select.selectedIndex = 1;
                    select.dispatchEvent(new Event('change'));""")
        content("#watch-results", "Data Scientist")
        screenshot("stage21-watchlist.png")
        send("Emulation.setDeviceMetricsOverride", width=390, height=845, deviceScaleFactor=1, mobile=True)
        wait("window.innerWidth === 390")
        assert evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        screenshot("stage21-watchlist-mobile.png")
        errors = [event for event in events if event["method"] == "Runtime.exceptionThrown"]
        http_errors = [event["params"]["response"]["status"] for event in events
                       if event["method"] == "Network.responseReceived" and
                       "/api/" in event["params"]["response"]["url"] and event["params"]["response"]["status"] >= 400]
        assert not errors and not http_errors, (errors, http_errors)
        report = {"actual_chrome": True, "saved_fixture": True, "government_posts": 24, "profile_persisted": True,
                  "new_vacancies": 2, "repeat_known": 2, "rendered_vacancies": 2, "application_link_verified": True,
                  "empty_and_unsupported_and_failure_states": True, "mobile_width": 390, "runtime_errors": len(errors),
                  "api_http_errors": http_errors}
        (output / "stage21-browser-results.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report))
    finally:
        socket.close()


def main():
    """Run the test in a disposable Chrome profile without using the owner's browser state."""
    output = Path(os.getenv("COMPASS_SCREENSHOT_DIR", "data/extraction/stage21-browser"))
    output.mkdir(parents=True, exist_ok=True)
    chrome = os.getenv("COMPASS_CHROME_PATH", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    with tempfile.TemporaryDirectory() as directory:
        process = subprocess.Popen([chrome, "--headless=new", "--no-first-run", "--disable-background-networking",
                                    "--disable-component-update", "--disable-sync", "--remote-debugging-port=0",
                                    f"--user-data-dir={directory}", "about:blank"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            devtools = Path(directory) / "DevToolsActivePort"
            for _ in range(100):
                if devtools.exists():
                    break
                time.sleep(0.1)
            exercise(int(devtools.read_text().splitlines()[0]), output)
        finally:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
