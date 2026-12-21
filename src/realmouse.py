"""Lowest-level DOM clicking via CDP Input.dispatchMouseEvent.

Why this exists
---------------
On some portals a one-time token is bound to a *trusted* user gesture. DOM
``element.click()``/``dispatchEvent`` yields ``isTrusted: false`` and the server
rejects the follow-up request (HTTP 400, blank iframe). Playwright's high-level
``locator.click()`` performs actionability checks / scrolling and, on this
site, can also end up rejected or mis-targeted. Dispatching raw input events
through CDP produces the full native sequence with ``isTrusted: true``:

    mouseMoved (human-like approach) -> mousePressed -> mouseReleased
    -> pointerdown -> mousedown -> pointerup -> mouseup -> click

That is the same trusted gesture a physical mouse produces. Coordinates are
computed from the element's real rendered rect (getBoundingClientRect) plus the
offset of every ancestor iframe up to the top window; Playwright's
``bounding_box()`` must NOT be used here because for iframe elements it is
relative to the frame DOCUMENT (includes scroll offset) rather than the
rendered viewport.

Hard rule for this project: EVERY interaction must be isTrusted=true.
There is deliberately NO fallback to element.click()/locator.click() here.
If a trusted click cannot be delivered, the caller gets an explicit error
instead of a silent isTrusted=false click that the portal would reject.
"""

from __future__ import annotations

import time
from typing import Any

# Compute the top-level viewport point AND self-check, inside the element's own
# frame, that the element's center really resolves to the target (or a child).
# A failed hit means the computed coordinates land on an overlay / wrong spot;
# clicking there would silently activate something else.
_HIT_JS = """e => {
    const r = e.getBoundingClientRect();
    if (!r || r.width <= 0 || r.height <= 0) {
        return {x: 0, y: 0, lx: 0, ly: 0, w: r ? r.width : 0, h: r ? r.height : 0,
                hit: false, reason: 'zero-size', tag: e.tagName || '', id: e.id || ''};
    }
    const lx = r.x + r.width / 2;
    const ly = r.y + r.height / 2;
    let hitEl = null;
    try { hitEl = document.elementFromPoint(lx, ly); } catch (err) {}
    const hit = !!hitEl && (hitEl === e || e.contains(hitEl));
    // Accumulate every ancestor iframe offset up to the top window.
    let x = lx, y = ly, win = window, guard = 0;
    const chain = [];
    while (win !== win.top && guard++ < 12) {
        const fe = win.frameElement;
        if (!fe) break;
        const fr = fe.getBoundingClientRect();
        chain.push({id: fe.id || '', src: (fe.getAttribute('src') || '').slice(0, 90),
                    x: Math.round(fr.x), y: Math.round(fr.y),
                    w: Math.round(fr.width), h: Math.round(fr.height)});
        x += fr.x;
        y += fr.y;
        win = win.parent;
    }
    return {x: x, y: y, lx: lx, ly: ly, w: r.width, h: r.height,
            hit: hit, hitTag: hitEl ? (hitEl.tagName || '') : '',
            hitId: hitEl ? (hitEl.id || '') : '',
            tag: e.tagName || '', id: e.id || '', chain: chain};
}"""


def hit_info(locator: Any) -> dict[str, Any]:
    """Return top-viewport point plus an in-frame hit self-check."""
    return locator.evaluate(_HIT_JS)


def viewport_point(locator: Any) -> tuple[float, float]:
    """Return the element center in TOP-level viewport coordinates.

    Walks up ``window.frameElement`` so nested iframes are handled. Kept as a
    simple tuple for backward compatibility with older debug scripts.
    """
    info = hit_info(locator)
    return float(info["x"]), float(info["y"])


class TrustedClickError(RuntimeError):
    """A trusted click could not be delivered; never fall back to untrusted."""


def cdp_click_locator(
    page: Any,
    locator: Any,
    *,
    hover: float = 0.10,
    require_hit: bool = True,
    approach_steps: int = 5,
) -> tuple[float, float]:
    """Click an element with raw CDP input events (isTrusted=true).

    ``page`` must be the top-level Page; ``locator`` may live in any frame.
    Returns the viewport point that was clicked. Raises ``TrustedClickError``
    when a real hit cannot be guaranteed -- it never degrades to an untrusted
    DOM click.
    """
    info = hit_info(locator)
    x, y = float(info["x"]), float(info["y"])

    if float(info["w"]) <= 0 or float(info["h"]) <= 0:
        raise TrustedClickError(
            f"元素尺寸为 0，无法可信点击：<{info['tag']}#{info['id']}>；"
            "可能未显示、被视口剔除或尚未渲染"
        )
    if require_hit and not info.get("hit"):
        raise TrustedClickError(
            f"命中自检失败：中心点 ({info['lx']:.0f},{info['ly']:.0f}) 命中的是 "
            f"<{info.get('hitTag')}#{info.get('hitId')}>，目标是 <{info['tag']}#{info['id']}>；"
            f"可能被遮挡或 iframe 偏移计算异常（链：{info.get('chain')}）"
        )

    cdp = page.context.new_cdp_session(page)
    try:
        def dispatch(event_type: str, **kwargs: Any) -> None:
            payload: dict[str, Any] = {"type": event_type, "x": x, "y": y, "pointerType": "mouse"}
            payload.update(kwargs)
            try:
                cdp.send("Input.dispatchMouseEvent", payload)
            except Exception:
                # Older CDP builds reject pointerType; retry without it. The
                # event is still a real trusted mouse input in either case.
                payload.pop("pointerType", None)
                cdp.send("Input.dispatchMouseEvent", payload)

        # Human-like approach: move in a few steps so hover/mouseover handlers
        # (common on these portals' tree nodes and buttons) really fire.
        sx, sy = x - 36.0, y - 24.0
        dispatch("mouseMoved", x=sx, y=sy)
        for step in range(1, max(1, approach_steps) + 1):
            dispatch(
                "mouseMoved",
                x=sx + (x - sx) * step / max(1, approach_steps),
                y=sy + (y - sy) * step / max(1, approach_steps),
            )
            time.sleep(0.02)
        dispatch("mouseMoved", x=x, y=y)
        if hover:
            time.sleep(hover)
        dispatch("mousePressed", button="left", buttons=1, clickCount=1)
        time.sleep(0.06)
        dispatch("mouseReleased", button="left", buttons=0, clickCount=1)
        return x, y
    finally:
        # Never leak CDP sessions across the many clicks of a full run.
        try:
            cdp.detach()
        except Exception:
            pass


def cdp_move_to(page: Any, x: float, y: float) -> None:
    """Move the virtual mouse to a viewport point (useful before a click)."""
    cdp = page.context.new_cdp_session(page)
    try:
        try:
            cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "pointerType": "mouse"})
        except Exception:
            cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    finally:
        try:
            cdp.detach()
        except Exception:
            pass
