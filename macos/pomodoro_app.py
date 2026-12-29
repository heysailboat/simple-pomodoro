#!/usr/bin/env python3
"""Pomodoro Sequence: native macOS app (PyObjC / AppKit, no Tk).

Run:   python3 pomodoro_app.py            (add --hidden to start menu-bar-only)
Needs: pip install -r requirements.txt

Layout of the code
    pomodoro_engine.py   timer logic, no UI (tested)
    pomodoro_store.py    presets / settings / state on disk (tested)
    pomodoro_layout.py   pure geometry helpers (tested)
    pomodoro_system.py   notifications, launch at login
    pomodoro_app.py      this file: everything that touches AppKit
"""

from __future__ import annotations

import argparse
import fcntl
import logging
import logging.handlers
import math
import os
import signal
import sys
import time
from typing import Callable, Dict, List, Optional

import objc
from AppKit import (
    NSAccessibilityButtonRole, NSAccessibilityCheckBoxRole, NSAccessibilityRadioButtonRole, NSAlert, NSAlertFirstButtonReturn, NSAppearance, NSAppearanceNameAqua, NSAppearanceNameDarkAqua,
    NSApplication, NSApplicationActivationPolicyAccessory, NSApplicationActivationPolicyRegular,
    NSAttributedString, NSBackingStoreBuffered, NSBezierPath, NSColor, NSEvent,
    NSEventMaskLeftMouseDown, NSEventMaskRightMouseDown,
    NSEventMaskLeftMouseUp, NSEventMaskRightMouseUp, NSEventModifierFlagCommand, NSEventModifierFlagControl,
    NSEventModifierFlagOption, NSEventModifierFlagShift, NSEventTypeRightMouseUp, NSFloatingWindowLevel, NSFocusRingTypeNone, NSFont, NSFontAttributeName,
    NSFontWeightMedium, NSFontWeightRegular, NSForegroundColorAttributeName, NSImage, NSImageLeft,
    NSKernAttributeName, NSLineBreakByTruncatingTail, NSMenu, NSMenuItem, NSMinYEdge, NSNoBorder, NSNormalWindowLevel, NSPopover, NSPopoverBehaviorTransient,
    NSScrollView, NSSound, NSStatusBar, NSText,
    NSTextAlignmentRight, NSTextField, NSVariableStatusItemLength, NSView, NSViewController, NSWindow,
    NSWindowStyleMaskClosable, NSWindowStyleMaskFullSizeContentView, NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskResizable, NSWindowStyleMaskTitled, NSWindowTitleHidden,
)
from Foundation import (
    NSActivityUserInitiatedAllowingIdleSystemSleep, NSBundle, NSMakePoint, NSMakeRect, NSMakeSize, NSObject,
    NSPointInRect, NSProcessInfo, NSRunLoop,
    NSRunLoopCommonModes, NSTimer,
)
from PyObjCTools.AppHelper import callAfter

from pomodoro_engine import (
    FINISHED, IDLE, PAUSED, RUNNING, Block, Engine, Event, format_clock, format_minutes,
)
from pomodoro_layout import strip_layout
from pomodoro_store import THEMES, default_state_path, load_state, save_state, upsert_preset
from pomodoro_system import Notifier, login_item_enabled, login_item_supported, set_login_item

APP_NAME = "Pomodoro Sequence"
LOG_PATH = os.path.expanduser("~/Library/Logs/Pomodoro Sequence.log")
log = logging.getLogger("pomodoro")

# ============================================================================ look & feel

PALETTES: Dict[str, Dict[str, str]] = {
    "light": dict(paper="#F4F2EE", ink="#111111", mute="#6B675F", rule="#D8D4CA", outline="#B9B4A8",
                  accent="#D9482F", accent_press="#B93B25", on_accent="#FFFFFF"),
    "dark": dict(paper="#151515", ink="#F1EEE7", mute="#8F8B83", rule="#2F2E2B", outline="#55524C",
                 accent="#EE5B3E", accent_press="#D44A2E", on_accent="#FFFFFF"),
}
_color_cache: Dict[tuple, object] = {}
_font_cache: Dict[tuple, object] = {}


def hex_color(value: str, alpha: float = 1.0):
    value = value.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


def get_color(dark: bool, key: str):
    cache_key = (dark, key)
    if cache_key not in _color_cache:
        _color_cache[cache_key] = hex_color(PALETTES["dark" if dark else "light"][key])
    return _color_cache[cache_key]


def is_dark(view) -> bool:
    try:
        name = view.effectiveAppearance().bestMatchFromAppearancesWithNames_(
            [NSAppearanceNameAqua, NSAppearanceNameDarkAqua])
        return str(name) == str(NSAppearanceNameDarkAqua)
    except Exception:
        return False


def font(size: float, weight: str = "regular"):
    """Helvetica Neue ships with macOS and is the right voice for Swiss layouts."""
    key = (round(size, 2), weight)
    if key not in _font_cache:
        face = {"regular": "HelveticaNeue", "medium": "HelveticaNeue-Medium", "bold": "HelveticaNeue-Bold"}[weight]
        f = NSFont.fontWithName_size_(face, size)
        if f is None:
            f = NSFont.systemFontOfSize_weight_(size, NSFontWeightMedium if weight != "regular" else NSFontWeightRegular)
        _font_cache[key] = f
    return _font_cache[key]


def _attrs(f, color=None, kern: float = 0.0) -> dict:
    attrs = {NSFontAttributeName: f}
    if color is not None:
        attrs[NSForegroundColorAttributeName] = color
    if kern:
        attrs[NSKernAttributeName] = kern
    return attrs


def text_size(text: str, f, kern: float = 0.0):
    size = NSAttributedString.alloc().initWithString_attributes_(text, _attrs(f, None, kern)).size()
    return size.width, size.height


def draw_text(text: str, x: float, y: float, f, color, kern: float = 0.0, align: str = "left"):
    """Draw with (x, y) as the top-left of the text box (views here are flipped)."""
    astr = NSAttributedString.alloc().initWithString_attributes_(text, _attrs(f, color, kern))
    size = astr.size()
    if align == "right":
        x -= size.width
    astr.drawAtPoint_(NSMakePoint(x, y))
    return size.width, size.height


def fit_text(text: str, f, max_width: float) -> str:
    if max_width <= 0 or text_size(text, f)[0] <= max_width:
        return text
    while len(text) > 1 and text_size(text + "…", f)[0] > max_width:
        text = text[:-1]
    return text + "…"


def fill_rect(x: float, y: float, w: float, h: float, color) -> None:
    color.set()
    NSBezierPath.fillRect_(NSMakeRect(x, y, w, h))


def stroke_rect(x: float, y: float, w: float, h: float, color, width: float = 1.0) -> None:
    color.set()
    path = NSBezierPath.bezierPathWithRect_(NSMakeRect(x + 0.5, y + 0.5, w - 1, h - 1))
    path.setLineWidth_(width)
    path.stroke()


