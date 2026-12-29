"""py2app build recipe. Use build_app.sh rather than calling this directly."""

from setuptools import setup

APP_NAME = "Pomodoro Sequence"

OPTIONS = {
    "argv_emulation": False,
    "iconfile": "assets/AppIcon.icns",
    # Frameworks imported lazily inside pomodoro_system.py; listed so py2app can't miss them.
    "includes": ["UserNotifications", "ServiceManagement"],
    "plist": {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": "com.heysailboat.pomodorosequence",  # must match BUNDLE_ID in pomodoro_system.py
        "CFBundleShortVersionString": "0.4.0",
        "CFBundleVersion": "0.4.0",
        "LSMinimumSystemVersion": "13.0",  # SMAppService (launch at login) needs macOS 13
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "LSUIElement": False,  # the Dock icon is toggled at runtime from the app's settings
    },
}

setup(
    name=APP_NAME,
    app=["pomodoro_app.py"],
    packages=[],  # stop setuptools from treating assets/ and tools/ as Python packages
    py_modules=[],
    options={"py2app": OPTIONS},
)
