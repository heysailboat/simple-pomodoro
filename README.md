# Pomodoro Sequence

A small Pomodoro timer built around **custom sequences of timed blocks** instead of the fixed `work → break` loop:

```text
Work 1 → Work 2 → Break → Work 1 → Work 2 → Break → ...
```

There are now two tracks in this repository:

| Track | Where | Platforms | Stack |
|---|---|---|---|
| **Native macOS app** (active development) | [`macos/`](macos/) | macOS only | Python + PyObjC / AppKit (no Tk) |
| **Cross-platform Tk app** (stable, frozen) | [`pomodoro_menubar.py`](pomodoro_menubar.py) | macOS, Windows, Linux | Python + Tkinter |

## Which one should I use?

- **On a Mac:** use the native app. It's menu-bar-first, remembers your sequences and presets, and has the Swiss-style interface. See [`macos/README.md`](macos/README.md).
- **On Windows or Linux:** use `pomodoro_menubar.py`. It needs Python 3.8+ and Tkinter, nothing else.

```bash
# Windows / Linux (or Mac without the native app)
python3 pomodoro_menubar.py

# macOS native app (see macos/README.md for building a real .app)
cd macos
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 pomodoro_app.py
```

## How sequences work

Each row in the sequence editor is one timed block. For example:

| Block | Duration |
|---|---:|
| Work 1 | 25 min |
| Work 2 | 25 min |
| Break | 5 min |

- **Cycles = 0** repeats the whole sequence forever; **Cycles = 4** runs it four times.
- Sequences don't have to look like work/break: `Study → Practice → Review → Break` works, as does a single repeating block.

## Cross-platform app (`pomodoro_menubar.py`)

The Tkinter version, frozen as the cross-platform option. It has custom named blocks, per-block durations, inline editing, add / delete / reorder, fixed or infinite cycles, start / pause / skip / reset, desktop notifications, light and dark themes, and (on macOS with PyObjC) an optional menu-bar item.

- **Windows:** no third-party packages; notifications use PowerShell / Toast.
- **Linux:** no third-party packages; notifications use `notify-send` when available.
- **macOS:** optional `pip install pyobjc-framework-Cocoa` for its menu-bar item. Prefer the native app in `macos/` instead.

### Known issue in the cross-platform version

On macOS the menu-bar menu items in this version are wired to selectors the handler doesn't implement, so they may appear greyed out. This is fixed properly in the native app and is deliberately not being patched here.

## Repository layout

```text
.
├── README.md
├── pomodoro_menubar.py     cross-platform Tk app (stable)
├── macos/                  native macOS app (active)
│   ├── pomodoro_app.py       AppKit UI: menu bar, popover, window
│   ├── pomodoro_engine.py    timer logic, no UI
│   ├── pomodoro_store.py     presets / settings / state on disk
│   ├── pomodoro_layout.py    pure geometry helpers
│   ├── pomodoro_system.py    notifications + launch at login
│   ├── test_*.py             unit tests for everything that isn't UI
│   ├── setup.py, build_app.sh  build a real .app with py2app
│   └── assets/, tools/       app icon and its generator
└── legacy/                 earlier iterations, kept for history
    ├── pomodoro.py             v1: original baseline
    ├── pomodoro_compact.py     v2: compact layout, inline editing
    ├── pomodoro_modern.py      v3: cleaner native Tk/Aqua look
    └── pomodoro_bento.py       v4: horizontal Bento / Swiss layout
```

## Version history

1. `legacy/pomodoro.py`: original timer, custom blocks, cycles, notifications.
2. `legacy/pomodoro_compact.py`: much smaller UI, inline editing of names and durations.
3. `legacy/pomodoro_modern.py`: cleaner Tk/Aqua appearance.
4. `legacy/pomodoro_bento.py`: horizontal Bento / Swiss-inspired grid.
5. `pomodoro_menubar.py`: live theme switching, dark mode, optional macOS menu-bar item, reliable 1-2 block editing.
6. `macos/`: rewrite as a native AppKit app with a UI-free engine, persistence, presets and a custom Swiss interface.

## License

See [LICENSE](LICENSE).
