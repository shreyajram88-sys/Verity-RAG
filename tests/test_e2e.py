"""The whole workflow in the installed Microsoft Edge. No browser is downloaded.

The first tests use stand-ins for the models and run with the normal suite. The
last runs the real server, worker and models; it takes about a minute:

    $env:VERITY_E2E="1"; .\\.venv\\Scripts\\python.exe -m pytest tests/test_e2e.py

Every test uses a temporary data folder.
"""

import base64
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from src.agent.answer import Answer
from src.agent.verify import Evidence, Sentence
from src.api import worker
from src.api.app import create_app
from src.api.jobs import JobStore
from src.config import PROJECT_ROOT, Settings, get_settings
from src.retriever.encoders import torch_blocked
from tests.test_api import PASSWORD, FakeAnswerer, join, pdf_bytes

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
HOSTILE = '<img src=x onerror="window.pwned=1">'


@pytest.fixture(scope="module")
def browser():
    # As the real app does before it opens: while Windows blocks PyTorch, the first try to load
    # it holds up the whole program for half a minute.
    torch_blocked()
    with playwright.sync_playwright() as driver:
        try:
            edge = driver.chromium.launch(channel="msedge")
        except playwright.Error as error:
            pytest.skip(f"Microsoft Edge could not be started: {error}")
        yield edge
        edge.close()


@pytest.fixture
def page(browser):
    context = browser.new_context()
    opened = context.new_page()
    problems = []
    opened.on("pageerror", lambda error: problems.append(str(error)))
    yield opened
    context.close()
    assert not problems, problems


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Answerer(FakeAnswerer):
    """Cites page 1 of the chosen (or only) document, and records what was asked."""

    def __init__(self):
        super().__init__()
        self.asked = []

    def answer(self, question, documents=None):
        self.asked.append((question, documents))
        self.release.wait(10)
        document = (documents or list(self.index.added))[0]
        source = Evidence("E1", 1, 31, "text", document)
        if "unknown" in question:
            return Answer(question, [], [source], True, "the report does not appear to say")
        return Answer(question, [Sentence(f"Revenue was 5 crore {HOSTILE} [E1].", ("E1",))],
                      [source], False)


@pytest.fixture
def site(tmp_path, page, request):
    """The real API and page; parsing and answering are stand-ins."""
    settings = Settings(_env_file=None, data_dir=tmp_path, public_url=getattr(request, "param", ""))
    answerer, stop, port = Answerer(), threading.Event(), free_port()
    app = create_app(settings, lambda: answerer, start_worker=False, poll_seconds=0.05)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))

    def parse():
        store = JobStore(settings.data_dir / "jobs.db")
        while not stop.is_set():
            job = next((j for j in store.all() if j.status == "queued"), None)
            if job:
                time.sleep(0.5)  # long enough for the page to show the waiting state
                worker.process_one(store, settings, ingest=lambda path, root, progress:
                                   SimpleNamespace(folder=root / f"{job.document_id}-v1",
                                                   failed_pages=[], pages=1))
            time.sleep(0.1)

    threads = [threading.Thread(target=server.run), threading.Thread(target=parse)]
    for thread in threads:
        thread.start()
    while not server.started:
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=url) as api:  # most tests start already logged in
        cookie = join(api).cookies["verity_session"]
    page.context.add_cookies([{"name": "verity_session", "value": cookie, "url": url}])
    yield SimpleNamespace(url=url, answerer=answerer, server=server,
                          thread=threads[0])
    stop.set()
    server.should_exit = True
    for thread in threads:
        thread.join(10)


def add(page, name, content):
    page.locator("#file").set_input_files(
        {"name": name, "mimeType": "application/pdf", "buffer": content})


def row(page, name):
    return page.locator("#documents li").filter(has_text=name)


def ask(page, question):
    page.get_by_label("Your question").fill(question)
    page.get_by_role("button", name="Ask").click()


def expect_page_image(page):
    """Poll from outside the page: its security policy forbids in-page string evaluation."""
    for _ in range(100):
        if page.locator("#viewer-image").evaluate("image => image.naturalWidth") > 0:
            return
        time.sleep(0.1)
    pytest.fail("the cited page image did not load")


