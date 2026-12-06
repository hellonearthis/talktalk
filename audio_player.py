"""Interruptible streaming audio player using sounddevice."""

from __future__ import annotations

import queue
import threading

import numpy as np
import sounddevice as sd

from text_chunker import chunk_text_for_tts
from tts_engines import TTSEngine


_SENTINEL = None


def build_wakeup_buffer(sample_rate: int, duration_seconds: float = 0.22) -> np.ndarray:
    """Build an inaudible (-80 dBFS) AC wake-up buffer with zeroed endpoints."""
    num_samples = max(2, int(sample_rate * duration_seconds))
    t = np.arange(num_samples, dtype=np.float32) / np.float32(sample_rate)
    window = np.sin(
        np.pi * np.arange(num_samples, dtype=np.float32) / np.float32(num_samples - 1)
    ) ** 2
    wave = np.float32(1e-4) * np.sin(np.float32(2.0 * np.pi * 30.0) * t) * window
    return wave.reshape(-1, 1).astype(np.float32)


def build_tail_silence(sample_rate: int, duration_seconds: float = 0.08) -> np.ndarray:
    """Build trailing silence to flush PortAudio before normal stream stop."""
    num_samples = max(1, int(sample_rate * duration_seconds))
    return np.zeros((num_samples, 1), dtype=np.float32)


def _write_sliced(
    stream: sd.OutputStream,
    array_2d: np.ndarray,
    sample_rate: int,
    cancel_event: threading.Event,
) -> None:
    """Write audio in ~50ms slices so cancellation stays responsive."""
    slice_len = max(1, int(sample_rate * 0.05))
    for offset in range(0, len(array_2d), slice_len):
        if cancel_event.is_set():
            break
        stream.write(array_2d[offset : offset + slice_len])


class StreamingTTSPlayer:
    """Manages background synthesis and instant-abort audio playback."""

    def __init__(self, engine: TTSEngine) -> None:
        self._engine = engine
        self._lock = threading.Lock()
        self._stream_io_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._copying = False
        self._active_stream: sd.OutputStream | None = None
        self._producer_thread: threading.Thread | None = None
        self._player_thread: threading.Thread | None = None

    @property
    def is_playing(self) -> bool:
        """Return True if copying, synthesis, or audio playback is currently active."""
        with self._lock:
            producer_alive = self._producer_thread is not None and self._producer_thread.is_alive()
            player_alive = self._player_thread is not None and self._player_thread.is_alive()
            return self._copying or producer_alive or player_alive

    def begin_read_session(self) -> threading.Event:
        """Stop active playback and mark a clipboard-copy/read session as active."""
        self.stop()
        with self._lock:
            cancel_event = threading.Event()
            self._cancel_event = cancel_event
            self._copying = True
            return cancel_event

    def end_read_session(self, session_event: threading.Event) -> None:
        """Clear copying state if this session is still the current one."""
        with self._lock:
            if self._cancel_event is session_event:
                self._copying = False

    def speak(self, text: str, session_event: threading.Event | None = None) -> None:
        """Stop any current playback and start reading the given text."""
        chunks = chunk_text_for_tts(text)
        if not chunks:
            if session_event is not None:
                self.end_read_session(session_event)
            print("[TTS] Clipboard is empty or contains no readable text.")
            return

        if session_event is None:
            self.stop()

        with self._lock:
            if session_event is None:
                cancel_event = threading.Event()
                self._cancel_event = cancel_event
                self._copying = False
            else:
                if session_event.is_set() or self._cancel_event is not session_event:
                    if self._cancel_event is session_event:
                        self._copying = False
                    return
                self._copying = False
                cancel_event = session_event

            audio_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=4)

            self._producer_thread = threading.Thread(
                target=self._produce_audio,
                args=(chunks, audio_queue, cancel_event),
                daemon=True,
            )
            self._player_thread = threading.Thread(
                target=self._play_audio,
                args=(audio_queue, cancel_event),
                daemon=True,
            )
            self._producer_thread.start()
            self._player_thread.start()

    def stop(self) -> None:
        """Immediately halt synthesis and abort active audio output."""
        with self._lock:
            self._cancel_event.set()
            self._copying = False
            stream = self._active_stream
            if stream is not None:
                try:
                    stream.abort(ignore_errors=True)
                except Exception:
                    pass
            player = self._player_thread
            self._producer_thread = None
            self._player_thread = None

        if player is not None and player.is_alive() and player is not threading.current_thread():
            player.join(timeout=0.2)

    def _produce_audio(
        self,
        chunks: list[str],
        audio_queue: queue.Queue[np.ndarray | None],
        cancel_event: threading.Event,
    ) -> None:
        try:
            for wav_chunk in self._engine.stream_chunks(chunks, cancel_event):
                if cancel_event.is_set():
                    break
                while not cancel_event.is_set():
                    try:
                        audio_queue.put(wav_chunk, timeout=0.05)
                        break
                    except queue.Full:
                        continue
        except Exception as exc:
            if not cancel_event.is_set():
                print(f"[TTS] Synthesis error: {type(exc).__name__}: {exc}")
        finally:
            while True:
                try:
                    audio_queue.put(_SENTINEL, timeout=0.05)
                    break
                except queue.Full:
                    if cancel_event.is_set():
                        # Drain one item so sentinel can fit
                        try:
                            audio_queue.get_nowait()
                        except queue.Empty:
                            pass

    def _play_audio(
        self,
        audio_queue: queue.Queue[np.ndarray | None],
        cancel_event: threading.Event,
    ) -> None:
        stream: sd.OutputStream | None = None
        with self._stream_io_lock:
            try:
                while not cancel_event.is_set():
                    try:
                        item = audio_queue.get(timeout=0.05)
                    except queue.Empty:
                        continue

                    if item is _SENTINEL:
                        if stream is not None and not cancel_event.is_set():
                            _write_sliced(
                                stream,
                                build_tail_silence(self._engine.sample_rate),
                                self._engine.sample_rate,
                                cancel_event,
                            )
                        break

                    if stream is None:
                        stream = sd.OutputStream(
                            samplerate=self._engine.sample_rate,
                            channels=1,
                            dtype="float32",
                        )
                        stream.start()
                        with self._lock:
                            self._active_stream = stream
                        _write_sliced(
                            stream,
                            build_wakeup_buffer(self._engine.sample_rate),
                            self._engine.sample_rate,
                            cancel_event,
                        )
                        if cancel_event.is_set():
                            break

                    if item.ndim == 1:
                        item = item.reshape(-1, 1)

                    _write_sliced(stream, item, self._engine.sample_rate, cancel_event)
            except Exception as exc:
                if not cancel_event.is_set():
                    print(f"[TTS] Playback error: {type(exc).__name__}: {exc}")
            finally:
                if stream is not None:
                    try:
                        if cancel_event.is_set():
                            stream.abort(ignore_errors=True)
                        else:
                            stream.stop(ignore_errors=True)
                        stream.close(ignore_errors=True)
                    except Exception:
                        pass
                    with self._lock:
                        if self._active_stream is stream:
                            self._active_stream = None

