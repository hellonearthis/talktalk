"""Global-hotkey clipboard TTS reader."""

from __future__ import annotations

import argparse
import ctypes
import sys
import threading
import time

import pyperclip
from pynput import keyboard

from audio_player import StreamingTTSPlayer
from tts_engines import create_tts_engine


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="talktalk",
        description="TalkTalk: read highlighted text or clipboard aloud on a global hotkey and stop on toggle.",
    )
    parser.add_argument(
        "--engine",
        choices=["kokoro", "babelvox"],
        default="kokoro",
        help="TTS engine to use (default: kokoro).",
    )
    parser.add_argument(
        "--voice",
        default="af_heart",
        help="Kokoro voice name (default: af_heart).",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=1.3,
        help="Kokoro speech speed multiplier (default: 1.3).",
    )
    parser.add_argument(
        "--lang",
        default="en-us",
        help="Kokoro language code (default: en-us).",
    )
    parser.add_argument(
        "--device",
        default="CPU",
        choices=["CPU", "NPU"],
        help="BabelVox OpenVINO device (default: CPU).",
    )
    parser.add_argument(
        "--language",
        default="English",
        help="BabelVox language name (default: English).",
    )
    parser.add_argument(
        "--ref-audio",
        default=None,
        help="Optional 3-10s reference WAV path for BabelVox voice cloning.",
    )
    parser.add_argument(
        "--ref-text",
        default=None,
        help="Optional transcript of --ref-audio for BabelVox voice cloning.",
    )
    parser.add_argument(
        "--read-hotkey",
        default="<ctrl>+<shift>+<space>",
        help="Global hotkey to read clipboard (default: <ctrl>+<shift>+<space>).",
    )
    parser.add_argument(
        "--stop-hotkey",
        default="<ctrl>+<shift>+<space>",
        help="Global hotkey to stop reading (default: <ctrl>+<shift>+<space>, toggles when same as --read-hotkey).",
    )
    parser.add_argument(
        "--no-copy",
        action="store_true",
        help="Do not simulate Ctrl+C before reading the clipboard.",
    )
    return parser


_MODIFIER_VKS = (
    (0x10, keyboard.Key.shift),
    (0xA0, keyboard.Key.shift_l),
    (0xA1, keyboard.Key.shift_r),
    (0x12, keyboard.Key.alt),
    (0xA4, keyboard.Key.alt_l),
    (0xA5, keyboard.Key.alt_r),
    (0x11, keyboard.Key.ctrl),
    (0xA2, keyboard.Key.ctrl_l),
    (0xA3, keyboard.Key.ctrl_r),
    (0x20, keyboard.Key.space),
)


def _wait_or_cancel(seconds: float, cancel_event: threading.Event | None) -> bool:
    """Sleep for up to `seconds`, returning True immediately if canceled."""
    if cancel_event is not None:
        return cancel_event.wait(seconds)
    time.sleep(seconds)
    return False


def copy_selection_to_clipboard(
    controller: keyboard.Controller,
    cancel_event: threading.Event | None = None,
) -> str:
    """Release held hotkey modifiers, send Ctrl+C, and return clipboard text."""
    user32 = ctypes.windll.user32 if sys.platform == "win32" else None
    previous_text = ""
    if user32 is None:
        try:
            previous_text = pyperclip.paste()
        except Exception:
            previous_text = ""

    released_any = False
    for vk, key in _MODIFIER_VKS:
        if user32 is None or (user32.GetAsyncKeyState(vk) & 0x8000):
            try:
                controller.release(key)
                released_any = True
            except Exception:
                pass

    if released_any and _wait_or_cancel(0.05, cancel_event):
        return ""
    if cancel_event is not None and cancel_event.is_set():
        return ""

    seq_before = user32.GetClipboardSequenceNumber() if user32 is not None else None
    with controller.pressed(keyboard.Key.ctrl_l):
        controller.tap("c")

    # Poll briefly; GetClipboardSequenceNumber detects copies even if the text is identical
    for _ in range(8):
        if _wait_or_cancel(0.02, cancel_event):
            return ""
        if user32 is not None:
            if user32.GetClipboardSequenceNumber() != seq_before:
                try:
                    return pyperclip.paste()
                except Exception:
                    continue
        else:
            try:
                current_text = pyperclip.paste()
            except Exception:
                continue
            if current_text and current_text != previous_text:
                return current_text

    return pyperclip.paste()


def main() -> None:
    args = build_arg_parser().parse_args()

    print(f"Loading TTS engine '{args.engine}'...")
    t0 = time.perf_counter()
    engine = create_tts_engine(
        args.engine,
        voice=args.voice,
        speed=args.speed,
        lang=args.lang,
        device=args.device,
        language=args.language,
        ref_audio=args.ref_audio,
        ref_text=args.ref_text,
    )
    print(f"Engine ready in {time.perf_counter() - t0:.2f}s.")

    player = StreamingTTSPlayer(engine)
    key_controller = keyboard.Controller()
    toggle_lock = threading.Lock()

    def read_clipboard_worker(session_event: threading.Event) -> None:
        try:
            if args.no_copy:
                text = pyperclip.paste()
            else:
                text = copy_selection_to_clipboard(key_controller, cancel_event=session_event)
        except Exception as exc:
            player.end_read_session(session_event)
            if not session_event.is_set():
                print(f"[Clipboard] Failed to read clipboard: {exc}")
            return
        if session_event.is_set():
            player.end_read_session(session_event)
            return
        preview = text.strip().replace("\n", " ")[:80]
        print(f"[Hotkey] Read clipboard ({len(text)} chars): {preview!r}")
        player.speak(text, session_event=session_event)

    def _start_read() -> None:
        session_event = player.begin_read_session()
        threading.Thread(target=read_clipboard_worker, args=(session_event,), daemon=True).start()

    def _stop_read() -> None:
        print("[Hotkey] Stop reading.")
        player.stop()

    def on_read_clipboard() -> None:
        def _run() -> None:
            with toggle_lock:
                _start_read()

        threading.Thread(target=_run, daemon=True).start()

    def on_stop_reading() -> None:
        def _run() -> None:
            with toggle_lock:
                _stop_read()

        threading.Thread(target=_run, daemon=True).start()

    def on_toggle_reading() -> None:
        def _run() -> None:
            with toggle_lock:
                if player.is_playing:
                    _stop_read()
                else:
                    _start_read()

        threading.Thread(target=_run, daemon=True).start()

    if args.read_hotkey == args.stop_hotkey:
        hotkey_map = {args.read_hotkey: on_toggle_reading}
        print("Active hotkey:")
        print(f"  Start/Stop toggle : {args.read_hotkey}")
    else:
        hotkey_map = {
            args.read_hotkey: on_read_clipboard,
            args.stop_hotkey: on_stop_reading,
        }
        print("Active hotkeys:")
        print(f"  Read clipboard : {args.read_hotkey}")
        print(f"  Stop reading   : {args.stop_hotkey}")
    print("Press Ctrl+C in this terminal to quit.")

    listener = keyboard.GlobalHotKeys(hotkey_map)
    listener.start()
    try:
        while listener.is_alive():
            time.sleep(0.2)
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        player.stop()
        listener.stop()


if __name__ == "__main__":
    main()