def test_upload_ask_open_the_cited_page_and_delete(page, site):
    page.goto(site.url)
    add(page, "report.pdf", pdf_bytes())
    expect(row(page, "report.pdf")).to_contain_text("Ready", timeout=15000)

    ask(page, "What was revenue?")
    answer = page.locator(".answer")
    expect(answer).to_contain_text("Revenue was 5 crore")
    # Text from documents and the model is shown, never run.
    expect(answer).to_contain_text(HOSTILE)
    assert answer.locator(".sentence img").count() == 0 and page.evaluate("window.pwned") is None

    page.get_by_role("button", name="p. 31").click()
    expect(page.locator("#viewer-title")).to_have_text("Page 31 · PDF page 1 of 1")
    expect_page_image(page)
    link = page.get_by_role("link", name="Open PDF at this page").get_attribute("href")
    assert link.endswith("/file#page=1")
    page.get_by_role("button", name="Zoom in").click()
    expect(page.locator("#zoom-level")).to_have_text("125%")
    highlight = page.get_by_role("button", name="Highlighted evidence")
    highlight.click()
    expect(highlight).to_have_attribute("aria-pressed", "false")
    page.get_by_role("button", name="Close").click()
    expect(page.locator("#viewer")).to_be_hidden()

    row(page, "report.pdf").get_by_role("button").click()  # first click only arms it
    expect(row(page, "report.pdf")).to_contain_text("Confirm delete")
    row(page, "report.pdf").get_by_role("button").click()
    expect(page.locator("#documents li")).to_have_count(0)


def login(site):
    with httpx.Client(base_url=site.url) as api:
        reply = api.post("/account/login", json={"username": "Ravi", "password": PASSWORD})
        return reply.cookies["verity_session"]


def service_worker_ready(page):
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    assert page.evaluate("navigator.serviceWorker.controller !== null")


def fill(page, **fields):
    for name, value in fields.items():
        page.locator(f"#account-form [name={name}]").fill(value)


def sign_up(page, name):
    """From the sign-up screen into the app. Returns the recovery code."""
    fill(page, username=name, fresh=PASSWORD, again=PASSWORD)
    page.get_by_role("button", name="Create account").click()
    code = page.locator("#recovery-code")
    expect(code).to_have_text(re.compile(r"^(\w{4}-){3}\w{4}$"))
    text = code.text_content()
    page.get_by_role("button", name="I've saved it").click()
    expect(page.locator("#who")).to_have_text(name)
    return text


def test_signing_up_leaving_and_coming_back_to_your_own_pdfs(page, site):
    page.context.clear_cookies()
    page.goto(site.url)
    expect(page.get_by_role("heading", name="Welcome back")).to_be_visible()
    expect(page.locator(".app")).to_be_hidden()
    expect(page.locator("#cookie-note")).to_contain_text("one essential cookie")
    page.get_by_role("button", name="Create an account").click()
    fill(page, username="Ravi", fresh=PASSWORD, again="something else")
    page.get_by_role("button", name="Create account").click()
    expect(page.locator("#account-error")).to_contain_text("different")
    code = sign_up(page, "Ravi")
    add(page, "mine.pdf", pdf_bytes(text="mine"))
    expect(row(page, "mine.pdf")).to_contain_text("Ready", timeout=15000)
    ask(page, "What was revenue?")
    expect(page.locator("#history li")).to_have_count(1)

    page.get_by_role("button", name="Log out").click()
    expect(page.get_by_role("heading", name="Welcome back")).to_be_visible()
    assert "mine.pdf" not in page.content()  # nothing is left behind on the page
    fill(page, username="Ravi", password="not the password")
    page.get_by_role("button", name="Log in").click()
    expect(page.locator("#account-error")).to_contain_text("don't match")
    fill(page, password=PASSWORD)
    page.get_by_role("button", name="Log in").click()
    expect(row(page, "mine.pdf")).to_contain_text("Ready")
    expect(page.locator("#history li")).to_have_count(1)

    page.get_by_role("button", name="Log out").click()
    page.get_by_role("button", name="Forgot password?").click()
    fill(page, username="Ravi", code=code, fresh="a brand new password", again="a brand new password")
    page.get_by_role("button", name="Set new password").click()
    page.get_by_role("button", name="I've saved it").click()
    expect(row(page, "mine.pdf")).to_contain_text("Ready")