# ============================================================================ small views


class FlippedView(NSView):
    def isFlipped(self):
        return True


class FlatButton(NSView):
    """Sharp-cornered, flat, custom-drawn button. Styles: primary, outline, text, solid."""

    def initWithFrame_(self, frame):
        self = objc.super(FlatButton, self).initWithFrame_(frame)
        if self is None:
            return None
        self._label = ""
        self._style = "outline"
        self._callback = None
        self._pressed = False
        self._fontSize = 11.0
        self._enabled = True
        self._align = "center"
        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_(NSAccessibilityButtonRole)
        return self

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDownCanMoveWindow(self):
        return False  # a click on a button must not begin a window drag

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        self.setPressed(self._enabled)

    def mouseDragged_(self, event):  # sliding off the button cancels, sliding back re-arms, like a native one
        self.setPressed(self._enabled and self.eventInside(event))

    def mouseUp_(self, event):
        fire = self._pressed and self.eventInside(event)
        self.setPressed(False)
        if fire:
            self.fire()

    def accessibilityPerformPress(self):
        if not self._enabled:
            return False
        self.fire()
        return True

    @objc.python_method
    def eventInside(self, event) -> bool:
        return bool(NSPointInRect(self.convertPoint_fromView_(event.locationInWindow(), None), self.bounds()))

    @objc.python_method
    def setPressed(self, pressed: bool):
        if pressed != self._pressed:
            self._pressed = pressed
            self.setNeedsDisplay_(True)

    @objc.python_method
    def fire(self):
        if self._callback is not None:
            try:
                self._callback()
            except Exception:
                log.exception("button callback failed (%s)", self._label)

    def drawRect_(self, rect):
        dark = is_dark(self)
        b = self.bounds()
        w, h = b.size.width, b.size.height
        if self._style == "primary":
            get_color(dark, "accent_press" if self._pressed else "accent").set()
            NSBezierPath.fillRect_(b)
            fg = get_color(dark, "on_accent")
        elif self._style == "outline":
            if self._pressed:
                fill_rect(0, 0, w, h, get_color(dark, "rule"))
            stroke_rect(0, 0, w, h, get_color(dark, "ink"))
            fg = get_color(dark, "ink")
        elif self._style == "solid":
            fill_rect(0, 0, w, h, get_color(dark, "ink"))
            fg = get_color(dark, "paper")
        else:
            fg = get_color(dark, "ink" if self._pressed else "mute")
        weight = "medium" if self._style == "text" else "bold"
        f = font(self._fontSize, weight)
        kern = 0.6
        tw, th = text_size(self._label, f, kern)
        tw -= kern  # letter-spacing also trails the last character
        x = w - tw if self._align == "right" else (w - tw) / 2.0
        draw_text(self._label, x, (h - th) / 2.0, f, fg, kern)

    @objc.python_method
    def configure(self, label: str, style: str, callback: Optional[Callable[[], None]], font_size: float = 11.0):
        self._label = label
        self._style = style
        self._callback = callback
        self._fontSize = font_size
        self.setAccessibilityLabel_(label)
        self.setNeedsDisplay_(True)

    @objc.python_method
    def setLabel(self, label: str):
        if label != self._label:
            self._label = label
            self.setAccessibilityLabel_(label)
            self.setNeedsDisplay_(True)

    @objc.python_method
    def setStyle(self, style: str):
        if style != self._style:
            self._style = style
            self.setNeedsDisplay_(True)


class FlatSwitch(FlatButton):
    """Square checkbox in the app's own palette. The callback receives the new value."""

    def drawRect_(self, rect):
        dark = is_dark(self)
        h = self.bounds().size.height
        box, y = 13.0, (h - 13.0) / 2.0
        ink = get_color(dark, "ink" if self._enabled else "outline")
        stroke_rect(0, y, box, box, ink)
        if self._on:
            fill_rect(3, y + 3, box - 6, box - 6, get_color(dark, "accent" if self._enabled else "outline"))
        elif self._pressed:
            fill_rect(3, y + 3, box - 6, box - 6, get_color(dark, "rule"))
        f = font(self._fontSize)
        draw_text(self._label, box + 7, (h - text_size(self._label, f)[1]) / 2.0, f,
                  ink if self._enabled else get_color(dark, "mute"))

    @objc.python_method
    def fire(self):
        self.setOn(not self._on)
        try:
            self._callback(self._on)
        except Exception:
            log.exception("switch callback failed (%s)", self._label)

    @objc.python_method
    def setOn(self, on: bool):
        self._on = bool(on)
        self.setAccessibilityValue_(1 if self._on else 0)
        self.setNeedsDisplay_(True)

    @objc.python_method
    def setEnabledFlag(self, enabled: bool):
        self._enabled = bool(enabled)
        self.setAccessibilityEnabled_(self._enabled)
        self.setNeedsDisplay_(True)


def make_button(frame, label, style, callback, font_size: float = 11.0, align: str = "center",
                hint: str = "") -> FlatButton:
    """hint: tooltip and VoiceOver name, for buttons whose label is only a symbol."""
    btn = FlatButton.alloc().initWithFrame_(frame)
    btn._align = align
    btn.configure(label, style, callback, font_size)
    if hint:
        btn.setToolTip_(hint)
        btn.setAccessibilityLabel_(hint)
    return btn


def make_switch(label: str, callback) -> FlatSwitch:
    sw = FlatSwitch.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 22))
    sw.configure(label, "text", callback, 11.0)
    sw.setAccessibilityRole_(NSAccessibilityCheckBoxRole)
    sw.setOn(False)
    return sw


def make_field(frame, text: str, size: float = 13.0, align=None) -> NSTextField:
    field = NSTextField.alloc().initWithFrame_(frame)
    field.setStringValue_(text)
    field.setBezeled_(False)
    field.setBordered_(False)
    field.setDrawsBackground_(False)
    field.setFocusRingType_(NSFocusRingTypeNone)
    field.setFont_(font(size))
    field.setEditable_(True)
    field.setSelectable_(True)
    if align is not None:
        field.setAlignment_(align)
    try:
        cell = field.cell()
        cell.setSendsActionOnEndEditing_(True)
        cell.setScrollable_(True)
        cell.setUsesSingleLineMode_(True)
        cell.setLineBreakMode_(NSLineBreakByTruncatingTail)  # long names end in "…" instead of a hard cut
    except Exception:
        log.exception("text field cell tweaks failed (harmless)")
    return field


def baseline_top(field, baseline: float) -> float:
    """y at which to place a field so that its text sits on `baseline` (superview coordinates)."""
    try:
        offset = float(field.firstBaselineOffsetFromTop())
    except Exception:
        offset = 0.0
    if not 8.0 <= offset <= 20.0:
        offset = 15.0  # typical for a 22 pt high field with 13 pt text
    return round(baseline - offset)


