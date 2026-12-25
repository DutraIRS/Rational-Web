"""The pointer, hover, focus, key, scroll, touch and drag events, in a real browser against a live server."""

import time

import pytest

from rational import App, Component, Drag, I18n, KeyPress, Page, Pointer, Scroll, State, Text, Touch, h, throttle
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser

SEEN: list[tuple[str, object]] = []  # (event, what the handler was given), as the server saw them


def of(name):
    return [payload for event, payload in SEEN if event == name]


class Lab(Component):
    hovered = State(False)
    focused = State("none")

    def pointer(self, p: Pointer):
        SEEN.append(("pointer", p))

    def moved(self, p: Pointer):
        SEEN.append(("move", p))

    def entered(self, p: Pointer):
        SEEN.append(("enter", p))

    def left(self, p: Pointer):
        SEEN.append(("leave", p))

    def hover(self, over: bool):
        SEEN.append(("hover", over))
        self.hovered = over

    def focus(self, value: str):
        SEEN.append(("focus", value))
        self.focused = "in"

    def blur(self, value: str):
        SEEN.append(("blur", value))
        self.focused = "out"

    def keyup(self, key: KeyPress):
        SEEN.append(("keyup", key))

    def scrolled(self, scroll: Scroll):
        SEEN.append(("scroll", scroll))

    def touch(self, touch: Touch):
        SEEN.append(("touch", touch))

    @throttle(0.5)
    def slow(self, p: Pointer):
        SEEN.append(("slow", p))

    def drag(self, d: Drag):
        SEEN.append(("drag", d))

    def over(self, d: Drag):
        SEEN.append(("over", d))

    def drop(self, d: Drag):
        SEEN.append(("drop", d))

    def render(self):
        box = "width:200px;height:120px;border:1px solid gray;margin:8px;"
        return h(
            "div",
            h(
                "div",
                h("div", "child", id="pad-child", style_="width:60px;height:60px;background:#ccc"),
                id="pad",
                style_=box,
                on_pointerdown=self.pointer,
                on_pointerup=self.pointer,
                on_pointermove=self.moved,
            ),
            h(
                "div",
                h("span", "inner", id="inner", style_="display:block;width:60px;height:60px;background:#ccc"),
                Text(f"hovered={self.hovered}", id="hovered"),
                id="outer",
                style_="width:200px;padding:20px;border:1px solid gray;margin:8px;",
                on_hover=self.hover,
                on_pointerenter=self.entered,
                on_pointerleave=self.left,
            ),
            h("input", id="field", aria_label="field", on_focus=self.focus, on_blur=self.blur, on_keyup=self.keyup),
            Text(f"focus={self.focused}", id="focused"),
            h(
                "div",
                h("div", style_="height:2000px"),
                id="scroller",
                style_=box + "overflow:auto",
                on_scroll=self.scrolled,
                on_pointermove=self.moved,
            ),
            h("div", id="slow", style_=box, on_pointermove=self.slow),
            h(
                "div",
                id="touchpad",
                style_=box + "touch-action:none",
                on_touchstart=self.touch,
                on_touchmove=self.touch,
                on_touchend=self.touch,
            ),
            h(
                "div",
                h(
                    "div",
                    "Alpha",
                    id="item-a",
                    drag="a",
                    on_dragstart=self.drag,
                    on_dragend=self.drag,
                    style_="margin:8px;padding:8px;border:1px solid",
                ),
                h("div", "Beta", id="item-b", drag="b", style_="margin:8px;padding:8px;border:1px solid"),
                h(
                    "div",
                    "Zone one",
                    id="zone-1",
                    on_dragover=self.over,
                    on_drop=self.drop,
                    style_="margin:8px;padding:12px;border:1px dashed",
                ),
                h(
                    "div",
                    "Zone two",
                    id="zone-2",
                    on_drop=self.drop,
                    style_="margin:8px;padding:12px;border:1px dashed",
                ),
                h("div", id="zone-3", on_drop=self.drop, style_="margin:8px;padding:12px;border:1px dashed"),  # no name
            ),
            style_="display:flex;flex-wrap:wrap;align-items:flex-start",
        )


# The visitors whose browser asks for Portuguese hear the keyboard drag in it.
PORTUGUESE = {
    "rw.browser.drag_picked_up": "Pegou {item}. Use as setas para escolher onde soltar, Espaço ou Enter para soltar.",
    "rw.browser.drag_over": "{target}, {position} de {total}",
    "rw.browser.drag_choose_first": "Escolha primeiro onde soltar.",
    "rw.browser.drag_dropped": "Soltou {item} em {target}",
    "rw.browser.drag_cancelled": "Cancelado",
    "rw.browser.drag_target": "área de soltar",
}


