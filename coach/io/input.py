"""입력: 콘솔 텍스트 스레드 + 푸시투토크 핫키(`keyboard`) + 선택적 한국어 STT(`faster-whisper`).

모두 선택적이다. 의존 패키지가 없으면 ``available()`` 이 (False, 사유)를 돌려주고 앱은 콘솔 입력만 쓴다.

· ConsoleInput: 데몬 스레드에서 ``input()`` 한 줄씩 → ``on_line(text)``. EOF(Ctrl+Z/Ctrl+D)면 ``on_eof()``.
· PushToTalk: ``keyboard`` 전역 핫키. 누르고 있는 동안 녹음(``sounddevice``), 떼면 STT → ``on_text(text)``.
  STT 가 없으면 핫키를 "질문 입력 프롬프트 열기" 대신 **브리핑 요청**으로 쓴다(``on_press_no_stt``).
  [Experimental] 게임 소리와 섞이면 정확도가 낮다(DESIGN §6). Windows 에서 `keyboard` 는 관리자 권한이 필요할 수 있다.
· approve 핫키(선택): 누르면 ``on_approve()`` — 사용자 확인 경로(규칙 변경 적용).
"""
from __future__ import annotations

import sys
import threading
from typing import Callable, Optional


class ConsoleInput:
    """콘솔 입력 스레드."""

    def __init__(self, on_line: Callable[[str], None], on_eof: Optional[Callable[[], None]] = None,
                 prompt: str = ""):
        self.on_line = on_line
        self.on_eof = on_eof
        self.prompt = prompt
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """데몬 스레드 시작(프로세스 종료를 막지 않는다)."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="coach-console-input", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                line = input(self.prompt)
            except (EOFError, KeyboardInterrupt):
                if self.on_eof:
                    self.on_eof()
                return
            except Exception:
                return
            try:
                self.on_line(line)
            except Exception as e:
                print(f"[input] handler error: {type(e).__name__}: {e}", file=sys.stderr)


class STT:
    """faster-whisper 한국어 받아쓰기(+ sounddevice 녹음). 둘 중 하나라도 없으면 사용 불가."""

    SAMPLE_RATE = 16000

    def __init__(self, model_size: str = "small", device: str = "auto", compute_type: str = "int8"):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None

    @staticmethod
    def available() -> tuple[bool, str]:
        """(사용 가능, 사유)."""
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            return False, "faster-whisper 없음 — `pip install faster-whisper`"
        try:
            import sounddevice  # noqa: F401
        except Exception:
            return False, "sounddevice 없음 — `pip install sounddevice`"
        return True, "faster-whisper"

    def _ensure(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(self.model_size, device=self.device, compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio) -> str:
        """float32 모노 16kHz numpy 배열 → 한국어 텍스트."""
        model = self._ensure()
        segments, _ = model.transcribe(audio, language="ko", vad_filter=True, beam_size=1)
        return " ".join(seg.text.strip() for seg in segments).strip()


class _Recorder:
    """sounddevice InputStream 으로 누르는 동안 녹음."""

    def __init__(self, sr: int):
        self.sr = sr
        self._chunks: list = []
        self._stream = None

    def start(self) -> None:
        import sounddevice as sd
        self._chunks = []

        def cb(indata, frames, t, status):
            self._chunks.append(indata.copy())

        self._stream = sd.InputStream(samplerate=self.sr, channels=1, dtype="float32", callback=cb)
        self._stream.start()

    def stop(self):
        import numpy as np
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        if not self._chunks:
            return np.zeros(0, dtype="float32")
        return np.concatenate(self._chunks)[:, 0]


class PushToTalk:
    """전역 핫키 푸시투토크(+ 선택적 승인 핫키).

    Parameters
    ----------
    hotkey : 예 "ctrl+alt+space"(설정 voice.hotkey). 빈 문자열이면 비활성.
    on_text : STT 결과 텍스트 콜백(질문으로 라우팅).
    on_press_no_stt : STT 가 없을 때 핫키를 누르면 부를 콜백(예: 상점 브리핑 요청).
    approve_hotkey : 승인 핫키(빈 문자열이면 없음).
    on_approve : 승인 콜백.
    use_stt : STT 사용 여부(설정 voice.stt).
    """

    def __init__(self, hotkey: str, on_text: Callable[[str], None], *,
                 on_press_no_stt: Optional[Callable[[], None]] = None,
                 approve_hotkey: str = "", on_approve: Optional[Callable[[], None]] = None,
                 use_stt: bool = False, stt: Optional[STT] = None,
                 log: Callable[[str], None] = lambda m: print(m, flush=True)):
        self.hotkey = hotkey
        self.on_text = on_text
        self.on_press_no_stt = on_press_no_stt
        self.approve_hotkey = approve_hotkey
        self.on_approve = on_approve
        self.use_stt = use_stt
        self.stt = stt
        self.log = log
        self._rec = None
        self._handles: list = []
        self._recording = False

    @staticmethod
    def available() -> tuple[bool, str]:
        """keyboard 패키지 사용 가능 여부."""
        try:
            import keyboard  # noqa: F401
        except Exception as e:
            return False, f"keyboard 없음({type(e).__name__}) — `pip install keyboard`"
        return True, "keyboard"

    def start(self) -> tuple[bool, str]:
        """핫키 등록. (성공, 사유)."""
        ok, why = self.available()
        if not ok:
            return False, why
        import keyboard
        stt_ok = False
        if self.use_stt:
            stt_ok, stt_why = STT.available()
            if stt_ok and self.stt is None:
                self.stt = STT()
            if not stt_ok:
                self.log(f"[input] STT 꺼짐: {stt_why}")
        try:
            if self.hotkey:
                if stt_ok:
                    self._rec = _Recorder(STT.SAMPLE_RATE)
                    self._handles.append(keyboard.add_hotkey(self.hotkey, self._press, trigger_on_release=False))
                    last_key = self.hotkey.split("+")[-1].strip()
                    self._handles.append(keyboard.on_release_key(last_key, self._release))
                elif self.on_press_no_stt is not None:
                    self._handles.append(keyboard.add_hotkey(self.hotkey, self.on_press_no_stt))
            if self.approve_hotkey and self.on_approve is not None:
                self._handles.append(keyboard.add_hotkey(self.approve_hotkey, self.on_approve))
        except Exception as e:  # 권한 부족 등
            return False, f"핫키 등록 실패({type(e).__name__}: {e}) — 관리자 권한으로 실행해 보세요"
        mode = "STT" if stt_ok else "브리핑 요청"
        return True, f"핫키 {self.hotkey}({mode})" + (f", 승인 {self.approve_hotkey}" if self.approve_hotkey else "")

    def _press(self) -> None:
        if self._recording or self._rec is None:
            return
        try:
            self._rec.start()
            self._recording = True
        except Exception as e:
            self.log(f"[input] 녹음 시작 실패: {e}")

    def _release(self, _evt=None) -> None:
        if not self._recording:
            return
        self._recording = False
        audio = self._rec.stop()
        if audio.size < STT.SAMPLE_RATE * 0.3:
            return
        threading.Thread(target=self._transcribe, args=(audio,), daemon=True).start()

    def _transcribe(self, audio) -> None:
        try:
            text = self.stt.transcribe(audio)
        except Exception as e:
            self.log(f"[input] STT 실패: {e}")
            return
        if text:
            self.log(f"[나] {text}")
            self.on_text(text)

    def stop(self) -> None:
        """핫키 해제."""
        if not self._handles:
            return
        try:
            import keyboard
            for h in self._handles:
                try:
                    keyboard.remove_hotkey(h)
                except Exception:
                    try:
                        keyboard.unhook(h)
                    except Exception:
                        pass
        except Exception:
            pass
        self._handles = []