# ============================================================================ timer panel
# One class, two uses: the menu-bar popover (compact) and the left half of the window.

STATUS_LABEL = {IDLE: "READY", RUNNING: "RUNNING", PAUSED: "PAUSED", FINISHED: "DONE"}
TOGGLE_LABEL = {IDLE: "Start", RUNNING: "Pause", PAUSED: "Resume", FINISHED: "Restart"}


class TimerPanelView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(TimerPanelView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._engine = None
        self._compact = True
        self._margin = 20.0
        self._topInset = 0.0
        self._buttons = {}
        return self

    def isFlipped(self):
        return True

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)

    def setFrameSize_(self, size):
        objc.super(TimerPanelView, self).setFrameSize_(size)
        self.relayout()

    def drawRect_(self, rect):
        e = self._engine
        if e is None:
            return
        dark = is_dark(self)

        def col(key):
            return get_color(dark, key)

        w = self.bounds().size.width
        m = self._margin
        inner = w - 2 * m
        fill_rect(0, 0, w, self.bounds().size.height, col("paper"))

        y = m + self._topInset
        draw_text("POMODORO", m, y, font(10, "bold"), col("ink"), 1.6)
        status_color = col("accent") if e.state == RUNNING else col("mute")
        draw_text(STATUS_LABEL[e.state], w - m, y, font(10, "bold"), status_color, 1.6, "right")
        fill_rect(m, y + 20, inner, 1, col("rule"))

        y += 34
        total = "∞" if e.cycles_total == 0 else str(e.cycles_total)
        shown_cycle = e.cycle_number if e.cycles_total == 0 else min(e.cycle_number, e.cycles_total)
        cycle_text = f"Cycle {shown_cycle} / {total}"
        cycle_font = font(11)
        cw = text_size(cycle_text, cycle_font)[0]
        name_font = font(15, "bold")
        draw_text(fit_text(e.current.name, name_font, inner - cw - 14), m, y, name_font, col("ink"))
        draw_text(cycle_text, w - m, y + 2, cycle_font, col("mute"), 0.0, "right")

        y += 28
        clock = format_clock(e.remaining())
        big = w * 0.25
        nf = font(big, "bold")
        kern = -big * 0.035
        tw = text_size(clock, nf, kern)[0]
        while tw > inner and big > 28:
            big *= 0.93
            nf = font(big, "bold")
            kern = -big * 0.035
            tw = text_size(clock, nf, kern)[0]
        top_gap = nf.ascender() - nf.capHeight()  # so the digits' top edge sits exactly on y
        draw_text(clock, m - big * 0.04, y - top_gap, nf, col("ink"), kern)

        y += nf.capHeight() + 20
        durations = [b.seconds for b in e.blocks]
        for i, (sx, sw) in enumerate(strip_layout(durations, inner)):
            x = m + sx
            if e.state == FINISHED or i < e.block_index:
                fill_rect(x, y, sw, 10, col("ink"))
            elif i == e.block_index:
                stroke_rect(x, y, sw, 10, col("accent"))
                fill_rect(x, y, sw * e.progress, 10, col("accent"))
            else:
                stroke_rect(x, y, sw, 10, col("outline"))

        y += 24
        draw_text("NEXT", m, y, font(9, "bold"), col("mute"), 1.4)
        nxt = e.next_block
        text = f"{nxt.name}  ·  {format_minutes(nxt.minutes)} min" if nxt else "End of sequence"
        small = font(11)
        draw_text(fit_text(text, small, inner - 46), m + 46, y - 1, small, col("ink"))

    @objc.python_method
    def setup(self, engine: Engine, compact: bool, callbacks: Dict[str, Callable[[], None]]):
        self._engine = engine
        self._compact = compact
        self._margin = 20.0 if compact else 28.0
        self._topInset = 0.0 if compact else 14.0
        self._buttons = {
            "toggle": make_button(NSMakeRect(0, 0, 10, 34), "Start", "primary", callbacks["toggle"]),
            "skip": make_button(NSMakeRect(0, 0, 10, 34), "Skip", "outline", callbacks["skip"]),
            "reset": make_button(NSMakeRect(0, 0, 10, 34), "Reset", "outline", callbacks["reset"]),
        }
        if compact:
            self._buttons["open"] = make_button(NSMakeRect(0, 0, 10, 34), "Open", "text", callbacks["open"],
                                                align="right")
        for btn in self._buttons.values():
            self.addSubview_(btn)
        self.relayout()
        self.refresh()

    @objc.python_method
    def relayout(self):
        if not getattr(self, "_buttons", None):
            return
        size = self.bounds().size
        m = self._margin
        widths = (92, 56, 56) if self._compact else (120, 76, 76)
        gap = 6 if self._compact else 8
        y = size.height - m - 34
        x = m
        for key, wd in zip(("toggle", "skip", "reset"), widths):
            self._buttons[key].setFrame_(NSMakeRect(x, y, wd, 34))
            x += wd + gap
        if "open" in self._buttons:
            self._buttons["open"].setFrame_(NSMakeRect(size.width - m - 52, y, 52, 34))

    @objc.python_method
    def refresh(self):
        if self._engine is not None and "toggle" in self._buttons:
            self._buttons["toggle"].setLabel(TOGGLE_LABEL[self._engine.state])
        self.setNeedsDisplay_(True)


# ============================================================================ editor (right half of the window)

ED_M = 28.0
ED_HEADER_Y = 42.0
ED_RULE_Y = 62.0  # lines up with the rule in the timer panel
ED_COLHEAD_Y = 74.0
ED_ROWS_Y = 96.0
ED_ROW_H = 34.0
ED_ROW_BASELINE = 21.0
ED_FIELD_X = ED_M + 86.0  # shared left edge of the cycles and theme controls
ED_FOOTER_H = 180.0