@pytest.fixture(scope="module")
def app():
    app = App(i18n=I18n({"en": {}, "pt": PORTUGUESE}))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Lab()

    return app


@pytest.fixture(scope="module")
def url(app):
    server, thread, url = serve(app)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def page(browser, url):
    SEEN.clear()
    context = browser.new_context(locale="en-US", viewport={"width": 900, "height": 900})  # whatever the machine's
    page = context.new_page()
    page.errors = collect_errors(page)
    page.goto(url)
    page.evaluate(
        "window.__rw = []; document.addEventListener('rw:error', (e) => window.__rw.push(e.detail.code));"
        "document.addEventListener('rw:offline', () => window.__rw.push('offline'));"
    )
    yield page
    context.close()


def wait_until(page, condition, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if condition():
            return
        page.wait_for_timeout(25)
    raise AssertionError("timed out; the server saw " + repr(SEEN))


def centre(page, selector):
    box = page.locator(selector).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def problems(page):
    return page.evaluate("window.__rw") + page.errors


# -- pointer ------------------------------------------------------------------------------------------


def test_pointer_down_move_and_up_report_where_and_with_which_button(page):
    x, y = centre(page, "#pad")
    box = page.locator("#pad").bounding_box()
    page.mouse.move(x, y)
    page.mouse.down(button="left")
    page.mouse.up(button="left")
    wait_until(page, lambda: len(of("pointer")) == 2 and of("move"))
    down, up = of("pointer")
    assert down.pointer_type == "mouse" and down.button == 0 and down.buttons == 1
    assert up.buttons == 0
    assert abs(down.x - x) < 1 and abs(down.y - y) < 1
    assert abs(down.offset_x - (x - box["x"])) < 1 and down.width == box["width"] and down.height == box["height"]
    assert problems(page) == []


def test_a_modifier_key_is_reported_with_the_pointer(page):
    x, y = centre(page, "#pad")
    page.keyboard.down("Shift")
    page.mouse.click(x, y)
    page.keyboard.up("Shift")
    wait_until(page, lambda: of("pointer"))
    assert of("pointer")[0].shift is True and of("pointer")[0].ctrl is False


def test_pointer_enter_and_leave_are_for_the_element_not_for_its_children(page):
    page.mouse.move(0, 0)
    box = page.locator("#outer").bounding_box()
    page.mouse.move(box["x"] + 5, box["y"] + 5)  # onto the padding of #outer
    wait_until(page, lambda: len(of("enter")) == 1)
    ix, iy = centre(page, "#inner")
    page.mouse.move(ix, iy)  # onto its child: no leave, no second enter
    page.wait_for_timeout(300)
    assert len(of("enter")) == 1 and of("leave") == []
    page.mouse.move(900 - 5, 880)
    wait_until(page, lambda: len(of("leave")) == 1)
    assert len(of("enter")) == 1
    assert problems(page) == []


def test_pointer_events_from_a_touch_say_so(browser, url):
    SEEN.clear()
    context = browser.new_context(has_touch=True, viewport={"width": 900, "height": 900})
    page = context.new_page()
    page.goto(url)
    x, y = centre(page, "#pad")
    page.touchscreen.tap(x, y)
    wait_until(page, lambda: of("pointer"))
    assert {p.pointer_type for p in of("pointer")} == {"touch"}
    context.close()


# -- hover --------------------------------------------------------------------------------------------


def test_hover_is_true_on_entering_and_false_on_leaving_once(page):
    page.mouse.move(0, 0)
    box = page.locator("#outer").bounding_box()
    page.mouse.move(box["x"] + 5, box["y"] + 5)
    wait_until(page, lambda: of("hover") == [True])
    playwright.expect(page.locator("#hovered")).to_have_text("hovered=True")
    page.mouse.move(*centre(page, "#inner"))  # a child of the element
    page.mouse.move(box["x"] + 8, box["y"] + 8)
    page.wait_for_timeout(300)
    assert of("hover") == [True]
    page.mouse.move(880, 880)
    wait_until(page, lambda: of("hover") == [True, False])
    playwright.expect(page.locator("#hovered")).to_have_text("hovered=False")


def test_a_tap_does_not_hover(browser, url):
    SEEN.clear()
    context = browser.new_context(has_touch=True, viewport={"width": 900, "height": 900})
    page = context.new_page()
    page.goto(url)
    page.touchscreen.tap(*centre(page, "#outer"))
    page.wait_for_timeout(500)
    assert of("hover") == []
    context.close()


# -- focus and key up ---------------------------------------------------------------------------------


def test_focus_pairs_with_blur_and_key_up_with_key_down(page):
    page.locator("#field").focus()
    wait_until(page, lambda: of("focus") == [""])
    playwright.expect(page.locator("#focused")).to_have_text("focus=in")
    page.keyboard.down("Shift")
    page.keyboard.press("a")
    page.keyboard.up("Shift")
    wait_until(page, lambda: len(of("keyup")) == 2)
    a, shift = of("keyup")
    assert a.key == "a" and a.code == "KeyA" and a.shift is True and a.repeat is False
    assert shift.key == "Shift" and shift.shift is False
    assert page.locator("#field").input_value() == "a"
    page.keyboard.press("Tab")
    wait_until(page, lambda: of("blur") == ["a"])
    playwright.expect(page.locator("#focused")).to_have_text("focus=out")
    assert problems(page) == []


# -- scroll -------------------------------------------------------------------------------------------


def test_scroll_reports_the_position_and_the_last_position_is_never_lost(page):
    page.mouse.move(*centre(page, "#scroller"))
    for _ in range(12):
        page.mouse.wheel(0, 40)
        page.wait_for_timeout(10)
    page.wait_for_timeout(400)
    top = page.evaluate("document.getElementById('scroller').scrollTop")
    assert top > 0
    wait_until(page, lambda: of("scroll") and of("scroll")[-1].top == top)
    last = of("scroll")[-1]
    assert last.content_height == 2000 + 0 and last.view_height == page.evaluate(
        "document.getElementById('scroller').clientHeight"
    )
    assert len(of("scroll")) < 12  # sent in batches, not one for each tick of the wheel
    assert problems(page) == []


def test_scrolling_the_page_does_not_send_an_element_scroll(page):
    page.evaluate("document.body.style.minHeight = '3000px'")
    page.mouse.move(850, 850)
    page.mouse.wheel(0, 300)
    wait_until(page, lambda: page.evaluate("window.scrollY") > 0)
    page.wait_for_timeout(300)
    assert of("scroll") == []


# -- touch --------------------------------------------------------------------------------------------


class Finger:
    """One finger on a touch screen: real touch input in Chromium; in the other engines, which take no touch
    input from a test, the touch events a finger makes, dispatched on the element."""

    def __init__(self, browser, context, page, selector):
        self.target = page.locator(selector)
        self.cdp = context.new_cdp_session(page) if browser.browser_type.name == "chromium" else None

    def touch(self, phase, x, y):
        if self.cdp is not None:
            kind = {"start": "touchStart", "move": "touchMove", "end": "touchEnd"}[phase]
            points = [] if phase == "end" else [{"x": x, "y": y, "id": 3}]
            self.cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
        else:
            point = [{"identifier": 3, "clientX": x, "clientY": y}]
            down = [] if phase == "end" else point
            self.target.dispatch_event(
                f"touch{phase}", {"touches": down, "targetTouches": down, "changedTouches": point}
            )


def test_touch_start_move_and_end_carry_the_fingers(browser, url):
    SEEN.clear()
    context = browser.new_context(has_touch=True, viewport={"width": 900, "height": 900})
    page = context.new_page()
    page.goto(url)
    x, y = centre(page, "#touchpad")
    finger = Finger(browser, context, page, "#touchpad")
    finger.touch("start", x, y)
    for step in range(1, 6):
        finger.touch("move", x + step * 5, y)
        page.wait_for_timeout(30)
    finger.touch("end", x + 25, y)
    wait_until(page, lambda: len(of("touch")) >= 3 and of("touch")[-1].touches == [])
    first, *_, last = of("touch")
    assert [t.x for t in first.touches] == [pytest.approx(x, abs=1)]
    assert first.changed[0].id == first.touches[0].id
    assert last.touches == [] and last.changed[0].x == pytest.approx(x + 25, abs=1)  # the move before it was not lost
    context.close()


def test_touch_events_are_not_sent_for_a_mouse(page):
    page.mouse.click(*centre(page, "#touchpad"))
    page.wait_for_timeout(300)
    assert of("touch") == []


# -- sending rate -------------------------------------------------------------------------------------


def test_a_moving_pointer_never_trips_the_servers_rate_limit(page):
    """Default limits (40 at once, then 20 a second): a pointer and a wheel at full speed for three seconds."""
    box = page.locator("#scroller").bounding_box()
    page.mouse.move(box["x"] + 10, box["y"] + 10)
    started = time.time()
    i = 0
    # At least three seconds and a hundred moves (WebKit's wheel is slow to drive): the browser sees far more
    # events than the server should.
    while time.time() - started < 3 or i <= 100:
        page.mouse.move(box["x"] + 10 + i % 150, box["y"] + 10 + i % 80)
        if i % 5 == 0:
            page.mouse.wheel(0, 3)
        i += 1
    elapsed = time.time() - started
    page.wait_for_timeout(600)
    sent = len(of("scroll")) + len(of("move"))
    assert sent <= elapsed * 20, f"{sent} events in {elapsed:.1f} seconds"
    assert [code for code in page.evaluate("window.__rw") if code in ("rate_limited", "offline")] == []
    assert page.errors == []
    # and the newest scroll position arrived
    top = page.evaluate("document.getElementById('scroller').scrollTop")
    assert of("scroll")[-1].top == top


def test_a_handler_can_ask_for_a_slower_rate(page):
    box = page.locator("#slow").bounding_box()
    started = time.time()
    i = 0
    while time.time() - started < 2.2:
        page.mouse.move(box["x"] + 10 + i % 150, box["y"] + 10 + i % 80)
        i += 1
    page.wait_for_timeout(700)
    assert 2 <= len(of("slow")) <= 7  # every half second, and the last one
    last = of("slow")[-1]
    assert abs(last.x - (box["x"] + 10 + (i - 1) % 150)) < 1


def test_streamed_events_do_not_show_a_busy_indicator(page):
    page.evaluate(
        "window.__busy = 0;"
        "new MutationObserver(() => { if (document.documentElement.hasAttribute('data-rw-busy')) window.__busy++; })"
        ".observe(document.documentElement, {attributes: true})"
    )
    box = page.locator("#pad").bounding_box()
    for i in range(30):
        page.mouse.move(box["x"] + 10 + i, box["y"] + 10)
        page.wait_for_timeout(20)
    page.wait_for_timeout(300)
    assert of("move")
    assert page.evaluate("window.__busy") == 0


# -- drag and drop ------------------------------------------------------------------------------------


def test_a_dragged_item_is_dropped_with_its_identity(page):
    page.drag_and_drop("#item-a", "#zone-2")
    wait_until(page, lambda: of("drop") and len(of("drag")) == 2)
    (drop,) = of("drop")
    assert drop.item == "a" and drop.keyboard is False
    start, end = of("drag")
    assert start.item == "a" and start.dropped is None
    assert end.item == "a" and end.dropped is True
    zone = page.locator("#zone-2").bounding_box()
    # Firefox's layout units round differently in the page and in Playwright's bounding box (93.11667 / 93.1167).
    assert 0 <= drop.offset_x <= zone["width"] and drop.width == pytest.approx(zone["width"], abs=0.01)
    assert page.locator("[data-rw-drop-over]").count() == 0  # the highlight is gone
    assert problems(page) == []


def test_once_a_drag_ends_out_of_the_page_a_file_dropped_later_has_no_item(page):
    """The element picked up is replaced while it is dragged, so its dragend never reaches the document."""
    source = page.locator("#item-a").bounding_box()
    pad = page.locator("#pad").bounding_box()
    page.mouse.move(source["x"] + 5, source["y"] + 5)
    page.mouse.down()
    page.mouse.move(pad["x"] + 20, pad["y"] + 20, steps=8)
    wait_until(page, lambda: of("drag"))
    page.evaluate("const a = document.getElementById('item-a'); a.replaceWith(a.cloneNode(true))")
    page.mouse.up()
    page.evaluate(
        """() => {
            const zone = document.getElementById('zone-1'), files = new DataTransfer();
            files.items.add(new File(['hello'], 'notes.txt', {type: 'text/plain'}));
            for (const type of ['dragenter', 'dragover', 'drop']) {
                zone.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer: files}));
            }
        }"""
    )
    wait_until(page, lambda: of("drop"))
    assert of("drop")[0].item is None
    assert problems(page) == []


def test_dragging_over_a_drop_target_marks_it_for_css_and_reports_dragover(page):
    source = page.locator("#item-b").bounding_box()
    zone = page.locator("#zone-1").bounding_box()
    page.mouse.move(source["x"] + 5, source["y"] + 5)
    page.mouse.down()
    page.mouse.move(zone["x"] + 20, zone["y"] + 10, steps=8)
    playwright.expect(page.locator("#zone-1")).to_have_attribute("data-rw-drop-over", "")
    playwright.expect(page.locator("#item-b")).to_have_attribute("data-rw-dragging", "")
    wait_until(page, lambda: of("over"))
    assert of("over")[0].item == "b"
    page.mouse.up()
    page.wait_for_timeout(200)
    assert page.locator("[data-rw-drop-over], [data-rw-dragging]").count() == 0


def test_a_drop_outside_any_target_is_not_dropped(page):
    page.drag_and_drop("#item-a", "#pad")
    wait_until(page, lambda: len(of("drag")) == 2)
    assert of("drop") == [] and of("drag")[1].dropped is False


def test_the_keyboard_can_pick_up_move_and_drop(page):
    page.locator("#item-a").focus()
    page.keyboard.press("Space")
    wait_until(page, lambda: of("drag"))
    playwright.expect(page.locator("#rw-announcer")).to_contain_text("Picked up Alpha")
    assert page.locator("#item-a").get_attribute("data-rw-dragging") == ""
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    playwright.expect(page.locator("#zone-2")).to_have_attribute("data-rw-drop-over", "")
    playwright.expect(page.locator("#rw-announcer")).to_contain_text("Zone two")
    # The theme shows where it would land and what is being moved, for those who see the page.
    assert page.locator("#zone-2").evaluate("(el) => getComputedStyle(el).outlineStyle") == "dashed"
    assert page.locator("#item-a").evaluate("(el) => getComputedStyle(el).opacity") == "0.6"
    page.keyboard.press("Enter")
    wait_until(page, lambda: of("drop") and len(of("drag")) == 2)
    drop = of("drop")[0]
    assert drop.item == "a" and drop.keyboard is True
    assert of("drag")[1].dropped is True and of("drag")[1].keyboard is True
    playwright.expect(page.locator("#rw-announcer")).to_contain_text("Dropped Alpha on Zone two")
    assert page.locator("[data-rw-drop-over], [data-rw-dragging]").count() == 0
    assert problems(page) == []


def test_escape_puts_it_back_and_nothing_is_dropped(page):
    page.locator("#item-a").focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Escape")
    wait_until(page, lambda: len(of("drag")) == 2)
    assert of("drop") == [] and of("drag")[1].dropped is False
    playwright.expect(page.locator("#rw-announcer")).to_have_text("Cancelled")


def test_letting_go_before_choosing_a_place_asks_for_one(page):
    page.locator("#item-a").focus()
    page.keyboard.press("Space")
    page.keyboard.press("Space")
    playwright.expect(page.locator("#rw-announcer")).to_contain_text("Choose a place")
    assert of("drop") == []
    page.keyboard.press("Tab")  # moving on cancels
    wait_until(page, lambda: len(of("drag")) == 2)


def test_a_drop_target_without_a_name_is_announced_as_a_drop_target(page):
    page.locator("#item-a").focus()
    page.keyboard.press("Space")
    for _ in range(3):
        page.keyboard.press("ArrowDown")
    playwright.expect(page.locator("#rw-announcer")).to_have_text("drop target, 3 of 3")
    page.keyboard.press("Escape")


def test_the_keyboard_drag_is_announced_in_the_visitors_language(browser, url):
    context = browser.new_context(locale="pt-BR", viewport={"width": 900, "height": 900})
    page = context.new_page()
    errors = collect_errors(page)
    page.goto(url)
    said = page.locator("#rw-announcer")
    page.locator("#item-a").focus()
    page.keyboard.press("Space")
    playwright.expect(said).to_have_text(
        "Pegou Alpha. Use as setas para escolher onde soltar, Espaço ou Enter para soltar."
    )
    page.keyboard.press("Space")
    playwright.expect(said).to_have_text("Escolha primeiro onde soltar.")
    page.keyboard.press("ArrowDown")
    playwright.expect(said).to_have_text("Zone one, 1 de 3")  # the names come from the page, as written
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    playwright.expect(said).to_have_text("área de soltar, 3 de 3")
    page.keyboard.press("Escape")
    playwright.expect(said).to_have_text("Cancelado")
    page.keyboard.press("Space")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    playwright.expect(said).to_have_text("Soltou Alpha em Zone one")
    assert errors == []
    context.close()


# -- without the script ------------------------------------------------------------------------------


def test_the_page_renders_and_reads_the_same_without_javascript(browser, url):
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.goto(url)
    assert page.locator("#item-a").get_attribute("draggable") == "true"
    assert page.locator("#item-a").get_attribute("tabindex") == "0"
    playwright.expect(page.locator("#hovered")).to_have_text("hovered=False")
    context.close()
