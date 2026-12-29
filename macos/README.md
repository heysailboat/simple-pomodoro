# Pomodoro Sequence: native macOS app

Menu-bar-first Pomodoro timer with custom block sequences, written in Python on top of AppKit (PyObjC). No Tk.

> **Status:** the timer engine, storage and layout maths are unit-tested. The AppKit interface was written without access to a Mac, so it's checked statically, against a simulated AppKit, and by real use, not by automated tests on a Mac. See [Reporting problems](#reporting-problems).

## Run it (as a script)

```bash
cd macos
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 pomodoro_app.py            # add --hidden to start with only the menu bar item
```

## Run it as a real app (recommended)

Native notifications and launch-at-login only work from an `.app` bundle.

```bash
cd macos
./build_app.sh                     # fast "alias" build into dist/ (creates .venv if needed)
```

Then drag `dist/Pomodoro Sequence.app` into `/Applications`, open it, and allow notifications when macOS asks.

- The default build is an **alias build**: the app points at the source files in this folder and at `.venv`. It's the quickest route and ideal for daily use on this Mac, but don't move or delete this folder or `.venv` afterwards.
- `./build_app.sh --standalone` produces a self-contained, relocatable bundle. It needs a Python that py2app supports (Homebrew or python.org; Apple's built-in Python may not work).

## What you get

**Menu bar**
- Live countdown with monospaced digits and a state icon (SF Symbol).
- **Click** opens a popover: big clock, sequence strip, Start / Pause, Skip, Reset. Clicking anywhere outside it closes it.
- **Right-click** (or Control-click) opens a menu: open window, controls, presets, quit.

**Window**
- Left: the same timer panel, larger. Right: the sequence editor (rename, set minutes, reorder, delete, add), cycles, presets, theme and settings.
- Closing the window does not quit; the timer keeps running in the menu bar.
- Editing a name or minutes field saves when you press Return **or click anywhere else**.

**Settings** (bottom right of the window)
| Setting | What it does |
|---|---|
| Theme | Auto follows the system; Light / Dark force it |
| Show Dock icon | Off = menu-bar-only app; the window stays reachable from the menu bar |
| Sound | Block-change sounds, and an error sound when an action is refused |
| Notifications | One notification per natural block change (none when you press Skip) |
| Launch at login | Needs the `.app` bundle; greyed out otherwise |
| Open at launch | Whether the window opens on launch (turn off for a quiet menu-bar start at login) |
| Keep on top | Floats the window above other apps' windows |

Adding a block puts the cursor straight in its name. Reordering a sequence that hasn't been started makes the new first block the one that runs first.

**Behaviour**
- **Persistence:** last sequence, presets, settings and a running/paused timer survive quitting.
- **Presets:** *Presets ▾* in the editor. Three defaults are included; save your own or delete any.
- **Timer accuracy:** the end time is stored as an absolute timestamp, so late ticks never cause drift. App Nap is held off while a timer runs, but the Mac can still go to sleep as usual.
- **One copy at a time:** a second launch exits with a message, so the script and the `.app` can't overwrite each other's data.
- **Limits:** 40 blocks per sequence, 50 presets. The error sound plays when you hit one.
- **Sleep:** closing the lid counts as time elapsed (like a kitchen timer). If the Mac wakes after a block should have ended, only one block advances and the next starts fresh.

**Keyboard** (⌘ shortcuts, so they never fight with typing in fields): ⌘P start/pause, ⌘K skip, ⌘R reset, ⌘0 show window, ⌘W close window, ⌘H hide, ⌘Q quit.

## Files

| File | Purpose | Tested here |
|---|---|:---:|
| `pomodoro_engine.py` | timer state machine, editing operations, snapshot/restore | yes |
| `pomodoro_store.py` | JSON persistence with sanitising and atomic writes | yes |
| `pomodoro_layout.py` | sequence-strip geometry | yes |
| `pomodoro_system.py` | native notifications (bundle only, osascript fallback), launch at login | no |
| `pomodoro_app.py` | all AppKit UI | static checks only |
| `setup.py`, `build_app.sh` | py2app packaging | no |
| `assets/AppIcon.icns`, `tools/make_icon.py` | app icon and the script that generates it | structure checked |

Run the tests (no Mac or PyObjC needed):

```bash
cd macos && python3 -m unittest -v
```

## Where things are stored

- State: `~/Library/Application Support/Pomodoro Sequence/state.json` (human-readable; a corrupt file is moved aside to `state.json.corrupt` and defaults are used).
- Log: `~/Library/Logs/Pomodoro Sequence.log`

Use `--state PATH` to point at a different state file and `--debug` for verbose logging.

## Installation problems

`Building wheel for pyobjc-core` failing, or a warning about a *yanked* version 12.0: PyObjC 12 doesn't support Python 3.9 (Apple's built-in `python3`). `requirements.txt` keeps 3.9 on PyObjC 11; make sure you install from it: `pip install -r requirements.txt`.

## Messages you can ignore

Seen when running from Terminal; they come from macOS, not from this app:

- `error messaging the mach port for IMKCFRunLoopWakeUpReliable`: the system text-input machinery being chatty.
- `Warning: Window move completed without beginning`: an AppKit drag-tracking warning. Buttons are now excluded from window dragging, which should stop it; if it still appears when dragging the window, it is cosmetic.

## Known limitations / roadmap

- The block-change notification is the only one; there's no "5 minutes left" warning yet.
- Edits to the duration of the block that's currently running or paused take effect the next time that block starts.
- With **Show Dock icon** off, macOS treats this as a background-type app and may put another app's window in front when a system panel such as Control Center closes. Turn on *Keep on top* or the Dock icon if that bothers you.
- No desktop / Notification Center widget (that would need a Swift WidgetKit extension; deliberately out of scope).
- Unverified on real hardware at the time of writing: native notifications, launch at login, and the `.app` build.

## Reporting problems

Send the last lines of `~/Library/Logs/Pomodoro Sequence.log`, any traceback from the terminal, and a screenshot if it's visual.
