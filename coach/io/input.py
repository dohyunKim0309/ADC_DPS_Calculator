"""입력: 콘솔 텍스트 스레드 + 푸시투토크 핫키(Windows `keyboard` / macOS `pynput`) + 선택적 한국어 STT(`faster-whisper`).

모두 선택적이다. 의존 패키지가 없으면 ``available()`` 이 (False, 사유)를 돌려주고 앱은 콘솔 입력만 쓴다.

· ConsoleInput: 데몬 스레드에서 ``input()`` 한 줄씩 → ``on_line(text)``. EOF(Ctrl+Z/Ctrl+D)면 ``on_eof()``.
· PushToTalk: ``keyboard`` 전역 핫키. 누르고 있는 동안 녹음(``sounddevice``), 떼면 STT → ``on_text(text)``.
  STT 가 없으면 핫키를 "질문 입력 프롬프트 열기" 대신 **브리핑 요청**으로 쓴다(``on_press_no_stt``).
  [Experimental] 게임 소리와 섞이면 정확도가 낮다(DESIGN §6). Windows 에서 `keyboard` 는 관리자 권한이 필요할 수 있다.
  macOS 는 `keyboard` 가 root 를 요구하므로 `pynput`(`PynputHotkeys`)을 쓴다 — 실행한 앱(터미널 등)에
  **손쉬운 사용**(+ 최근 macOS 는 **입력 모니터링**) 권한이 있어야 키 이벤트가 들어온다.
  마이크 녹음(sounddevice)은 처음 녹음할 때 macOS 가 마이크 권한을 묻는다. 그래서 앱은 macOS 에서 ``mic_check=True`` 로
  **시작할 때 마이크를 한 번 열었다 닫는다**(``probe_microphone``) — 대화상자가 게임 중 첫 누름이 아니라 시작 때 뜨고,
  결과(OK·권한·장치 없음)가 자기 점검 '입력' 줄에 찍힌다.
· 기본 핫키(voice.hotkey: "auto"): Windows ``ctrl+alt+space``, macOS ``ctrl+shift+space`` —
  macOS 는 ⌃Space / ⌃⌥Space 가 기본 "입력 소스(한/영) 전환" 단축키라 겹치지 않게 바꿨다.
· approve 핫키(선택): 누르면 ``on_approve()`` — 사용자 확인 경로(규칙 변경 적용).
· 마우스 옆 버튼(``ptt="mouse4"``, 스펙 §6.5): macOS 듣기 전용 ``CGEventTap``(``coach.io.ptt_mouse``) — 클릭을
  가로채지 않고, ``enabled_fn()`` 이 False 면(게임 밖) 무시한다. 입력 모니터링 권한이 필요할 수 있다.
· 받아쓰기 힌트(``hint_fn``): 그 판 챔피언 이름·명령 어휘를 whisper ``initial_prompt`` 로 넣는다(``voice_text.hint_prompt``).
· 첫 실게임 시험(2026-12-14, 옆 버튼에 아무 반응이 없었다) 뒤 추가:
  - 단계 로그 ``[voice] 녹음 n.n초, 최대 음량 x`` / ``[voice] 받아쓰기 '…' (n.n초, 장치)``(빈 것도) / STT·녹음 실패.
  - 명령까지 못 간 누름은 ``on_feedback(문장)`` 으로 짧게 말한다(빈 받아쓰기 = 무음이면 마이크 안내, 아니면 다시 말해 달라 ·
    0.3초 미만 · 녹음 시작 실패 · STT 실패). 받아쓴 말은 ``on_text`` → 앱이 ``Commands.handle_voice`` 로 대답한다.
  - ``press_cue``: 녹음이 시작될 때 부르는 누름 소리(``PressCue`` = macOS 시스템 소리 "Tink", 작은 음량).
  - ``input_check``: 마우스 PTT 시작 때 입력 모니터링 권한 확인·요청(``ptt_mouse.input_monitoring_access``).
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable, Optional

from coach.io.commands import UNCLEAR_REPLY

DEFAULT_HOTKEYS = {"win32": "ctrl+alt+space", "darwin": "ctrl+shift+space"}
# 명령까지 못 간 누름에 하는 짧은 말(on_feedback). 받아쓰기가 비었는데 녹음이 무음이면 마이크 권한 쪽이다.
MIC_SILENT_REPLY = "마이크가 안 들려요, 권한을 확인해 주세요."
MIC_OPEN_FAILED_REPLY = "마이크를 열지 못했어요, 권한을 확인해 주세요."
STT_FAILED_REPLY = "음성 인식에 실패했어요."
SHORT_PRESS_REPLY = "버튼을 누른 채로 말해 주세요."
MIN_RECORD_S = 0.3            # 이보다 짧은 녹음은 받아쓰지 않는다(스펙 §6.5 잡음)
# [Hypothesis] 최대 음량이 이보다 작으면 무음(전부 ~0)으로 본다 — macOS 는 마이크 권한이 없으면 오류 없이 0 만 준다.
# 조용한 방의 실제 마이크 잡음도 대개 1e-3 이상이라 둘을 가른다고 가정(실측 전).
SILENT_PEAK = 1e-4
PTT_CUE_SOUND = "Tink"        # 누름 소리(macOS 시스템 소리 이름, /System/Library/Sounds)
PTT_CUE_VOLUME = 0.25         # 누름 소리 음량(0~1) — 게임 소리를 가리지 않게 작게
ACCESSIBILITY_HELP = (
    "macOS 전역 핫키에는 권한이 필요합니다. 시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용(그리고 입력 모니터링)에서 "
    "코치를 실행한 앱(터미널, iTerm, PyCharm 등)을 켠 뒤 그 앱을 다시 실행하세요."
)
MIC_HELP_MAC = ("시스템 설정 → 개인정보 보호 및 보안 → 마이크에서 코치를 실행한 앱(오버레이 모드는 LoLCoach, "
                "아니면 터미널)을 켜세요.")
MIC_PROBE_S = 0.3             # 시작 때 마이크를 열어 두는 시간(초)
MIC_PROBE_TIMEOUT_S = 3.0     # 이 안에 끝나지 않으면 '응답 없음'으로 보고 시작을 계속한다(스트림은 뒤에서 닫힌다)


def resolve_hotkey(value, platform: Optional[str] = None) -> str:
    """설정 값 → 실제 핫키 문자열. "auto" 는 플랫폼 기본(`DEFAULT_HOTKEYS`), None/"" 은 비활성("")."""
    v = str(value or "").strip()
    if v.lower() == "auto":
        return DEFAULT_HOTKEYS.get(platform or sys.platform, DEFAULT_HOTKEYS["win32"])
    return v


# pynput 특수 키 이름(keyboard 패키지 표기 → pynput HotKey.parse 표기)
_PYNPUT_NAMES = {
    "ctrl": "<ctrl>", "control": "<ctrl>", "alt": "<alt>", "option": "<alt>", "opt": "<alt>",
    "shift": "<shift>", "cmd": "<cmd>", "command": "<cmd>", "win": "<cmd>", "super": "<cmd>",
    "space": "<space>", "enter": "<enter>", "return": "<enter>", "tab": "<tab>", "esc": "<esc>",
    "escape": "<esc>", "backspace": "<backspace>", "up": "<up>", "down": "<down>", "left": "<left>",
    "right": "<right>", **{f"f{i}": f"<f{i}>" for i in range(1, 21)},
}
# macOS ANSI 가상 키코드. ⌥(alt) 를 누르면 문자가 바뀌므로(⌥V → '√') 글자 키는 문자 대신 키코드로 맞춘다.
MAC_VK = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40,
    "n": 45, "m": 46,
}
_MAC_VK_CODES = frozenset(MAC_VK.values())


def to_pynput_combo(hotkey: str, platform: Optional[str] = None) -> str:
    """"ctrl+alt+space" → "<ctrl>+<alt>+<space>"(pynput `HotKey.parse` 형식).

    macOS 에서는 글자·숫자 키를 가상 키코드 표기 ``<vk>`` 로 바꾼다(예 "ctrl+alt+v" → "<ctrl>+<alt>+<9>") —
    ⌥ 를 누른 채면 이벤트 문자가 바뀌어(⌥V → '√') 문자 비교가 실패하기 때문이다. 그 외 플랫폼은 글자 그대로.
    """
    mac = (platform or sys.platform) == "darwin"
    out = []
    for p in (x.strip().lower() for x in hotkey.split("+")):
        if not p:
            continue
        if p in _PYNPUT_NAMES:
            out.append(_PYNPUT_NAMES[p])
        elif mac and p in MAC_VK:
            out.append(f"<{MAC_VK[p]}>")
        else:
            out.append(p)
    return "+".join(out)


def pynput_keys(hotkey: str, kb, platform: Optional[str] = None) -> list:
    """핫키 문자열 → pynput 키 객체 리스트(`kb.HotKey.parse`)."""
    return kb.HotKey.parse(to_pynput_combo(hotkey, platform))


def mac_accessibility_trusted() -> Optional[bool]:
    """macOS 손쉬운 사용 권한(`AXIsProcessTrusted`). 확인할 수 없으면 None."""
    try:
        import HIServices  # type: ignore  # pyobjc-framework-ApplicationServices(pynput 의존성)
        return bool(HIServices.AXIsProcessTrusted())
    except Exception:
        return None


class PynputHotkeys:
    """`keyboard` 모듈의 일부 API(add_hotkey / on_release_key / remove_hotkey)를 pynput 으로 흉내 낸다.

    pynput 리스너 하나(데몬 스레드)가 모든 핫키를 처리한다. 첫 등록 때 리스너를 띄운다.
    콜백은 리스너 스레드에서 불리므로 오래 걸리는 일은 하지 말 것(PushToTalk 는 STT 를 별도 스레드로 돌린다).

    Parameters
    ----------
    kb : ``pynput.keyboard`` 모듈(테스트에서는 가짜 모듈 주입).
    """

    def __init__(self, kb, platform: Optional[str] = None):
        self.kb = kb
        self.platform = platform or sys.platform
        self._hotkeys: dict = {}        # handle → HotKey
        self._releases: dict = {}       # handle → (key, callback)
        self._next = 0
        self._listener = None
        self._lock = threading.Lock()

    def _handle(self) -> int:
        self._next += 1
        return self._next

    def _ensure_listener(self) -> None:
        if self._listener is None:
            self._listener = self.kb.Listener(on_press=self._on_press, on_release=self._on_release)
            self._listener.start()

    def _canonical(self, key):
        """리스너 canonical 형태. macOS 글자 키는 문자 대신 가상 키코드(`KeyCode.from_vk`)로 맞춘다."""
        if self.platform == "darwin" and getattr(key, "char", None) is not None \
                and getattr(key, "vk", None) in _MAC_VK_CODES:
            return self.kb.KeyCode.from_vk(key.vk)
        lst = self._listener
        try:
            return lst.canonical(key) if lst is not None else key
        except Exception:
            return key

    def add_hotkey(self, hotkey: str, callback: Callable[[], None], trigger_on_release: bool = False) -> int:
        """조합이 모두 눌리는 순간 callback. 핸들 반환. (trigger_on_release 는 호환용 — 누를 때만 지원)"""
        hk = self.kb.HotKey(pynput_keys(hotkey, self.kb, self.platform), callback)
        with self._lock:
            h = self._handle()
            self._hotkeys[h] = hk
        self._ensure_listener()
        return h

    def on_release_key(self, key: str, callback: Callable) -> int:
        """키 하나를 뗄 때 callback(evt). 핸들 반환."""
        k = pynput_keys(key, self.kb, self.platform)[0]
        with self._lock:
            h = self._handle()
            self._releases[h] = (k, callback)
        self._ensure_listener()
        return h

    def remove_hotkey(self, handle) -> None:
        """핫키/떼기 콜백 해제. 남은 것이 없으면 리스너를 멈춘다."""
        with self._lock:
            self._hotkeys.pop(handle, None)
            self._releases.pop(handle, None)
            empty = not self._hotkeys and not self._releases
        if empty:
            self.stop()

    unhook = remove_hotkey

    def stop(self) -> None:
        """리스너 정지."""
        lst, self._listener = self._listener, None
        if lst is not None:
            try:
                lst.stop()
            except Exception:
                pass

    def _on_press(self, key) -> None:
        k = self._canonical(key)
        with self._lock:
            hks = list(self._hotkeys.values())
        for hk in hks:
            hk.press(k)

    def _on_release(self, key) -> None:
        k = self._canonical(key)
        with self._lock:
            hks = list(self._hotkeys.values())
            rels = list(self._releases.values())
        for hk in hks:
            hk.release(k)
        for target, cb in rels:
            if k == target:
                cb(key)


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
    """faster-whisper 한국어 받아쓰기(+ sounddevice 녹음). 둘 중 하나라도 없으면 사용 불가.

    device : "auto"(CTranslate2 기본 — 맥은 CPU) | "cpu" | "mps"(Apple GPU, CTranslate2 4.9 실험 백엔드).
        측정(stt_bench 2026-12-14, M4 Max, 게임 없이): medium int8 문장당 CPU 2.7초 / MPS 0.4초.
    on_device_fallback : mps 를 버리고 CPU 로 바꿀 때 **한 번** 부르는 콜백(이유 문자열). 앱이 로그·짧은 발화로 알린다.

    mps 대체 규칙: 로드가 실패하거나, 로드는 됐는데 받아쓰기(또는 미리 올리기) 중 실패하면 같은 모델 크기를
    CPU·int8 로 다시 올리고 그 말을 CPU 로 다시 받아쓴다(말을 잃지 않음). 이후로는 계속 CPU.
    [Hypothesis] mps 실패는 일시적이지 않다고 보고 되돌아가지 않는다(실험 백엔드 — 커널 미지원·메모리 부족 등).
    cpu/auto 에서 난 오류는 예전처럼 그대로 올린다.
    """

    SAMPLE_RATE = 16000
    CPU_FALLBACK_COMPUTE = "int8"            # CPU 는 float16 미지원 — 대체는 항상 int8

    def __init__(self, model_size: str = "small", device: str = "auto", compute_type: str = "int8",
                 on_device_fallback: Optional[Callable[[str], None]] = None):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.on_device_fallback = on_device_fallback
        self.device_used = ""                # 실제로 올린 장치(로드 뒤)
        self.fallback_reason = ""            # mps → cpu 로 바꿨으면 그 이유
        self._model = None
        self._load_lock = threading.Lock()   # 미리 올리기(warmup 스레드)와 첫 받아쓰기가 겹쳐도 한 번만 로드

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

    def _notify_fallback(self) -> None:
        """대체 알림 콜백(실패해도 받아쓰기는 계속)."""
        cb = self.on_device_fallback
        if cb is None:
            return
        try:
            cb(self.fallback_reason)
        except Exception:
            pass

    def _ensure(self):
        """모델 로드(한 번만, 스레드 안전). mps 로드 실패면 CPU 로 대체하고 알린다."""
        fell_back = False
        with self._load_lock:
            if self._model is None:
                from faster_whisper import WhisperModel
                try:
                    self._model = WhisperModel(self.model_size, device=self.device, compute_type=self.compute_type)
                    self.device_used = self.device
                except Exception as e:
                    if self.device != "mps":
                        raise
                    self.fallback_reason = f"mps 로드 실패({type(e).__name__}: {e}) — CPU 로 대체"
                    self._model = WhisperModel(self.model_size, device="cpu", compute_type=self.CPU_FALLBACK_COMPUTE)
                    self.device_used = "cpu"
                    fell_back = True
            model = self._model
        if fell_back:
            self._notify_fallback()
        return model

    def _fallback_to_cpu(self, failed_model, err: Exception):
        """받아쓰기 중 mps 실패 → CPU 모델로 교체(동시에 여러 번 실패해도 교체·알림은 한 번). CPU 모델 반환."""
        fell_back = False
        with self._load_lock:
            if self._model is failed_model and self.device_used == "mps":
                from faster_whisper import WhisperModel
                self.fallback_reason = f"mps 받아쓰기 실패({type(err).__name__}: {err}) — CPU 로 대체"
                self._model = WhisperModel(self.model_size, device="cpu", compute_type=self.CPU_FALLBACK_COMPUTE)
                self.device_used = "cpu"
                fell_back = True
            model = self._model
        if fell_back:
            self._notify_fallback()
        return model

    @staticmethod
    def _run(model, audio, **opts) -> str:
        """한 번 받아쓰기(세그먼트 생성기까지 다 돌려야 오류가 드러난다)."""
        segments, _ = model.transcribe(audio, language="ko", beam_size=1, **opts)
        return " ".join(seg.text.strip() for seg in segments).strip()

    def _run_with_fallback(self, audio, **opts) -> str:
        """받아쓰기. mps 에서 실패하면 CPU 로 바꿔 같은 말을 다시 받아쓴다."""
        model = self._ensure()
        try:
            return self._run(model, audio, **opts)
        except Exception as e:
            if self.device_used != "mps":
                raise
            return self._run(self._fallback_to_cpu(model, e), audio, **opts)

    def warmup(self) -> None:
        """모델을 미리 올린다(첫 누름 지연 방지 — 처음엔 모델 다운로드까지). 0.5초 무음을 한 번 받아쓴다."""
        import numpy as np
        self._run_with_fallback(np.zeros(self.SAMPLE_RATE // 2, dtype="float32"), vad_filter=False,
                                without_timestamps=True)

    def transcribe(self, audio, initial_prompt: Optional[str] = None) -> str:
        """float32 모노 16kHz numpy 배열 → 한국어 텍스트.

        initial_prompt : whisper 힌트(그 판 챔피언 이름·명령 어휘, ``voice_text.hint_prompt``). None 이면 없음.
        """
        kw = {"initial_prompt": initial_prompt} if initial_prompt else {}
        return self._run_with_fallback(audio, vad_filter=True, **kw)


def _probe_microphone_once(seconds: float, sr: int) -> tuple:
    """``probe_microphone`` 본체: 장치 확인 → 스트림을 ``seconds`` 초 열고 가장 큰 표본을 잰 뒤 닫는다(예외를 던질 수 있다)."""
    import numpy as np
    import sounddevice as sd
    try:
        sd.query_devices(kind="input")
    except Exception as e:
        return "no_device", f"마이크 없음 — 기본 입력 장치를 찾지 못함({type(e).__name__})"
    peak = [0.0]

    def cb(indata, frames, t, status):
        try:
            peak[0] = max(peak[0], float(np.max(np.abs(indata))))
        except Exception:
            pass

    stream = sd.InputStream(samplerate=sr, channels=1, dtype="float32", callback=cb)
    try:
        stream.start()
        time.sleep(seconds)
        stream.stop()
    finally:
        stream.close()
    if peak[0] > 0.0:
        return "ok", "마이크 OK"
    if sys.platform == "darwin":
        return "denied", ("마이크 소리 없음 — 권한이 없거나(허용 대화상자가 떠 있으면 '허용') 음소거. " + MIC_HELP_MAC)
    return "denied", "마이크 소리 없음 — 마이크 권한·음소거를 확인하세요"


def probe_microphone(seconds: Optional[float] = None, sr: int = 16000,
                     timeout: Optional[float] = None) -> tuple:
    """시작 때 기본 입력 장치를 잠깐 열었다 닫는다 → ``(상태, 자기 점검 문구)``. 예외를 던지지 않는다.

    목적(최종 리뷰): macOS 는 마이크를 **처음 열 때** 권한을 묻는다. 지금까지는 첫 푸시투토크 누름(게임 중)에 처음 열어
    대화상자가 게임 위에 뜨고 그 말이 사라졌다. 시작할 때 한 번 열어 두면 대화상자가 게임 전에 뜬다(오버레이 모드면
    LoLCoach 앱 이름으로). 첫 누름 때 녹음 스트림은 예전처럼 다시 연다.

    상태:
      · ``"ok"`` — 소리가 들어온다(표본 중 0 이 아닌 값이 있다).
      · ``"denied"`` — 열렸지만 표본이 전부 0. [Hypothesis] macOS 는 권한이 없거나 대화상자에 아직 답하지 않았으면
        오류 없이 0 만 준다(음소거된 외장 마이크도 같아 보인다). 그래서 문구는 '권한 또는 음소거'로 둘 다 말한다.
      · ``"no_device"`` — 기본 입력 장치가 없다. · ``"error"`` — 열기 실패 또는 ``timeout`` 안에 끝나지 않음.
    seconds : 열어 두는 시간(None = ``MIC_PROBE_S``). sr : 표본 빈도(받아쓰기와 같은 16kHz).
    timeout : 이 안에 안 끝나면 "error"(None = ``MIC_PROBE_TIMEOUT_S``). 스트림 시작이 대화상자 등으로 멈춰도 앱 시작이
        막히지 않게 다른 스레드에서 돈다(늦게 끝나면 그 스레드가 스트림을 닫는다).
    """
    secs = MIC_PROBE_S if seconds is None else float(seconds)
    limit = MIC_PROBE_TIMEOUT_S if timeout is None else float(timeout)
    box: dict = {}

    def run():
        try:
            box["r"] = _probe_microphone_once(secs, sr)
        except Exception as e:
            hint = f" — {MIC_HELP_MAC}" if sys.platform == "darwin" else ""
            box["r"] = ("error", f"마이크 열기 실패({type(e).__name__}: {e}){hint}")

    t = threading.Thread(target=run, name="coach-mic-probe", daemon=True)
    t.start()
    t.join(limit)
    r = box.get("r")
    if r is None:
        return "error", "마이크 응답 없음 — 권한 대화상자가 떠 있으면 '허용'을 누르세요"
    return r


class PressCue:
    """푸시투토크 누름 소리 — macOS 시스템 소리(``NSSound.soundNamed_``)를 작은 음량으로 한 번 튼다.

    ``available()`` 이 (True, …) 일 때만 소리가 난다(그 전·실패면 부르기는 조용히 아무 일도 안 함). 호출은 탭·핫키
    스레드에서 오므로 막지 않는다(``play`` 는 비동기). 예외는 삼킨다.
    [Hypothesis] NSSound 재생은 메인 스레드가 아니어도 된다(소리 객체를 붙잡아 두면 끝까지 재생된다) — 실기 확인 전.
    [Hypothesis] 누름 소리가 녹음 앞부분에 섞여도 받아쓰기(VAD)는 짧은 '띵'을 말로 보지 않는다.

    name : 시스템 소리 이름(기본 "Tink"). volume : 0~1. appkit : 테스트 주입(None 이면 ``import AppKit``).
    """

    def __init__(self, name: str = PTT_CUE_SOUND, volume: float = PTT_CUE_VOLUME, appkit=None):
        self.name = name
        self.volume = float(volume)
        self._appkit = appkit
        self._sound = None

    def available(self) -> tuple[bool, str]:
        """소리를 준비한다 → (사용 가능, 사유). macOS + AppKit + 그 이름의 시스템 소리가 있어야 한다."""
        if sys.platform != "darwin":
            return False, f"누름 소리는 macOS 전용(platform={sys.platform})"
        try:
            ak = self._appkit
            if ak is None:
                import AppKit as ak  # type: ignore
            snd = ak.NSSound.soundNamed_(self.name)
            if snd is None:
                return False, f"시스템 소리 '{self.name}' 없음"
            snd.setVolume_(self.volume)
        except Exception as e:
            return False, f"AppKit NSSound 사용 불가({type(e).__name__})"
        self._sound = snd
        return True, f"누름 소리 {self.name}"

    def __call__(self) -> None:
        """한 번 튼다(재생 중이면 처음부터)."""
        snd = self._sound
        if snd is None:
            return
        try:
            snd.stop()
            snd.play()
        except Exception:
            pass


def _peak(audio) -> float:
    """녹음의 최대 절댓값(빈 녹음은 0)."""
    try:
        return float(abs(audio).max()) if audio.size else 0.0
    except Exception:
        return 0.0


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
    """전역 핫키 또는 마우스 옆 버튼 푸시투토크(+ 선택적 승인 핫키).

    Parameters
    ----------
    hotkey : 예 "ctrl+alt+space"(설정 voice.hotkey, "auto" 면 `resolve_hotkey` 로 플랫폼 기본). 빈 문자열이면 비활성.
    on_text : STT 결과 텍스트 콜백(질문으로 라우팅).
    on_press_no_stt : STT 가 없을 때 핫키를 누르면 부를 콜백(예: 상점 브리핑 요청).
    approve_hotkey : 승인 핫키(빈 문자열이면 없음).
    on_approve : 승인 콜백.
    use_stt : STT 사용 여부(설정 voice.stt).
    ptt : 설정 voice.ptt. "mouse4" 처럼 마우스 버튼이면 ``MouseButtonPTT``(macOS 듣기 전용 탭),
        핫키 문자열이면 그 핫키(``hotkey`` 대신), 빈 값이면 ``hotkey`` 를 쓴다(기존 동작).
    hint_fn : 받아쓰기 직전에 부를 whisper 힌트 함수(``voice_text.hint_prompt(그 판 챔피언)``). 예외는 무시.
    enabled_fn : 마우스 버튼 푸시투토크를 켤지(게임 중 + 롤이 맨 앞, 스펙 §6.7). 핫키에는 적용하지 않는다.
    model_size : STT 를 새로 만들 때의 faster-whisper 모델 크기(설정 voice.stt_model).
    stt_device : STT 를 새로 만들 때의 장치("auto"|"cpu"|"mps", ``STT`` 참조).
    on_device_fallback : STT 가 mps 를 버리고 CPU 로 바꿀 때 한 번 부를 콜백(이유). 앱이 짧은 발화
        ("음성 인식을 CPU 로 바꿨어요")로 잇는다. 로그 한 줄은 이 클래스가 남긴다.
    mic_check : True 면 STT 녹음 경로가 켜질 때(``start``) 마이크를 한 번 열었다 닫고(``probe_microphone``) 결과를
        시작 문구에 붙인다 — macOS 권한 대화상자가 게임 중 첫 누름이 아니라 시작 때 뜨게. 결과가 OK 가 아니어도
        푸시투토크는 켜 둔다(권한을 나중에 주면 바로 동작). 기본 False = 예전처럼 첫 누름에 처음 연다(테스트·직접 사용).
    on_feedback : 명령까지 못 간 누름에 짧게 말할 콜백(문장) — 앱이 받기(우선순위 0)로 잇는다. None 이면 로그만(예전 동작).
    press_cue : 녹음이 시작될 때 부를 누름 소리(``PressCue``). None 이면 소리 없음.
    input_check : True 면 마우스 PTT 시작 때 입력 모니터링 권한을 확인·요청하고(``input_monitoring_access``) 결과를
        시작 문구에 붙인다(허용·거부 모두). 기본 False(테스트·직접 사용은 TCC 를 건드리지 않는다).
    blocked_reason_fn : 마우스 버튼을 무시할 때의 이유(로그용, ``MouseButtonPTT`` 참조).
    """

    def __init__(self, hotkey: str, on_text: Callable[[str], None], *,
                 on_press_no_stt: Optional[Callable[[], None]] = None,
                 approve_hotkey: str = "", on_approve: Optional[Callable[[], None]] = None,
                 use_stt: bool = False, stt: Optional[STT] = None,
                 log: Callable[[str], None] = lambda m: print(m, flush=True),
                 ptt: str = "", hint_fn: Optional[Callable[[], str]] = None,
                 enabled_fn: Optional[Callable[[], bool]] = None, model_size: str = "small",
                 stt_device: str = "auto", on_device_fallback: Optional[Callable[[str], None]] = None,
                 mic_check: bool = False, on_feedback: Optional[Callable[[str], None]] = None,
                 press_cue: Optional[Callable[[], None]] = None, input_check: bool = False,
                 blocked_reason_fn: Optional[Callable[[], str]] = None):
        from coach.io.ptt_mouse import mouse_button_from_spec
        self.hotkey = resolve_hotkey(hotkey)
        self.ptt = str(ptt or "").strip()
        self.mouse_button = mouse_button_from_spec(self.ptt)
        if self.ptt and self.mouse_button is None:
            self.hotkey = resolve_hotkey(self.ptt)
        self.on_text = on_text
        self.on_press_no_stt = on_press_no_stt
        self.approve_hotkey = resolve_hotkey(approve_hotkey)
        self.on_approve = on_approve
        self.use_stt = use_stt
        self.stt = stt
        self.log = log
        self.hint_fn = hint_fn
        self.enabled_fn = enabled_fn
        self.model_size = model_size
        self.stt_device = stt_device
        self.on_device_fallback = on_device_fallback
        self.mic_check = mic_check
        self.mic_status = ""                 # 시작 때 마이크 확인 결과("ok"|"denied"|"no_device"|"error", 안 했으면 "")
        self.on_feedback = on_feedback
        self.press_cue = press_cue
        self.input_check = input_check
        self.input_status = ""               # 시작 때 입력 모니터링 확인 결과(input_monitoring_access 상태, 안 했으면 "")
        self.blocked_reason_fn = blocked_reason_fn
        self._rec = None
        self._handles: list = []
        self._recording = False
        self._kb = None
        self._mouse = None

    @staticmethod
    def available() -> tuple[bool, str]:
        """핫키 백엔드 사용 가능 여부: macOS 는 pynput, 그 외는 keyboard 패키지."""
        if sys.platform == "darwin":
            try:
                import pynput.keyboard  # noqa: F401
            except Exception as e:
                return False, f"pynput 없음({type(e).__name__}) — `pip install pynput`"
            return True, "pynput"
        try:
            import keyboard  # noqa: F401
        except Exception as e:
            return False, f"keyboard 없음({type(e).__name__}) — `pip install keyboard`"
        return True, "keyboard"

    @staticmethod
    def _backend():
        """keyboard 호환 객체: macOS → PynputHotkeys(pynput.keyboard), 그 외 → keyboard 모듈."""
        if sys.platform == "darwin":
            from pynput import keyboard as kb
            return PynputHotkeys(kb)
        import keyboard
        return keyboard

    def _init_stt(self) -> bool:
        """STT 사용 가능 여부 확인 + (없으면) ``STT(model_size)`` 생성. 사용 가능하면 True."""
        if not self.use_stt:
            return False
        stt_ok, stt_why = STT.available()
        if stt_ok and self.stt is None:
            self.stt = STT(model_size=self.model_size, device=self.stt_device,
                           on_device_fallback=self._device_fallback)
        elif stt_ok and getattr(self.stt, "on_device_fallback", False) is None:
            self.stt.on_device_fallback = self._device_fallback
        if not stt_ok:
            self.log(f"[input] STT 꺼짐: {stt_why}")
        return stt_ok

    def _device_fallback(self, why: str) -> None:
        """STT 가 mps → CPU 로 바꿨을 때(한 번): 로그 한 줄 + 앱 콜백."""
        self.log(f"[input] STT {why} — 받아쓰기가 느려질 수 있음(CPU 면 small 권장)")
        if self.on_device_fallback is not None:
            try:
                self.on_device_fallback(why)
            except Exception as e:
                self.log(f"[input] STT 대체 알림 실패: {type(e).__name__}: {e}")

    def _warmup_async(self) -> None:
        """첫 누름 전에 STT 모델을 백그라운드에서 올린다(실패는 로그만)."""
        fn = getattr(self.stt, "warmup", None)
        if fn is None:
            return

        def run():
            try:
                fn()
            except Exception as e:
                self.log(f"[input] STT 준비 실패: {type(e).__name__}: {e}")

        threading.Thread(target=run, name="coach-stt-warmup", daemon=True).start()

    def _mic_note(self) -> str:
        """``mic_check`` 면 시작 때 마이크 확인 → 시작 문구 괄호 안에 붙일 말(" · 마이크 OK" 등). 아니면 빈 문자열."""
        if not self.mic_check:
            return ""
        self.mic_status, text = probe_microphone()
        return f" · {text}"

    def _input_note(self) -> str:
        """``input_check`` 면 입력 모니터링 확인·요청 → 로그 한 줄 + 시작 문구에 붙일 말(" · 입력 모니터링 …"). 아니면 ""."""
        if not self.input_check:
            return ""
        from coach.io.ptt_mouse import input_monitoring_access
        self.input_status, text = input_monitoring_access(request=True)
        self.log(f"[voice] {text}")
        return f" · {text}"

    def _start_mouse(self) -> tuple[bool, str]:
        """마우스 버튼 푸시투토크(``MouseButtonPTT``) + 선택적 승인 핫키. (성공, 사유).

        ``input_check`` 면 탭을 만들기 전에 입력 모니터링을 확인·요청하고, 결과를 성공·실패 사유 모두에 붙인다.
        탭 생성 결과는 ``[voice] 마우스 탭 …`` 로그 한 줄.
        """
        from coach.io.ptt_mouse import MouseButtonPTT
        stt_ok = self._init_stt()
        im_note = self._input_note()
        if stt_ok:
            self._rec = _Recorder(STT.SAMPLE_RATE)
            press, release = self._press, self._release
        elif self.on_press_no_stt is not None:
            press, release = self.on_press_no_stt, None
        else:
            return False, "STT 도 브리핑 콜백도 없어 마우스 버튼을 쓸 일이 없음" + im_note
        enabled = self.enabled_fn if self.enabled_fn is not None else (lambda: True)
        m = MouseButtonPTT(self.mouse_button, on_press=press, on_release=release, enabled_fn=enabled, log=self.log,
                           blocked_reason_fn=self.blocked_reason_fn)
        ok, why = m.start()
        if not ok:
            self.log(f"[voice] 마우스 탭 생성 실패: {why}")
            return False, why + im_note
        self.log(f"[voice] 마우스 탭 생성됨: {why}")
        self._mouse = m
        if stt_ok:
            self._warmup_async()
        mode = ("STT" + self._mic_note() + im_note) if stt_ok else ("브리핑 요청" + im_note)
        msg = f"마우스 버튼 {self.mouse_button}({mode})"
        if self.approve_hotkey and self.on_approve is not None:
            aok, awhy = self.available()
            if aok and sys.platform == "darwin" and mac_accessibility_trusted() is False:
                aok, awhy = False, "손쉬운 사용 권한 없음"
            if aok:
                try:
                    self._kb = self._backend()
                    self._handles.append(self._kb.add_hotkey(self.approve_hotkey, self.on_approve))
                    msg += f", 승인 {self.approve_hotkey}"
                except Exception as e:
                    msg += f" (승인 핫키 꺼짐: {type(e).__name__}: {e})"
            else:
                msg += f" (승인 핫키 꺼짐: {awhy})"
        return True, msg

    def start(self) -> tuple[bool, str]:
        """핫키(또는 마우스 버튼) 등록. (성공, 사유). macOS 에서 손쉬운 사용 권한이 확실히 없으면 핫키를
        등록하지 않고 안내를 돌려준다(마우스 버튼은 손쉬운 사용이 아니라 입력 모니터링 권한)."""
        if self.mouse_button is not None:
            return self._start_mouse()
        ok, why = self.available()
        if not ok:
            return False, why
        if sys.platform == "darwin" and mac_accessibility_trusted() is False:
            return False, "손쉬운 사용 권한 없음 — " + ACCESSIBILITY_HELP
        keyboard = self._kb = self._backend()
        stt_ok = self._init_stt()
        if stt_ok:
            self._warmup_async()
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
            hint = ACCESSIBILITY_HELP if sys.platform == "darwin" else "관리자 권한으로 실행해 보세요"
            return False, f"핫키 등록 실패({type(e).__name__}: {e}) — {hint}"
        # 녹음 핫키가 실제로 걸렸을 때만 마이크를 확인한다(승인 핫키만 있으면 마이크를 쓸 일이 없다)
        mode = ("STT" + (self._mic_note() if self._rec is not None else "")) if stt_ok else "브리핑 요청"
        return True, f"핫키 {self.hotkey}({mode})" + (f", 승인 {self.approve_hotkey}" if self.approve_hotkey else "")

    def _feedback(self, text: str) -> None:
        """명령까지 못 간 누름에 짧게 말한다(``on_feedback``, 없거나 실패하면 조용히)."""
        if self.on_feedback is None:
            return
        try:
            self.on_feedback(text)
        except Exception as e:
            self.log(f"[voice] 말 대답 실패: {type(e).__name__}: {e}")

    def _cue(self) -> None:
        """누름 소리(``press_cue``, 실패는 무시)."""
        if self.press_cue is None:
            return
        try:
            self.press_cue()
        except Exception:
            pass

    def _press(self) -> None:
        """누름: 녹음 시작 → 누름 소리. 시작이 실패하면 로그 + 짧은 안내."""
        if self._recording or self._rec is None:
            return
        try:
            self._rec.start()
            self._recording = True
        except Exception as e:
            hint = f" — {MIC_HELP_MAC}" if sys.platform == "darwin" else ""
            self.log(f"[voice] 녹음 시작 실패: {type(e).__name__}: {e}{hint}")
            self._feedback(MIC_OPEN_FAILED_REPLY)
            return
        self._cue()

    def _release(self, _evt=None) -> None:
        """뗌: 녹음 끝 → 길이·최대 음량 로그 → ``MIN_RECORD_S`` 미만이면 안내, 아니면 받아쓰기 스레드."""
        if not self._recording:
            return
        self._recording = False
        try:
            audio = self._rec.stop()
        except Exception as e:
            self.log(f"[voice] 녹음 끝내기 실패: {type(e).__name__}: {e}")
            self._feedback(MIC_OPEN_FAILED_REPLY)
            return
        peak = _peak(audio)
        self.log(f"[voice] 녹음 {audio.size / STT.SAMPLE_RATE:.1f}초, 최대 음량 {peak:.3f}"
                 + (" (무음)" if peak < SILENT_PEAK else ""))
        if audio.size < STT.SAMPLE_RATE * MIN_RECORD_S:
            self.log(f"[voice] {MIN_RECORD_S:g}초 미만이라 받아쓰지 않음")
            self._feedback(SHORT_PRESS_REPLY)
            return
        threading.Thread(target=self._transcribe, args=(audio, peak), daemon=True).start()

    def _hint(self) -> Optional[str]:
        """whisper 힌트(``hint_fn``). 없거나 실패하면 None."""
        if self.hint_fn is None:
            return None
        try:
            return self.hint_fn() or None
        except Exception as e:
            self.log(f"[input] STT 힌트 실패: {type(e).__name__}: {e}")
            return None

    def _transcribe(self, audio, peak: Optional[float] = None) -> None:
        """받아쓰기 → 결과 로그(빈 것도) → 말이 있으면 ``on_text``, 없으면 짧은 안내(무음이면 마이크 쪽).

        peak : 녹음의 최대 음량(``_release`` 가 잰 값). None 이면 무음 판정을 하지 않는다.
        """
        hint = self._hint()
        t0 = time.monotonic()
        try:
            # 힌트가 없으면 예전 호출 그대로(initial_prompt 를 모르는 STT 대체물과 호환)
            text = self.stt.transcribe(audio, initial_prompt=hint) if hint else self.stt.transcribe(audio)
        except Exception as e:
            self.log(f"[voice] STT 실패: {type(e).__name__}: {e}")
            self._feedback(STT_FAILED_REPLY)
            return
        text = text or ""
        dev = getattr(self.stt, "device_used", "") or getattr(self.stt, "device", "") or "?"
        self.log(f"[voice] 받아쓰기 '{text}' ({time.monotonic() - t0:.1f}초, {dev})")
        if text:
            self.log(f"[나] {text}")
            try:
                self.on_text(text)
            except Exception as e:
                self.log(f"[voice] 명령 처리 오류: {type(e).__name__}: {e}")
            return
        silent = peak is not None and peak < SILENT_PEAK
        self._feedback(MIC_SILENT_REPLY if silent else UNCLEAR_REPLY)

    def stop(self) -> None:
        """핫키·마우스 버튼 해제."""
        if self._mouse is not None:
            try:
                self._mouse.stop()
            except Exception:
                pass
            self._mouse = None
        if not self._handles:
            return
        try:
            keyboard = self._kb if self._kb is not None else self._backend()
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