def test_an_email_is_not_mistaken_for_the_username(page, site):
    page.context.clear_cookies()
    page.goto(site.url)
    sent = []
    page.on("request", lambda request: sent.append(request.url) if request.method == "POST" else None)
    note, error = page.locator("#username-note"), page.locator("#account-error")
    expect(note).to_have_text("This is your Verity username, not your email.")
    fill(page, username="ravi@example.com", password=PASSWORD)
    page.get_by_role("button", name="Log in").click()
    expect(error).to_contain_text("not your email")

    page.get_by_role("button", name="Forgot password?").click()
    expect(note).to_have_text("This is your Verity username, not your email.")
    fill(page, username="ravi@example.com", code="AAAA", fresh=PASSWORD, again=PASSWORD)
    page.get_by_role("button", name="Set new password").click()
    expect(error).to_contain_text("not your email")

    page.get_by_role("button", name="I have an account").click()
    page.get_by_role("button", name="Create an account").click()
    expect(note).to_have_text("Choose any name you like, but not your email.")
    fill(page, username="ravi@example.com", fresh=PASSWORD, again=PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(error).to_contain_text("can't be an email")
    assert sent == []  # a wrong kind of name does not use up a try


def test_changing_the_password_and_losing_the_login(page, site):
    page.goto(site.url)
    page.get_by_label("Your question").fill("half typed")
    page.get_by_role("button", name="Change password").click()
    page.get_by_role("button", name="Cancel").click()
    expect(page.get_by_label("Your question")).to_have_value("half typed")
    page.get_by_role("button", name="Change password").click()
    fill(page, current=PASSWORD, fresh="a brand new password", again="a brand new password")
    page.locator("#account-submit").click()
    expect(page.locator("#upload-message")).to_have_text("Your password has been changed.")

    page.context.clear_cookies()  # as if the login ended somewhere else
    ask(page, "Still there?")
    expect(page.get_by_role("heading", name="Welcome back")).to_be_visible()


def test_shared_pdfs_are_seen_by_all_but_deleted_only_by_the_first_account(page, site):
    with httpx.Client(base_url=site.url) as api:
        api.post("/account/login", json={"username": "tester", "password": PASSWORD})
        api.post("/documents?shared=true", files={"file": ("all.pdf", pdf_bytes(), "application/pdf")})
    page.goto(site.url)
    expect(row(page, "all.pdf")).to_contain_text("Shared")
    expect(row(page, "all.pdf").get_by_role("button")).to_be_visible()
    page.context.clear_cookies()
    page.reload()
    page.get_by_role("button", name="Create an account").click()
    sign_up(page, "Ravi")
    expect(row(page, "all.pdf")).to_contain_text("Ready", timeout=15000)
    expect(row(page, "all.pdf").get_by_role("button")).to_be_hidden()
    ask(page, "What was revenue?")
    expect(page.locator(".answer")).to_contain_text("Revenue was 5 crore")


def test_on_a_phone_the_question_comes_first_and_the_lists_open_from_a_menu(page, site):
    page.set_viewport_size({"width": 390, "height": 780})
    page.goto(site.url)
    expect(page.get_by_label("Your question")).to_be_in_viewport()
    expect(page.locator("#documents-heading")).not_to_be_in_viewport()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")  # no sideways scroll
    page.get_by_role("button", name="Menu").click()
    expect(page.locator("#documents-heading")).to_be_in_viewport()
    add(page, "report.pdf", pdf_bytes())
    expect(row(page, "report.pdf")).to_contain_text("Ready", timeout=15000)
    page.get_by_role("button", name="New chat").click()  # choosing something closes the menu
    expect(page.locator("#documents-heading")).not_to_be_in_viewport()
    ask(page, "What was revenue?")
    page.get_by_role("button", name="p. 31").click()
    expect(page.locator("#viewer-title")).to_be_in_viewport()


@pytest.mark.parametrize("site", ["https://laptop.example.ts.net"], indirect=True)
def test_the_first_account_is_given_an_invite_link(page, site):
    page.goto(site.url)
    link = page.locator("#copy-invite")
    expect(link).to_be_visible()
    before = link.get_attribute("data-link")
    assert before.startswith("https://laptop.example.ts.net/#invite=")
    page.get_by_role("button", name="New invite link").click()
    expect(page.locator("#upload-message")).to_contain_text("old one no longer works")
    assert link.get_attribute("data-link") != before


@pytest.mark.parametrize("site", ["https://laptop.example.ts.net"], indirect=True)
def test_a_visitor_signs_up_asks_and_deletes_the_account(page, site):
    page.goto(site.url)
    add(page, "report.pdf", pdf_bytes())
    expect(row(page, "report.pdf")).to_contain_text("Ready", timeout=15000)
    page.get_by_role("button", name="Open sign-ups").click()
    expect(page.get_by_role("button", name="Close sign-ups")).to_be_visible()
    expect(page.locator("#copy-invite")).to_be_hidden()  # not needed while anyone can join
    expect(page.locator("#delete-account")).to_be_hidden()

    page.context.clear_cookies()
    # Marked as coming through the tunnel, as real visitors are.
    page.set_extra_http_headers({"x-forwarded-for": "203.0.113.9"})
    page.goto(site.url)
    expect(page.get_by_role("heading", name="Create your account")).to_be_visible()
    expect(page.get_by_role("link", name="Privacy")).to_be_visible()
    fill(page, username="Ravi", fresh=PASSWORD, again=PASSWORD)
    with page.expect_response("**/account") as made:
        page.get_by_role("button", name="Create account").click()
    assert "secure" in made.value.all_headers()["set-cookie"].lower()
    # Edge drops a secure cookie on plain http, so it is put back by hand.
    value = made.value.all_headers()["set-cookie"].split("verity_session=")[1].split(";")[0]
    page.context.add_cookies([{"name": "verity_session", "value": value, "url": site.url}])
    page.get_by_role("button", name="I've saved it").click()
    expect(page.locator("#who")).to_have_text("Ravi")
    expect(page.locator("#drop")).to_be_hidden()
    expect(page.locator("#attach")).to_be_hidden()
    expect(page.locator("#own-copy")).to_be_visible()
    expect(page.locator("#sign-ups")).to_be_hidden()

    page.get_by_role("button", name="Log out").click()  # someone who has an account
    expect(page.get_by_role("heading", name="Welcome back")).to_be_visible()
    page.context.add_cookies([{"name": "verity_session", "value": login(site), "url": site.url}])
    page.goto(site.url)
    expect(page.locator("#who")).to_have_text("Ravi")

    page.get_by_role("button", name="Delete my account").click()
    fill(page, current="a wrong guess")
    page.locator("#account-submit").click()
    expect(page.locator("#account-error")).to_contain_text("isn't right")
    fill(page, current=PASSWORD)
    page.locator("#account-submit").click()
    expect(page.get_by_role("heading", name="Create your account")).to_be_visible()


def test_an_invite_link_opens_the_sign_up_screen(page, site):
    page.context.clear_cookies()
    page.goto(site.url + "/#invite=ABCD")
    sent = []
    page.on("request", lambda r: sent.append(r.post_data_json) if r.method == "POST" else None)
    expect(page.get_by_role("heading", name="Create your account")).to_be_visible()
    sign_up(page, "Ravi")
    assert sent[0]["invite"] == "ABCD"
    assert "invite" not in page.url  # not left where it could be copied by accident


def test_edge_finds_the_app_installable(browser, tmp_path, site):
    # A real profile, because private windows can never install apps.
    context = browser.browser_type.launch_persistent_context(str(tmp_path / "edge"), channel="msedge")
    try:
        page = context.pages[0]
        page.goto(site.url)
        service_worker_ready(page)
        devtools = context.new_cdp_session(page)
        manifest = devtools.send("Page.getAppManifest")
        errors = devtools.send("Page.getInstallabilityErrors")["installabilityErrors"]
    finally:
        context.close()
    assert manifest["url"].endswith("/manifest.json") and manifest["errors"] == []
    assert errors == []


def test_the_service_worker_leaves_uploads_answers_and_data_alone(page, site):
    page.goto(site.url)
    service_worker_ready(page)
    add(page, "report.pdf", pdf_bytes())
    expect(row(page, "report.pdf")).to_contain_text("Ready", timeout=15000)
    ask(page, "What was revenue?")
    expect(page.locator(".answer")).to_contain_text("Revenue was 5 crore")
    page.get_by_role("button", name="p. 31").click()
    expect_page_image(page)
    kept = page.evaluate("""async () => {
        const paths = [];
        for (const name of await caches.keys())
            for (const request of await (await caches.open(name)).keys())
                paths.push(new URL(request.url).pathname);
        return paths; }""")
    assert "/" in kept and "/static/app.js" in kept
    assert not [p for p in kept if p.startswith(("/chat", "/documents", "/health"))]
    row(page, "report.pdf").get_by_role("button").click()
    row(page, "report.pdf").get_by_role("button").click()
    expect(page.locator("#documents li")).to_have_count(0)


def test_the_page_still_opens_when_verity_is_not_running(page, site):
    page.goto(site.url)
    service_worker_ready(page)
    site.server.should_exit = True
    site.thread.join(10)
    page.reload()
    expect(page.get_by_role("heading", name="Verity isn't ready yet")).to_be_visible()


def test_the_page_opens_when_only_the_tunnel_answers(page, site):
    """While Verity starts, the public link gives a bare 502 page instead of nothing."""
    page.goto(site.url)
    service_worker_ready(page)
    site.server.should_exit = True
    site.thread.join(10)

    class Tunnel(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_error(502)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", int(site.url.rsplit(":", 1)[1])), Tunnel) as tunnel:
        threading.Thread(target=tunnel.serve_forever, daemon=True).start()
        try:
            page.reload()
            expect(page.get_by_role("heading", name="Verity isn't ready yet")).to_be_visible()
        finally:
            tunnel.shutdown()


def test_the_page_says_when_verity_is_still_starting(page, site):
    page.route("**/health", lambda route: route.fulfill(json={
        "status": "ok", "ready": False, "model_server": True, "model_version": "1", "device": "Starting",
        "vector_store": "Qdrant", "storage": "here"}))
    page.goto(site.url)
    expect(page.locator("#health")).to_contain_text("still starting")


def test_the_install_button_shows_only_when_offered_and_can_be_dismissed(page, site):
    offer = """() => {
        const event = new Event("beforeinstallprompt", { cancelable: true });
        event.prompt = () => { window.prompted = true; return Promise.resolve(); };
        event.userChoice = Promise.resolve({ outcome: "accepted" });
        window.dispatchEvent(event); }"""
    page.goto(site.url)
    install = page.get_by_role("button", name="Install app")
    expect(install).to_be_hidden()
    page.evaluate(offer)
    expect(install).to_be_visible()
    install.click()
    expect(install).to_be_hidden()
    assert page.evaluate("window.prompted") is True

    page.evaluate(offer)
    page.get_by_role("button", name="Not now").click()
    expect(install).to_be_hidden()
    page.reload()
    page.evaluate(offer)
    expect(install).to_be_hidden()  # it does not nag


def test_abstaining_and_searching_only_the_ticked_document(page, site):
    page.goto(site.url)
    for name, text in (("first.pdf", "one"), ("second.pdf", "two")):
        add(page, name, pdf_bytes(text=text))
        expect(row(page, name)).to_contain_text("Ready", timeout=15000)

    row(page, "second.pdf").get_by_role("checkbox").check()
    ask(page, "something unknown")

    expect(page.locator(".answer")).to_contain_text("I couldn't answer that")
    expect(page.locator(".answer")).to_contain_text("These pages may help:")
    [(_, documents)] = site.answerer.asked
    assert len(documents) == 1


def test_history_keeps_the_answer_after_the_pdf_is_deleted(page, site):
    page.goto(site.url)
    add(page, "report.pdf", pdf_bytes())
    expect(row(page, "report.pdf")).to_contain_text("Ready", timeout=15000)
    ask(page, "What was revenue?")
    past = page.locator("#history li").filter(has_text="What was revenue?")
    expect(past).to_contain_text("report.pdf")

    row(page, "report.pdf").get_by_role("button").click()
    row(page, "report.pdf").get_by_role("button").click()
    expect(past).to_contain_text("report.pdf (deleted)")
    page.reload()

    past.get_by_role("button").first.click()
    expect(page.locator(".question")).to_contain_text("What was revenue?")
    expect(page.locator(".question time")).to_contain_text("20")  # the date it was asked
    expect(page.locator(".answer")).to_contain_text("Revenue was 5 crore")
    expect(page.locator("#context")).to_contain_text("no longer available")
    expect(page.locator("#viewer-message")).to_contain_text("This PDF is no longer available")

    ask(page, "And the year before?")
    expect(page.locator(".answer").last).to_contain_text("I'm sorry, report.pdf is no longer available")
    assert len(site.answerer.asked) == 1  # the model was not asked

    page.get_by_role("button", name="New chat").click()
    expect(page.locator("#context")).to_be_hidden()
    past.get_by_role("button", name="Delete chat").click()  # first click only arms it
    past.get_by_role("button", name="Delete chat").click()
    expect(page.locator("#history li")).to_have_count(0)


def test_chats_are_separate_and_can_be_switched_between(page, site):
    page.goto(site.url)
    for name, text in (("first.pdf", "one"), ("second.pdf", "two")):
        add(page, name, pdf_bytes(text=text))
        expect(row(page, name)).to_contain_text("Ready", timeout=15000)
    questions = page.locator(".question")

    row(page, "first.pdf").get_by_role("checkbox").check()
    ask(page, "What about the first?")
    expect(page.locator(".answer")).to_contain_text("Revenue was 5 crore")

    page.get_by_role("button", name="New chat").click()
    expect(questions).to_have_count(0)
    expect(page.locator("#viewer-title")).to_have_text("No page open")
    expect(row(page, "first.pdf").get_by_role("checkbox")).not_to_be_checked()
    row(page, "second.pdf").get_by_role("checkbox").check()
    ask(page, "What about the second?")
    expect(page.locator(".answer")).to_contain_text("Revenue was 5 crore")
    ask(page, "And one more?")
    expect(questions).to_have_count(2)

    chats = page.locator("#history li")
    expect(chats).to_have_count(2)
    expect(chats.filter(has_text="the second?")).to_contain_text("2 questions")
    chats.filter(has_text="the first?").get_by_role("button").first.click()
    expect(questions).to_have_count(1)
    expect(questions).to_contain_text("What about the first?")
    expect(row(page, "first.pdf").get_by_role("checkbox")).to_be_checked()
    expect(page.locator("#viewer-source")).to_contain_text("first.pdf")
    first, second, again = (documents for _, documents in site.answerer.asked)
    assert first != second and second == again

    page.reload()  # everything is still there, with each chat's own ticks
    chats.filter(has_text="the second?").get_by_role("button").first.click()
    expect(questions).to_have_count(2)
    expect(row(page, "second.pdf").get_by_role("checkbox")).to_be_checked()
    expect(row(page, "first.pdf").get_by_role("checkbox")).not_to_be_checked()


def test_an_answer_goes_to_the_chat_that_asked_for_it(page, site):
    page.goto(site.url)
    add(page, "report.pdf", pdf_bytes())
    expect(row(page, "report.pdf")).to_contain_text("Ready", timeout=15000)

    site.answerer.release.clear()
    ask(page, "Slow question?")
    expect(page.locator(".answer")).to_contain_text("One moment")
    page.get_by_role("button", name="New chat").click()
    page.get_by_label("Your question").fill("half typed")
    site.answerer.release.set()

    slow = page.locator("#history li").filter(has_text="Slow question?")
    expect(slow).to_have_count(1)
    expect(page.locator(".answer")).to_have_count(0)  # the new chat stays empty
    expect(page.locator("#viewer-title")).to_have_text("No page open")
    slow.get_by_role("button").first.click()
    expect(page.locator(".answer")).to_contain_text("Revenue was 5 crore")
    expect(page.locator("#viewer-title")).to_contain_text("Page 31")
    expect(page.get_by_label("Your question")).to_have_value("")


def test_the_passage_behind_an_answer_is_highlighted_and_scrolled_to(page, site):
    page.goto(site.url)
    text = "\n".join(["Nothing of interest here."] * 38 + ["Total revenue came to 5 crore."])
    add(page, "long.pdf", pdf_bytes(text=text))
    expect(row(page, "long.pdf")).to_contain_text("Ready", timeout=15000)
    ask(page, "What was revenue?")
    note = page.locator("#viewer-note")
    expect(note).to_contain_text("Highlighted")
    expect_page_image(page)
    assert "about=" in page.locator("#viewer-image").get_attribute("src")
    for _ in range(50):
        if page.locator(".viewer-body").evaluate("box => box.scrollTop") > 100:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the viewer did not scroll to the passage")

    page.get_by_role("button", name="Highlighted evidence").click()
    expect(note).to_be_hidden()
    assert "about=" not in page.locator("#viewer-image").get_attribute("src")


def test_a_page_without_the_answers_wording_says_so(page, site):
    page.goto(site.url)
    add(page, "report.pdf", pdf_bytes(text="hello"))
    expect(row(page, "report.pdf")).to_contain_text("Ready", timeout=15000)
    ask(page, "What was revenue?")
    expect(page.locator("#viewer-note")).to_contain_text("I couldn't find matching text")


def test_a_file_that_is_not_a_pdf_is_explained(page, site):
    page.goto(site.url)
    add(page, "notes.pdf", b"just text")
    expect(page.locator("#upload-message")).to_have_text("Not added: only PDF files are accepted")
    expect(page.locator("#documents li")).to_have_count(0)


def test_a_dropped_file_is_uploaded(page, site):
    page.goto(site.url)
    page.evaluate("""(data) => {
        const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
        const transfer = new DataTransfer();
        transfer.items.add(new File([bytes], "dropped.pdf", {type: "application/pdf"}));
        document.getElementById("drop").dispatchEvent(
            new DragEvent("drop", {dataTransfer: transfer, bubbles: true, cancelable: true}));
    }""", base64.b64encode(pdf_bytes()).decode())
    expect(row(page, "dropped.pdf")).to_contain_text("Ready", timeout=15000)


def test_status_checks_do_not_steal_focus(page, site):
    page.clock.install()
    page.goto(site.url)
    add(page, "report.pdf", pdf_bytes())
    for _ in range(30):
        page.clock.run_for(1500)
        if "Ready" in (page.locator("#documents").text_content() or ""):
            break
        time.sleep(0.2)
    box = row(page, "report.pdf").get_by_role("checkbox")
    box.focus()
    page.clock.run_for(25000)  # two more status checks
    expect(box).to_be_focused()


def test_a_narrow_window_has_a_single_scrollbar(page, site):
    page.set_viewport_size({"width": 500, "height": 600})
    page.goto(site.url)
    assert page.evaluate("""() => [".panes", "#messages"].every((s) => {
        const el = document.querySelector(s);
        return el.scrollHeight <= el.clientHeight + 1;
    })""")


@pytest.mark.skipif(os.environ.get("VERITY_E2E") != "1", reason="set VERITY_E2E=1 to run")
def test_the_real_system_end_to_end_without_internet(page, tmp_path):
    port = free_port()
    shutil.copytree(get_settings().data_dir / "models", tmp_path / "models")
    nowhere = "http://127.0.0.1:9"  # any attempt to reach the internet fails at once
    environment = dict(os.environ, DATA_DIR=str(tmp_path), API_PORT=str(port),
                       HTTP_PROXY=nowhere, HTTPS_PROXY=nowhere, ALL_PROXY=nowhere,
                       NO_PROXY="127.0.0.1,localhost")
    environment.pop("HF_HUB_OFFLINE", None)
    log = (tmp_path / "server.log").open("w", encoding="utf-8")
    server = subprocess.Popen([sys.executable, "-B", "-m", "src.api"], cwd=PROJECT_ROOT,
                              env=environment, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(240):
            try:
                if httpx.get(url + "/health", timeout=2).json()["model_server"]:
                    break
            except httpx.HTTPError:
                time.sleep(1)
        else:
            pytest.fail("the server did not start, or Ollama is not running")

        page.goto(url)
        sign_up(page, "owner")
        content = pdf_bytes(text="Acme Limited revenue was 4,321 crore in fiscal 2026.")
        add(page, "acme.pdf", content)
        expect(row(page, "acme.pdf")).to_contain_text("Ready", timeout=180000)

        ask(page, "What was Acme's revenue in fiscal 2026?")
        expect(page.locator(".answer")).to_contain_text("4,321", timeout=180000)
        page.locator(".ref").first.click()
        expect_page_image(page)

        row(page, "acme.pdf").get_by_role("button").click()
        row(page, "acme.pdf").get_by_role("button").click()
        expect(page.locator("#documents li")).to_have_count(0)
    finally:
        server.terminate()
        server.wait(30)
        log.close()
