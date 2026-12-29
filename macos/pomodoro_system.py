"""macOS system integration: notifications and launch-at-login.

Both features need the app to run as a real ``.app`` bundle (see build_app.sh):

* UNUserNotificationCenter refuses to work for a bare ``python script.py`` process
  (calling it there can even abort the process), so we only touch it when the main
  bundle identifier is ours. Otherwise notifications fall back to ``osascript``.
* SMAppService (launch at login) registers *the app bundle*, so it needs one too.

Every framework import is lazy and guarded: a missing PyObjC framework or an
unexpected API change degrades to the fallback instead of crashing the app.
"""

from __future__ import annotations

import logging
import subprocess
import uuid
from typing import Any

log = logging.getLogger("pomodoro.system")

BUNDLE_ID = "com.heysailboat.pomodorosequence"
APP_NAME = "Pomodoro Sequence"

# UNNotificationPresentationOptionBanner | ...List (used if the constants can't be imported)
_PRESENT_BANNER_LIST = (1 << 4) | (1 << 3)


def is_bundled() -> bool:
    """True when running as our own .app (not as a plain Python script)."""
    try:
        from Foundation import NSBundle
        ident = NSBundle.mainBundle().bundleIdentifier()
        return ident is not None and str(ident) == BUNDLE_ID
    except Exception:
        return False


# ---------------------------------------------------------------------------- notifications

def _osascript_notify(title: str, body: str) -> None:
    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    try:
        subprocess.Popen(["osascript", "-e", f"display notification {q(body)} with title {q(title)}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        log.exception("osascript notification failed")


class Notifier:
    """send(title, body): native notification when bundled, osascript otherwise."""

    def __init__(self) -> None:
        self.native = False
        self._center: Any = None
        self._delegate: Any = None
        if is_bundled():
            self._setup_native()
        log.info("notifications: %s", "native (UserNotifications)" if self.native else "osascript fallback")

    def _setup_native(self) -> None:
        try:
            from Foundation import NSObject
            from UserNotifications import UNAuthorizationOptionAlert, UNUserNotificationCenter
            try:
                from UserNotifications import UNNotificationPresentationOptionBanner, UNNotificationPresentationOptionList
                present = UNNotificationPresentationOptionBanner | UNNotificationPresentationOptionList
            except ImportError:
                present = _PRESENT_BANNER_LIST

            # Defined here (not at import time) so a signature problem can never break startup.
            class _Delegate(NSObject):
                def userNotificationCenter_willPresentNotification_withCompletionHandler_(self, center, note, handler):
                    handler(present)  # show the banner even while our window is frontmost

            self._center = UNUserNotificationCenter.currentNotificationCenter()
            self._delegate = _Delegate.alloc().init()
            self._center.setDelegate_(self._delegate)

            def answered(granted, error):
                log.info("notification permission: %s%s", "granted" if granted else "denied",
                         f" ({error})" if error else "")

            self._center.requestAuthorizationWithOptions_completionHandler_(UNAuthorizationOptionAlert, answered)
            self.native = True
        except Exception:
            log.exception("native notifications unavailable; using osascript")
            self.native = False

    def send(self, title: str, body: str) -> None:
        if not self.native:
            _osascript_notify(title, body)
            return
        try:
            from UserNotifications import UNMutableNotificationContent, UNNotificationRequest
            content = UNMutableNotificationContent.alloc().init()
            content.setTitle_(title)
            content.setBody_(body)
            request = UNNotificationRequest.requestWithIdentifier_content_trigger_(str(uuid.uuid4()), content, None)
            # If permission is off, macOS drops the request and reports it here. Always ask, so that turning
            # notifications back on in System Settings works without restarting the app.
            self._center.addNotificationRequest_withCompletionHandler_(
                request, lambda error: error and log.warning("notification not delivered: %s", error))
        except Exception:
            log.exception("native notification failed; falling back to osascript")
            _osascript_notify(title, body)


# ---------------------------------------------------------------------------- launch at login

def login_item_supported() -> bool:
    return is_bundled()


def login_item_enabled() -> bool:
    if not is_bundled():
        return False
    try:
        from ServiceManagement import SMAppService
        return int(SMAppService.mainAppService().status()) == 1  # SMAppServiceStatusEnabled
    except Exception:
        log.exception("could not read login item status")
        return False


def set_login_item(enabled: bool) -> bool:
    """Register / unregister the app as a login item. Returns True on success."""
    if not is_bundled():
        return False
    try:
        from ServiceManagement import SMAppService
        service = SMAppService.mainAppService()
        result = service.registerAndReturnError_(None) if enabled else service.unregisterAndReturnError_(None)
        ok, error = result if isinstance(result, tuple) else (bool(result), None)
        if not ok:
            log.error("login item %s failed: %s", "register" if enabled else "unregister", error)
        elif enabled and int(service.status()) == 2:  # SMAppServiceStatusRequiresApproval
            log.info("login item needs approval; opening System Settings")
            SMAppService.openSystemSettingsLoginItems()
        return bool(ok)
    except Exception:
        log.exception("login item change failed")
        return False
