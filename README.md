# Headphones

A small Windows app to control, configure and tune Sony WH-1000XM4 headphones.
Python 3.11+ standard library only, except the optional AirPods view.

## Run

Pair and connect the headphones in Windows, then:

    run.bat              (or: python -m xm4)
    run.bat --demo       pretend headphones, no Bluetooth
    run.bat --verbose    log every message sent and received

The UI opens in an Edge app window. Closing the window leaves the app running;
open it again from the shortcut. **Quit app** stops it. While it runs it holds the
control channel, so press **Disconnect** or quit before using the phone app.

## Desktop shortcut

    powershell -ExecutionPolicy Bypass -File install_shortcut.ps1

The app uses http://127.0.0.1:8767 (`--port` changes it). `python move_curves.py`
copies curves saved under the old port 8765.

The shortcut runs without a console window and logs to `%LOCALAPPDATA%\xm4\app.log`.
`python make_icon.py` redraws the icon.

## Features

- Noise cancelling, wind reduction, ambient sound (level, focus on voice), off
- NC optimizer
- Equalizer presets, Clear Bass and 5 bands, plus your own saved curves
- Adaptive equalizer (below)
- Speak-to-chat with sensitivity and timeout
- DSEE Extreme, touch controls, pause when taken off, voice prompts, auto power off
- Battery, codec, firmware version, power off

## Adaptive equalizer

Save a curve named **main curve**, then turn on *Adapt to what's playing*. The app
captures the sound Windows sends to the headphones (not the microphone, nothing is
stored), compares its balance with an assumed typical one, and moves each band by
at most 1, 2 or 3 steps from main curve. It changes one step every 5 seconds.

*More bass and treble at low volume* is a second, separate switch. It reads the
headphones' Windows volume and adds nothing at 60% or louder, rising to the full
limit on Clear Bass and 16 kHz (half on 6.3 kHz) at 15% or quieter. Both switches
share the limit and add together.

It writes only to the headphones' Manual preset, and restores your previous preset
when switched off. Touching the equalizer yourself also switches it off. It cannot
hear audio played from a phone. Tune `REFERENCE` in `xm4/autoeq.py` to taste.

## AirPods Pro 2

The *AirPods Pro* tab shows battery, charging, in-ear and activity, read from the
AirPods' Bluetooth LE broadcasts (`python -m pip install -r requirements.txt`).
It listens only while the tab is open, or while ear detection is on.

*Pause when I take a bud out* pauses media when either bud leaves an ear and resumes
it when both are back (only what it paused). It acts only while the AirPods are the
Windows output. The behaviour follows
[AirPodsDesktop](https://github.com/SpriteOvO/AirPodsDesktop) (GPL-3.0).
 Noise control mode cannot be read or
switched from Windows without a custom kernel driver.

Not included: custom button function, multipoint, Adaptive Sound Control
(a phone feature), 360 Reality Audio, firmware updates.

## Layout

    xm4/protocol.py    message framing, commands, reply parsing (no I/O)
    xm4/bluetooth.py   Windows device search and RFCOMM connection
    xm4/device.py      session: acknowledgements and headphone state
    xm4/server.py      local web server (127.0.0.1 only)
    xm4/index.html     the UI
    xm4/model.js       the 3D headphone model (generated in code, no assets)
    xm4/audio.py       captures the sound Windows plays to the headphones
    xm4/autoeq.py      analysis and the adaptive equalizer
    xm4/airpods.py     AirPods status from Bluetooth LE broadcasts
    xm4/media.py       pause and resume through Windows media controls
    xm4/demo.py        pretend headphones

Tests: `python -m unittest discover -s tests -t .`

## Credits and licence

- [Gadgetbridge](https://codeberg.org/Freeyourgadget/Gadgetbridge) (AGPL-3.0):
  the protocol and feature set are ported from its Sony headphones support.
- [SonyHeadphonesClient](https://github.com/Plutoberth/SonyHeadphonesClient)
  (MIT): the Windows connection method.

Because it derives from Gadgetbridge, this project is licensed AGPL-3.0-or-later.
Not affiliated with Sony.