class RowView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(RowView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._index = 0
        self._active = False
        self._nameField = None
        self._minField = None
        self._btns = []
        return self

    def isFlipped(self):
        return True

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)

    def setFrameSize_(self, size):
        objc.super(RowView, self).setFrameSize_(size)
        self.layoutFields()

    def drawRect_(self, rect):
        dark = is_dark(self)
        w, h = self.bounds().size.width, self.bounds().size.height
        color = get_color(dark, "accent" if self._active else "mute")
        f = font(10, "bold" if self._active else "regular")
        draw_text(f"{self._index + 1:02d}", 0, ED_ROW_BASELINE - f.ascender(), f, color, 0.4)
        fill_rect(0, h - 1, w, 1, get_color(dark, "rule"))

    @objc.python_method
    def setup(self, index: int, block: Block, controller, active: bool):
        self._index = index
        self._active = active
        self._nameField = make_field(NSMakeRect(0, 0, 10, 22), block.name, 13.0)
        self._nameField.setTag_(index)
        self._nameField.setTarget_(controller)
        self._nameField.setAction_("nameEdited:")
        self._minField = make_field(NSMakeRect(0, 0, 10, 22), format_minutes(block.minutes), 13.0, NSTextAlignmentRight)
        self._minField.setTag_(index)
        self._minField.setTarget_(controller)
        self._minField.setAction_("minutesEdited:")
        self._btns = [
            make_button(NSMakeRect(0, 0, 22, 22), "↑", "text", lambda: controller.moveBlockBy(index, -1), 13.0,
                        hint="Move up"),
            make_button(NSMakeRect(0, 0, 22, 22), "↓", "text", lambda: controller.moveBlockBy(index, 1), 13.0,
                        hint="Move down"),
            make_button(NSMakeRect(0, 0, 22, 22), "×", "text", lambda: controller.removeBlockAt(index), 15.0,
                        hint="Delete block"),
        ]
        for v in [self._nameField, self._minField] + self._btns:
            self.addSubview_(v)
        self.layoutFields()

    @objc.python_method
    def layoutFields(self):
        if getattr(self, "_nameField", None) is None:
            return
        w = self.bounds().size.width
        x = w
        for btn in reversed(self._btns):
            x -= 24
            btn.setFrame_(NSMakeRect(x, 6, 22, 22))
        min_x = x - 8 - 56
        self._minField.setFrame_(NSMakeRect(min_x, baseline_top(self._minField, ED_ROW_BASELINE), 56, 22))
        self._nameField.setFrame_(
            NSMakeRect(26, baseline_top(self._nameField, ED_ROW_BASELINE), max(40, min_x - 8 - 26), 22))

    @objc.python_method
    def beginEditing(self):
        self.scrollRectToVisible_(self.bounds())
        self.window().makeFirstResponder_(self._nameField)

    @objc.python_method
    def setActive(self, active: bool):
        if active != self._active:
            self._active = active
            self.setNeedsDisplay_(True)


