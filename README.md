# capswriter-capsule-overlay

A lightweight Windows floating capsule overlay and quasi-streaming live preview addon for [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline) (v2.6+).

CapsWriter-Offline intentionally omits on-screen recording indicators and streaming previews to keep its core minimal. This addon patches an existing CapsWriter-Offline installation to add a non-focus-stealing, click-through floating pill above the Windows taskbar so you can see live mic levels and what you are saying before releasing the hotkey.

## Features

- **Per-pixel alpha capsule UI**: Rendered via Win32 `UpdateLayeredWindow` + 2x supersampled Pillow drawing with rounded corners, soft drop shadow, and HiDPI scaling—no Tkinter borders or focus stealing.
- **Logarithmic dB audio meter**: Maps microphone RMS through an adaptive `-62 dB` to `-30 dB` curve so quiet laptop mics and loud USB mics both drive smooth, responsive equalizer bars.
- **Quasi-streaming live preview**: Sends isolated `preview-` recognition requests on a configurable interval (default `1.0s`) without touching the main audio buffer, cursor position, or diary files. On key release, the full high-accuracy recognition still commits once to the active input field.
- **Customizable animated starburst icon**: Ships with an original 12-ray animated starburst and supports loading any local single-path SVG icon via `overlay_icon_svg`.
- **Reversible installer**: Backs up all modified files automatically into `.capsule_overlay_backup/` and supports one-command `--uninstall`.

## Requirements

- Windows 10 / 11 (64-bit)
- [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline) v2.6+ (already bundles `Pillow` and `numpy`; no extra packages required)
- GPU-accelerated ASR engine recommended (e.g. `Qwen3-ASR-1.7B`) when `live_preview = True`

## Install

```bash
git clone https://github.com/Leonhart999/capswriter-capsule-overlay.git
cd capswriter-capsule-overlay
python install.py --target "D:\AI\CapsWriter-Offline"
```

Restart both `start_server.exe` and `start_client.exe` after installing.

## Uninstall

```bash
python install.py --target "D:\AI\CapsWriter-Offline" --uninstall
```

This restores the original files from `.capsule_overlay_backup/` and removes `core/ui/recording_overlay.py`.

## Configuration

The installer adds the following options to `config_client.py`:

| Option | Default | Description |
| --- | --- | --- |
| `show_recording_overlay` | `True` | Show the floating capsule above the taskbar while recording |
| `live_preview` | `True` | Refresh live transcript preview inside the capsule while speaking |
| `live_preview_interval` | `1.0` | Preview refresh interval in seconds (lower values like `0.7` feel snappier on fast GPUs) |
| `overlay_icon_svg` | `''` | Optional path to a local single-`<path>` SVG file to replace the default starburst icon |

## How It Works

1. **Client (`core/client/audio/recorder.py`, `task.py`, `result_processor.py`)**: Computes per-chunk RMS for the waveform, buffers up to the latest 20 seconds of 16 kHz mono PCM, and periodically sends an isolated `AudioMessage` with `task_id="preview-<session>-<uuid>"` and `is_final=True`. Preview responses update the capsule text only and skip typing, hotword logging, and diary writing.
2. **Server (`core/server/connection/ws_recv.py`)**: Intercepts `preview-` tasks and enqueues them directly as standalone tasks without modifying the active session's `AudioCache`.
3. **Overlay (`core/ui/recording_overlay.py`)**: Runs a dedicated Win32 `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOPMOST` window thread at ~35 fps while visible and sleeps cleanly while hidden.

## Testing

```bash
python -m unittest discover -s tests -v
```

## License

MIT License. Built as an independent addon for [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline) (MIT License, Copyright (c) 2026 Haujet Zhao).