class EditorView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(EditorView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._ready = False
        self._controller = None
        self._rows = []
        return self

    def isFlipped(self):
        return True

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)

    def setFrameSize_(self, size):
        objc.super(EditorView, self).setFrameSize_(size)
        self.relayout()

    def drawRect_(self, rect):
        dark = is_dark(self)
        w, h = self.bounds().size.width, self.bounds().size.height
        mute, ink, rule = get_color(dark, "mute"), get_color(dark, "ink"), get_color(dark, "rule")
        draw_text("SEQUENCE", ED_M, ED_HEADER_Y, font(10, "bold"), ink, 1.6)
        fill_rect(ED_M, ED_RULE_Y, w - 2 * ED_M, 1, rule)
        cap = font(9, "bold")
        draw_text("#", ED_M, ED_COLHEAD_Y, cap, mute, 1.2)
        draw_text("BLOCK", ED_M + 28, ED_COLHEAD_Y, cap, mute, 1.2)
        draw_text("MINUTES", w - ED_M - 72 - 8, ED_COLHEAD_Y, cap, mute, 1.2, "right")
        top = h - ED_FOOTER_H
        fill_rect(ED_M, top, w - 2 * ED_M, 1, rule)
        draw_text("CYCLES", ED_M, top + 21, cap, mute, 1.2)
        draw_text("0 = repeat forever", ED_FIELD_X + 52, top + 20, font(10), mute)
        draw_text("THEME", ED_M, top + 57, cap, mute, 1.2)

    @objc.python_method
    def setup(self, controller):
        self._controller = controller
        self._presetBtn = make_button(NSMakeRect(0, 0, 84, 22), "Presets  ▾", "text",
                                      lambda: controller.showPresetMenu(self._presetBtn), 11.0,
                                      align="right", hint="Presets")
        self.addSubview_(self._presetBtn)

        self._scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 100))
        self._scroll.setHasVerticalScroller_(True)
        self._scroll.setAutohidesScrollers_(True)
        self._scroll.setDrawsBackground_(False)
        self._scroll.setBorderType_(NSNoBorder)
        self._doc = FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 100))
        self._scroll.setDocumentView_(self._doc)
        self.addSubview_(self._scroll)

        self._addBtn = make_button(NSMakeRect(0, 0, 104, 28), "+  Add block", "outline", controller.addBlockFromUI, 11.0)
        self.addSubview_(self._addBtn)

        self._cyclesField = make_field(NSMakeRect(0, 0, 48, 22), "0", 13.0)
        self._cyclesField.setTarget_(controller)
        self._cyclesField.setAction_("cyclesEdited:")
        self.addSubview_(self._cyclesField)

        self._themeBtns = {}
        for theme in THEMES:
            btn = make_button(NSMakeRect(0, 0, 66, 24), theme.capitalize(), "outline",
                              lambda theme=theme: controller.setTheme(theme))
            btn.setAccessibilityRole_(NSAccessibilityRadioButtonRole)
            btn.setAccessibilityLabel_(f"Theme: {theme.capitalize()}")
            self._themeBtns[theme] = btn
            self.addSubview_(btn)

        def setting(key):
            return lambda on: controller.setSetting(key, on)

        self._switches = {  # in reading order: three per row
            "dock_icon": make_switch("Show Dock icon", setting("dock_icon")),
            "sound": make_switch("Sound", setting("sound")),
            "notifications": make_switch("Notifications", setting("notifications")),
            "login": make_switch("Launch at login", controller.setLaunchAtLogin),
            "open_window": make_switch("Open at launch", setting("open_window")),
            "keep_on_top": make_switch("Keep on top", setting("keep_on_top")),
        }
        self._switches["open_window"].setToolTip_("Open this window whenever the app starts")
        for sw in self._switches.values():
            self.addSubview_(sw)

        self._ready = True
        self.rebuildRows()
        self.syncSettings()
        self.relayout()

    @objc.python_method
    def relayout(self):
        if not getattr(self, "_ready", False):
            return
        w, h = self.bounds().size.width, self.bounds().size.height
        top = h - ED_FOOTER_H
        self._presetBtn.setFrame_(NSMakeRect(w - ED_M - 84, ED_HEADER_Y - 6, 84, 22))
        rows_h = max(60.0, top - 48 - ED_ROWS_Y)
        self._scroll.setFrame_(NSMakeRect(ED_M, ED_ROWS_Y, w - 2 * ED_M, rows_h))
        self._addBtn.setFrame_(NSMakeRect(ED_M, top - 38, 104, 28))
        cap = font(9, "bold")
        self._cyclesField.setFrame_(
            NSMakeRect(ED_FIELD_X - 2, baseline_top(self._cyclesField, top + 21 + cap.ascender()), 48, 22))
        for i, btn in enumerate(self._themeBtns.values()):
            btn.setFrame_(NSMakeRect(ED_FIELD_X + i * 65, top + 50, 66, 24))  # 1 pt overlap: shared borders
        column = (w - 2 * ED_M) / 3.0
        for i, sw in enumerate(self._switches.values()):
            sw.setFrame_(NSMakeRect(ED_M + (i % 3) * column, top + 94 + (i // 3) * 28, column - 4, 22))
        self.layoutRows()
        self.setNeedsDisplay_(True)

    @objc.python_method
    def layoutRows(self):
        if not self._rows:
            width = self._scroll.contentSize().width
            self._doc.setFrameSize_(NSMakeSize(width, self._scroll.contentSize().height))
            return
        width = self._scroll.contentSize().width
        height = max(len(self._rows) * ED_ROW_H, self._scroll.contentSize().height)
        self._doc.setFrameSize_(NSMakeSize(width, height))
        for i, row in enumerate(self._rows):
            row.setFrame_(NSMakeRect(0, i * ED_ROW_H, width, ED_ROW_H))

    @objc.python_method
    def rebuildRows(self):
        for v in list(self._doc.subviews()):
            v.removeFromSuperview()
        self._rows = []
        engine = self._controller.engine
        for i, block in enumerate(engine.blocks):
            row = RowView.alloc().initWithFrame_(NSMakeRect(0, i * ED_ROW_H, 100, ED_ROW_H))
            row.setup(i, block, self._controller, i == engine.block_index)
            self._doc.addSubview_(row)
            self._rows.append(row)
        self.layoutRows()
        self._cyclesField.setStringValue_(str(engine.cycles_total))

    @objc.python_method
    def editRow(self, index: int):
        if 0 <= index < len(self._rows):
            self._rows[index].beginEditing()

    @objc.python_method
    def refreshActive(self):
        active = self._controller.engine.block_index
        for i, row in enumerate(self._rows):
            row.setActive(i == active)

    @objc.python_method
    def syncSettings(self):
        s = self._controller.settings
        for theme, btn in self._themeBtns.items():
            btn.setStyle("solid" if theme == s["theme"] else "outline")
            btn.setAccessibilityValue_(1 if theme == s["theme"] else 0)
        for key, sw in self._switches.items():
            if key != "login":
                sw.setOn(s[key])
        supported = login_item_supported()
        login = self._switches["login"]
        login.setEnabledFlag(supported)
        login.setOn(supported and login_item_enabled())
        if not supported:
            login.setToolTip_("Only available when running as the .app bundle (see build_app.sh)")


class RootView(NSView):
    LEFT_W = 400.0

    def initWithFrame_(self, frame):
        self = objc.super(RootView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._panel = None
        self._editor = None
        return self

    def isFlipped(self):
        return True

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)

    def setFrameSize_(self, size):
        objc.super(RootView, self).setFrameSize_(size)
        self.layoutChildren()

    def drawRect_(self, rect):
        dark = is_dark(self)
        b = self.bounds().size
        fill_rect(0, 0, b.width, b.height, get_color(dark, "paper"))
        fill_rect(self.LEFT_W, 0, 1, b.height, get_color(dark, "rule"))

    @objc.python_method
    def setup(self, panel: TimerPanelView, editor: EditorView):
        self._panel = panel
        self._editor = editor
        self.addSubview_(panel)
        self.addSubview_(editor)
        self.layoutChildren()

    @objc.python_method
    def layoutChildren(self):
        if getattr(self, "_panel", None) is None:
            return
        b = self.bounds().size
        self._panel.setFrame_(NSMakeRect(0, 0, self.LEFT_W, b.height))
        self._editor.setFrame_(NSMakeRect(self.LEFT_W + 1, 0, max(300.0, b.width - self.LEFT_W - 1), b.height))


# ============================================================================ system helpers


def play_sound(name: str) -> None:
    try:
        sound = NSSound.soundNamed_(name)
        if sound is not None:
            sound.stop()
            sound.play()
    except Exception:
        log.exception("sound failed")


def make_app_icon():
    """Vermilion tile with the half-filled disc from the Swiss reference posters."""
    size = 512.0
    img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
    img.lockFocus()
    try:
        hex_color("#D9482F").set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(40, 40, 432, 432), 96, 96).fill()
        hex_color("#FFFFFF").set()
        r = 132.0
        ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(256 - r, 256 - r, 2 * r, 2 * r))
        ring.setLineWidth_(26)
        ring.stroke()
        half = NSBezierPath.bezierPath()
        half.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_(NSMakePoint(256, 256), r, 90, 270)
        half.closePath()
        half.fill()
    finally:
        img.unlockFocus()
    return img


SYMBOLS = {IDLE: "circle", RUNNING: "circle.lefthalf.filled", PAUSED: "pause.circle", FINISHED: "checkmark.circle"}
FALLBACK_GLYPH = {IDLE: "○", RUNNING: "◐", PAUSED: "Ⅱ", FINISHED: "✓"}
# Keeps App Nap off while a block runs, but still lets the Mac go to sleep on its own.
ACTIVITY_OPTIONS = NSActivityUserInitiatedAllowingIdleSystemSleep


# ============================================================================ controller / app delegate


class AppController(NSObject):
    # ------------------------------------------------------------ setup (plain Python)

    @objc.python_method
    def bootstrap(self, state_path: str, hidden: bool):
        self.state_path = state_path
        self.start_hidden = hidden
        state = load_state(state_path)
        self.settings = state["settings"]
        self.presets = state["presets"]
        blocks = [Block(b["name"], b["minutes"]) for b in state["sequence"]["blocks"]]
        self.engine = Engine(blocks, state["sequence"]["cycles"])
        self.engine.restore(state["runtime"])
        self.engine.on_change.append(self.onEngineChange)
        self.engine.on_event.append(self.onEngineEvent)
        self.window = None
        self.popover = None
        self.status_item = None
        self.panel = None
        self.popPanel = None
        self.editor = None
        self.timer = None
        self.activity = None
        self._sig = None
        self._status_key = None
        self.notifier = None
        self._global_monitor = None
        self._local_monitor = None
        self._click_monitor = None
        self._popover_closed_at = 0.0

    @objc.python_method
    def app(self):
        return NSApplication.sharedApplication()

    @objc.python_method
    def activateApp(self):
        app = self.app()
        try:
            if app.respondsToSelector_("activate"):
                app.activate()
            else:
                app.activateIgnoringOtherApps_(True)
        except Exception:
            log.exception("activate failed")

    @objc.python_method
    def menuItem(self, title: str, action: Optional[str], key: str = "", target="self", mask=None):
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
        if action:
            item.setTarget_(self if target == "self" else target)
        if mask is not None:
            item.setKeyEquivalentModifierMask_(mask)
        return item

    # ------------------------------------------------------------ NSApplicationDelegate

    def applicationDidFinishLaunching_(self, notification):
        app = self.app()
        try:
            info = NSBundle.mainBundle().infoDictionary()
            info["CFBundleName"] = APP_NAME  # app-menu title instead of "Python"
        except Exception:
            pass
        try:
            app.setApplicationIconImage_(make_app_icon())
        except Exception:
            log.exception("icon failed")
        self.applyDock()
        self.applyTheme()
        self.buildMainMenu()
        self.buildStatusItem()
        self.buildPopover()
        self.buildWindow()
        self.notifier = Notifier()
        self.applyWindowLevel()
        self.installClickMonitor()
        self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.25, self, "timerTick:", None, True)
        self.timer.setTolerance_(0.05)
        NSRunLoop.currentRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)
        self.syncActivity()
        self.refreshAll(True)
        if not self.start_hidden and self.settings["open_window"]:
            self.showWindow()

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, has_visible):
        if not has_visible:
            self.showWindow()
        return True

    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return False

    def applicationWillTerminate_(self, notification):
        self.commitEditing()
        self.removePopoverMonitors()
        self.saveState()
        self.endActivity()

    # ------------------------------------------------------------ NSWindowDelegate

    def windowWillClose_(self, notification):
        self.commitEditing()

    def windowDidDeminiaturize_(self, notification):
        self.refreshAll(True)  # nothing is redrawn while the window sits in the Dock

    # ------------------------------------------------------------ building UI

    @objc.python_method
    def buildMainMenu(self):
        main = NSMenu.alloc().init()

        def submenu(title: str):
            holder = NSMenuItem.alloc().init()
            menu = NSMenu.alloc().initWithTitle_(title)
            holder.setSubmenu_(menu)
            main.addItem_(holder)
            return menu

        app_menu = submenu(APP_NAME)
        app_menu.addItem_(self.menuItem(f"Hide {APP_NAME}", "hide:", "h", self.app()))
        app_menu.addItem_(self.menuItem("Hide Others", "hideOtherApplications:", "h", self.app(),
                                        NSEventModifierFlagCommand | NSEventModifierFlagOption))
        app_menu.addItem_(NSMenuItem.separatorItem())
        app_menu.addItem_(self.menuItem(f"Quit {APP_NAME}", "terminate:", "q", self.app()))

        edit = submenu("Edit")  # without this, ⌘C/⌘V don't work in the text fields
        cmd = NSEventModifierFlagCommand
        edit.addItem_(self.menuItem("Undo", "undo:", "z", None))
        edit.addItem_(self.menuItem("Redo", "redo:", "z", None, cmd | NSEventModifierFlagShift))
        edit.addItem_(NSMenuItem.separatorItem())
        for title, action, key in (("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                                   ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")):
            edit.addItem_(self.menuItem(title, action, key, None))

        timer = submenu("Timer")
        timer.addItem_(self.menuItem("Start / Pause", "toggleTimer:", "p"))
        timer.addItem_(self.menuItem("Skip Block", "skipTimer:", "k"))
        timer.addItem_(self.menuItem("Reset", "resetTimer:", "r"))

        window_menu = submenu("Window")
        window_menu.addItem_(self.menuItem("Minimize", "performMiniaturize:", "m", None))
        window_menu.addItem_(self.menuItem("Close", "performClose:", "w", None))
        window_menu.addItem_(self.menuItem(f"Show {APP_NAME}", "openWindow:", "0"))
        self.app().setMainMenu_(main)
        self.app().setWindowsMenu_(window_menu)

    @objc.python_method
    def buildStatusItem(self):
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        button = self.status_item.button()
        button.setTarget_(self)
        button.setAction_("statusClicked:")
        button.sendActionOn_(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)

    @objc.python_method
    def buildPopover(self):
        size = NSMakeSize(320, 272)
        self.popPanel = TimerPanelView.alloc().initWithFrame_(NSMakeRect(0, 0, size.width, size.height))
        self.popPanel.setup(self.engine, True, {
            "toggle": self.doToggle, "skip": self.doSkip, "reset": self.doReset,
            "open": lambda: (self.popover.performClose_(None), self.showWindow()),
        })
        controller = NSViewController.alloc().init()
        controller.setView_(self.popPanel)
        self.popover = NSPopover.alloc().init()
        self.popover.setBehavior_(NSPopoverBehaviorTransient)
        self.popover.setContentSize_(size)
        self.popover.setContentViewController_(controller)
        self.popover.setDelegate_(self)

    @objc.python_method
    def buildWindow(self):
        style = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
                 | NSWindowStyleMaskResizable | NSWindowStyleMaskFullSizeContentView)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 800, 520), style, NSBackingStoreBuffered, False)
        self.window.setTitle_(APP_NAME)
        self.window.setTitlebarAppearsTransparent_(True)
        self.window.setTitleVisibility_(NSWindowTitleHidden)
        self.window.setMovableByWindowBackground_(True)
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self)
        self.window.setMinSize_(NSMakeSize(780, 500))

        self.panel = TimerPanelView.alloc().initWithFrame_(NSMakeRect(0, 0, 400, 520))
        self.panel.setup(self.engine, False, {"toggle": self.doToggle, "skip": self.doSkip, "reset": self.doReset})
        self.editor = EditorView.alloc().initWithFrame_(NSMakeRect(401, 0, 399, 520))
        self.editor.setup(self)
        root = RootView.alloc().initWithFrame_(NSMakeRect(0, 0, 800, 520))
        root.setup(self.panel, self.editor)
        self.window.setContentView_(root)
        self.window.center()
        self.window.setFrameAutosaveName_("PomodoroSequenceMainWindow")

    @objc.python_method
    def installPopoverMonitors(self):
        """Close the popover on any click outside it (NSPopover's own 'transient' mode isn't
        reliable for an app that isn't frontmost)."""
        self.removePopoverMonitors()

        def on_global(event):  # clicks in other apps
            try:
                self.popover.performClose_(None)
            except Exception:
                log.exception("popover global monitor failed")

        def on_local(event):  # clicks in our own windows
            try:
                if self.popover.isShown():
                    win = event.window()
                    inside = win is not None and (
                        win == self.popPanel.window() or win == self.status_item.button().window())
                    if not inside:
                        self.popover.performClose_(None)
            except Exception:
                log.exception("popover local monitor failed")
            return event

        mask = NSEventMaskLeftMouseDown | NSEventMaskRightMouseDown
        self._global_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, on_global)
        self._local_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, on_local)

    @objc.python_method
    def removePopoverMonitors(self):
        for name in ("_global_monitor", "_local_monitor"):
            monitor = getattr(self, name, None)
            if monitor is not None:
                NSEvent.removeMonitor_(monitor)
                setattr(self, name, None)

    @objc.python_method
    def installClickMonitor(self):
        """Clicking anywhere that isn't a text field commits the field being edited.
        (Our custom views never take keyboard focus, so AppKit wouldn't end editing by itself.)"""
        def on_click(event):
            try:
                win = self.window
                if win is not None and event.window() == win and isinstance(win.firstResponder(), NSText):
                    content = win.contentView()
                    hit = content.hitTest_(event.locationInWindow()) if content is not None else None
                    if not isinstance(hit, (NSTextField, NSText)):
                        win.makeFirstResponder_(None)
            except Exception:
                log.exception("click monitor failed")
            return event

        self._click_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(NSEventMaskLeftMouseDown, on_click)

    @objc.python_method
    def commitEditing(self):
        """Save whatever is being typed. Must run before the rows are rebuilt or the sequence is replaced:
        a field that is removed mid-edit would otherwise deliver its old text to the new block."""
        win = self.window
        if win is not None and isinstance(win.firstResponder(), NSText):
            win.makeFirstResponder_(None)

    @objc.python_method
    def refuse(self):
        """Audible 'can't do that'."""
        if self.settings["sound"]:
            play_sound("Basso")

    @objc.python_method
    def applyWindowLevel(self):
        if self.window is None:
            return
        self.window.setLevel_(NSFloatingWindowLevel if self.settings["keep_on_top"] else NSNormalWindowLevel)
        self.window.setHidesOnDeactivate_(False)

    @objc.python_method
    def showWindow(self):
        if self.window.isMiniaturized():
            self.window.deminiaturize_(None)
        self.window.makeKeyAndOrderFront_(None)
        self.activateApp()
        self.refreshAll(True)

    # ------------------------------------------------------------ settings application

    @objc.python_method
    def applyDock(self):
        regular = self.settings["dock_icon"]
        self.app().setActivationPolicy_(
            NSApplicationActivationPolicyRegular if regular else NSApplicationActivationPolicyAccessory)
        if self.window is not None and self.window.isVisible():
            callAfter(self.showWindow)  # changing the policy can push our window behind other apps

    @objc.python_method
    def applyTheme(self):
        theme = self.settings["theme"]
        if theme == "auto":
            self.app().setAppearance_(None)
        else:
            name = NSAppearanceNameDarkAqua if theme == "dark" else NSAppearanceNameAqua
            self.app().setAppearance_(NSAppearance.appearanceNamed_(name))

    # ------------------------------------------------------------ engine glue

    @objc.python_method
    def onEngineChange(self):
        self.saveState()
        self.syncActivity()
        self.refreshAll(True)

    @objc.python_method
    def onEngineEvent(self, event: Event):
        if event.kind == "block_complete" and event.next_block is not None:
            title = f"{event.block.name} complete"
            body = f"Next: {event.next_block.name} · {format_minutes(event.next_block.minutes)} min"
            sound = "Glass"
        elif event.kind == "sequence_complete" and event.natural:
            title, body, sound = "Sequence complete", "All cycles are done.", "Hero"
        else:
            return
        if self.settings["sound"]:
            play_sound(sound)
        if self.settings["notifications"] and self.notifier is not None:
            self.notifier.send(title, body)

    @objc.python_method
    def saveState(self):
        e = self.engine
        save_state(self.state_path, {
            "sequence": {"blocks": [{"name": b.name, "minutes": b.minutes} for b in e.blocks], "cycles": e.cycles_total},
            "presets": self.presets,
            "settings": self.settings,
            "runtime": e.snapshot(),
        })

    @objc.python_method
    def syncActivity(self):
        """Hold an 'activity' while running so macOS App Nap can't delay ticks."""
        if self.engine.is_running and self.activity is None:
            self.activity = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
                ACTIVITY_OPTIONS, "Pomodoro timer running")
        elif not self.engine.is_running:
            self.endActivity()

    @objc.python_method
    def endActivity(self):
        if self.activity is not None:
            NSProcessInfo.processInfo().endActivity_(self.activity)
            self.activity = None

    @objc.python_method
    def refreshAll(self, force: bool = False):
        e = self.engine
        sig = (e.state, e.block_index, e.cycle_number, int(math.ceil(e.remaining() - 1e-6)),
               int(e.progress * 300), len(e.blocks))
        if not force and sig == self._sig:
            return
        self._sig = sig
        self.updateStatusItem()
        if self.window is not None and self.window.isVisible():
            self.panel.refresh()
            self.editor.refreshActive()
        if self.popover is not None and self.popover.isShown():
            self.popPanel.refresh()

    @objc.python_method
    def updateStatusItem(self):
        if self.status_item is None:
            return
        e = self.engine
        text = "Done" if e.state == FINISHED else format_clock(e.remaining())
        key = (text, e.state)
        if key == self._status_key:
            return
        self._status_key = key
        button = self.status_item.button()
        image = None
        try:
            image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(SYMBOLS[e.state], "Pomodoro")
        except Exception:
            pass
        mono = NSFont.monospacedDigitSystemFontOfSize_weight_(13.0, NSFontWeightMedium)
        if image is not None:
            image.setTemplate_(True)
            button.setImage_(image)
            button.setImagePosition_(NSImageLeft)
            title = " " + text
        else:
            button.setImage_(None)
            title = FALLBACK_GLYPH[e.state] + " " + text
        button.setAttributedTitle_(NSAttributedString.alloc().initWithString_attributes_(title, {NSFontAttributeName: mono}))

    # ------------------------------------------------------------ actions used by buttons

    @objc.python_method
    def doToggle(self):
        self.engine.toggle()

    @objc.python_method
    def doSkip(self):
        self.engine.skip()

    @objc.python_method
    def doReset(self):
        self.engine.reset()

    @objc.python_method
    def moveBlockBy(self, index: int, direction: int):
        self.commitEditing()
        if self.engine.move_block(index, direction) is None:
            self.refuse()
            return
        callAfter(self.editor.rebuildRows)

    @objc.python_method
    def removeBlockAt(self, index: int):
        self.commitEditing()
        if not self.engine.remove_block(index):  # a sequence needs at least one block
            self.refuse()
            return
        callAfter(self.editor.rebuildRows)

    @objc.python_method
    def addBlockFromUI(self):
        self.commitEditing()
        index = self.engine.add_block()
        if index is None:
            self.refuse()
            return

        def show():
            self.editor.rebuildRows()
            self.editor.editRow(index)
        callAfter(show)

    @objc.python_method
    def showPresetMenu(self, anchor):
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        for preset in self.presets:
            item = self.menuItem(preset["name"], "loadPreset:")
            item.setRepresentedObject_(preset["name"])
            menu.addItem_(item)
        if self.presets:
            menu.addItem_(NSMenuItem.separatorItem())
        menu.addItem_(self.menuItem("Save current as preset…", "savePreset:"))
        if self.presets:
            holder = self.menuItem("Delete preset", None)
            sub = NSMenu.alloc().init()
            sub.setAutoenablesItems_(False)
            for preset in self.presets:
                item = self.menuItem(preset["name"], "deletePreset:")
                item.setRepresentedObject_(preset["name"])
                sub.addItem_(item)
            holder.setSubmenu_(sub)
            menu.addItem_(holder)
        menu.popUpMenuPositioningItem_atLocation_inView_(None, NSMakePoint(0, anchor.bounds().size.height + 2), anchor)

    @objc.python_method
    def showContextMenu(self):
        e = self.engine
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        menu.addItem_(self.menuItem(f"Open {APP_NAME}", "openWindow:"))
        menu.addItem_(NSMenuItem.separatorItem())
        menu.addItem_(self.menuItem(TOGGLE_LABEL[e.state], "toggleTimer:"))
        menu.addItem_(self.menuItem("Skip Block", "skipTimer:"))
        menu.addItem_(self.menuItem("Reset", "resetTimer:"))
        if self.presets:
            menu.addItem_(NSMenuItem.separatorItem())
            holder = self.menuItem("Presets", None)
            sub = NSMenu.alloc().init()
            sub.setAutoenablesItems_(False)
            for preset in self.presets:
                item = self.menuItem(preset["name"], "loadPreset:")
                item.setRepresentedObject_(preset["name"])
                sub.addItem_(item)
            holder.setSubmenu_(sub)
            menu.addItem_(holder)
        menu.addItem_(NSMenuItem.separatorItem())
        menu.addItem_(self.menuItem(f"Quit {APP_NAME}", "terminate:", "q", self.app()))
        # Standard trick: attach the menu for exactly one click, then detach so left-click keeps opening the popover.
        self.status_item.setMenu_(menu)
        self.status_item.button().performClick_(None)
        self.status_item.setMenu_(None)

    @objc.python_method
    def setTheme(self, theme: str):
        self.settings["theme"] = theme
        self.applyTheme()
        self.editor.syncSettings()
        self.saveState()
        self.refreshAll(True)

    @objc.python_method
    def setSetting(self, key: str, on: bool):
        self.settings[key] = on
        if key == "dock_icon":
            self.applyDock()
        elif key == "keep_on_top":
            self.applyWindowLevel()
        self.saveState()

    @objc.python_method
    def setLaunchAtLogin(self, on: bool):
        if not set_login_item(on):
            self.refuse()
        self.editor.syncSettings()  # always show the real system state

    # ------------------------------------------------------------ selectors (target/action)

    def timerTick_(self, timer):
        try:
            self.engine.tick()
            self.syncActivity()
            self.refreshAll()
        except Exception:
            log.exception("tick failed")

    def statusClicked_(self, sender):
        try:
            event = self.app().currentEvent()
            right = event is not None and (
                event.type() == NSEventTypeRightMouseUp or bool(event.modifierFlags() & NSEventModifierFlagControl))
            if right:
                self.showContextMenu()
            elif self.popover.isShown():
                self.popover.performClose_(None)
            elif time.monotonic() - self._popover_closed_at < 0.3:
                pass  # this very click already dismissed the popover: don't bounce it back open
            else:
                self.popPanel.refresh()
                self.activateApp()
                button = self.status_item.button()
                self.popover.showRelativeToRect_ofView_preferredEdge_(button.bounds(), button, NSMinYEdge)
                self.installPopoverMonitors()
        except Exception:
            log.exception("status click failed")

    def openWindow_(self, sender):
        self.showWindow()

    def toggleTimer_(self, sender):
        self.engine.toggle()

    def skipTimer_(self, sender):
        self.engine.skip()

    def resetTimer_(self, sender):
        self.engine.reset()

    def loadPreset_(self, sender):
        name = str(sender.representedObject())
        for preset in self.presets:
            if preset["name"] == name:
                self.commitEditing()
                self.engine.load_sequence(preset["blocks"], preset["cycles"])
                self.editor.rebuildRows()
                return

    def deletePreset_(self, sender):
        name = str(sender.representedObject())
        self.presets = [p for p in self.presets if p["name"] != name]
        self.saveState()

    def savePreset_(self, sender):
        self.commitEditing()
        self.activateApp()
        alert = NSAlert.alloc().init()
        alert.setMessageText_("Save preset")
        alert.setInformativeText_("Name this sequence so you can load it again later.")
        alert.addButtonWithTitle_("Save")
        alert.addButtonWithTitle_("Cancel")
        field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 260, 24))
        field.setStringValue_("My sequence")
        alert.setAccessoryView_(field)
        alert.window().setInitialFirstResponder_(field)
        if alert.runModal() != NSAlertFirstButtonReturn:
            return
        e = self.engine
        entry = {"name": str(field.stringValue()).strip(),
                 "blocks": [{"name": b.name, "minutes": b.minutes} for b in e.blocks], "cycles": e.cycles_total}
        updated = upsert_preset(self.presets, entry)
        if updated is None:  # empty name, or the preset list is full
            self.refuse()
            return
        self.presets = updated
        self.saveState()

    def nameEdited_(self, sender):
        index = int(sender.tag())
        self.engine.set_name(index, str(sender.stringValue()))
        if 0 <= index < len(self.engine.blocks):  # show the cleaned-up name, or restore the old one
            sender.setStringValue_(self.engine.blocks[index].name)

    def minutesEdited_(self, sender):
        index = int(sender.tag())
        if index >= len(self.engine.blocks):
            return
        self.engine.set_minutes(index, str(sender.stringValue()).strip().replace(",", "."))
        # Show the accepted value (or restore the old one if the input was invalid).
        sender.setStringValue_(format_minutes(self.engine.blocks[index].minutes))

    def cyclesEdited_(self, sender):
        self.engine.set_cycles(str(sender.stringValue()).strip() or 0)
        sender.setStringValue_(str(self.engine.cycles_total))

    def popoverDidClose_(self, notification):
        self._popover_closed_at = time.monotonic()
        self.removePopoverMonitors()


# ============================================================================ entry point

_keep_alive: List[object] = []  # NSApplication holds its delegate weakly


def acquire_lock(state_path: str):
    """One instance per state file: two would overwrite each other's data. None if already running."""
    os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
    handle = open(state_path + ".lock", "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--hidden", action="store_true", help="start without opening the window")
    parser.add_argument("--state", default=default_state_path(), help="path to the state file")
    parser.add_argument("--debug", action="store_true", help="verbose logging")
    args, _unknown = parser.parse_known_args(argv)  # macOS may pass its own arguments to an .app

    handlers: List[logging.Handler] = [logging.StreamHandler()]
    try:
        handlers.append(logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=1, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log.info("starting %s (python %s)", APP_NAME, sys.version.split()[0])

    lock = acquire_lock(args.state)
    if lock is None:
        log.error("%s is already running (look for it in the menu bar)", APP_NAME)
        return 1
    _keep_alive.append(lock)

    app = NSApplication.sharedApplication()
    controller = AppController.alloc().init()
    controller.bootstrap(args.state, args.hidden)
    _keep_alive.append(controller)
    app.setDelegate_(controller)
    # Python signal handlers only run while Python code runs; our 0.25 s timer provides that.
    signal.signal(signal.SIGINT, lambda *_: app.terminate_(None))
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
