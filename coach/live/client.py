"""Live Client Data API 클라이언트(실게임) + ReplaySource(녹화 재생) — 같은 인터페이스.

공통 인터페이스(앱은 둘을 구분하지 않는다)::

    src.get_allgamedata() -> dict | None      # None = 게임 없음/로딩 중/재생 끝
    src.get_state(**parse_kw) -> GameState | None
    src.poll(interval, callback, stop_event=None, max_polls=None) -> int   # callback(data: dict)

TLS 검증 정책(``verify``):
  게임 클라이언트는 https://127.0.0.1:2999 를 Riot 자체 루트 CA("LoL Game Engineering Certificate
  Authority", 자체 서명)로 서명된 인증서로 연다. Riot 은 그 루트를 ``riotgames.pem`` 으로 공개한다.
  ``verify="auto"`` 는 이 pem 을 내려받아 ``~/.lolcoach/`` 에 캐시하고 **그 루트 하나만** 신뢰한다.
  [미확인] 리프 인증서의 이름(SAN)이 127.0.0.1 과 맞는지 — 그래서 루프백에서는 체인만 검증하고
  호스트명 검사는 끈다(``check_hostname=False`` + ``CERT_REQUIRED``, research.md §1.7 의 타협안).
  pem 을 못 구했거나 체인 검증마저 실패하면 **base_url 이 루프백(127.0.0.1/localhost)일 때만** 검증을 끈다.
  근거: 트래픽이 머신 밖으로 나가지 않고 자격 증명도 보내지 않으므로 중간자 위험은 "같은 PC 의 악성
  프로세스"뿐이며, 그 수준의 공격자는 이미 게임 프로세스에도 접근할 수 있다. 루프백이 아닌 주소에는
  검증을 끄지 않는다. 또 환경 프록시(HTTPS_PROXY)를 타지 않도록 ``trust_env=False`` 세션을 쓴다.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Optional, Union
from urllib.parse import urlparse

from coach.live.recorder import Snapshot, load_recording
from coach.live.state import GameState, parse_allgamedata

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://127.0.0.1:2999"
RIOT_CERT_URL = "https://static.developer.riotgames.com/docs/lol/riotgames.pem"
DEFAULT_CERT_CACHE = "~/.lolcoach/riotgames.pem"
ALLGAMEDATA_PATH = "/liveclientdata/allgamedata"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_loopback(url: str) -> bool:
    """URL 호스트가 루프백인가."""
    return (urlparse(url).hostname or "") in LOOPBACK_HOSTS


def fetch_riot_cert(cache_path: Union[str, Path] = DEFAULT_CERT_CACHE, url: str = RIOT_CERT_URL,
                    timeout: float = 5.0, session=None) -> Optional[Path]:
    """riotgames.pem 을 캐시에서 찾거나 내려받아 경로를 돌려준다. 실패하면 None(예외 없음)."""
    p = Path(cache_path).expanduser()
    if p.exists() and p.stat().st_size > 0:
        return p
    try:
        import requests
        sess = session or requests
        r = sess.get(url, timeout=timeout)
        if r.status_code != 200 or "BEGIN CERTIFICATE" not in r.text:
            return None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(r.text, encoding="ascii")
        return p
    except Exception as e:  # 네트워크 없음 등
        log.info("riotgames.pem download failed: %s", e)
        return None


class LiveClient:
    """실게임 Live Client Data API 폴러.

    Parameters
    ----------
    base_url : 기본 https://127.0.0.1:2999
    verify : "auto"(pem 다운로드·캐시, 실패 시 루프백 한정 False) | pem 경로 | False
    timeout : (connect, read) 초. 게임 중 지연을 막으려 짧게.
    session : requests.Session 유사 객체(테스트 주입용). None 이면 지연 생성.
    recorder : coach.live.recorder.Recorder — 주면 성공한 폴을 녹화.
    """

    def __init__(self, base_url: str = DEFAULT_BASE_URL, verify: Union[str, bool, Path] = "auto",
                 timeout: tuple = (0.5, 1.0), cert_url: str = RIOT_CERT_URL,
                 cert_cache: str = DEFAULT_CERT_CACHE, session=None, recorder=None):
        """설정 보관. 네트워크 접근은 첫 요청 때 한다."""
        self.base_url = base_url.rstrip("/")
        self.verify_setting = verify
        self.timeout = timeout
        self.cert_url = cert_url
        self.cert_cache = cert_cache
        self._session = session
        self.recorder = recorder
        self._verify_resolved: Optional[Union[str, bool]] = None
        self._fallback_used = False
        if verify is False and not is_loopback(self.base_url):
            raise ValueError("verify=False is only allowed for loopback base_url")

    @classmethod
    def from_config(cls, cfg, recorder=None) -> "LiveClient":
        """coach.config.Config 로 생성."""
        lc = cfg.live
        return cls(lc.base_url, lc.verify, (lc.connect_timeout, lc.read_timeout), lc.cert_url,
                   lc.cert_cache, recorder=recorder)

    @property
    def session(self):
        """requests.Session(지연 생성). 프록시 무시(trust_env=False) — 루프백 요청이 프록시로 새지 않게."""
        if self._session is None:
            import requests
            self._session = requests.Session()
            self._session.trust_env = False
        return self._session

    def _mount_chain_only_adapter(self, cafile: str) -> None:
        """루프백 base_url 에 '체인만 검증(호스트명 검사 없음)' 어댑터를 단다. 실패해도 조용히 넘어감."""
        if not is_loopback(self.base_url):
            return
        try:
            import ssl
            from requests.adapters import HTTPAdapter

            ctx = ssl.create_default_context(cafile=cafile)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_REQUIRED

            class _ChainOnly(HTTPAdapter):
                """riotgames.pem 루트만 신뢰, 호스트명 불일치 허용(루프백 전용)."""

                def init_poolmanager(self, *a, **kw):
                    """urllib3 풀에 SSL 컨텍스트 주입 + 호스트명 단언 끔."""
                    kw["ssl_context"] = ctx
                    kw["assert_hostname"] = False
                    return super().init_poolmanager(*a, **kw)

            self.session.mount(self.base_url + "/", _ChainOnly())
        except Exception as e:
            log.info("chain-only TLS adapter unavailable: %s", e)

    def resolve_verify(self) -> Union[str, bool]:
        """requests 에 넘길 verify 값 결정(캐시). 위 모듈 docstring 의 정책 참조."""
        if self._verify_resolved is not None:
            return self._verify_resolved
        v = self.verify_setting
        if v == "auto":
            pem = fetch_riot_cert(self.cert_cache, self.cert_url)
            if pem is not None:
                v = str(pem)
            elif is_loopback(self.base_url):
                v = False
            else:
                raise RuntimeError("riotgames.pem unavailable and base_url is not loopback")
        elif v not in (False, None):
            v = str(Path(str(v)).expanduser())
        else:
            v = False
        if isinstance(v, str):
            self._mount_chain_only_adapter(v)
        self._verify_resolved = v
        if v is False:
            self._silence_insecure_warning()
        return v

    @staticmethod
    def _silence_insecure_warning() -> None:
        """루프백 검증 끔에 따른 urllib3 InsecureRequestWarning 을 끈다(로그 홍수 방지)."""
        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass

    def _get_json(self, path: str, params: Optional[dict] = None):
        """GET → JSON(dict/list). 연결 실패·비 200·JSON 아님 → None. SSL 오류 시 루프백 한정 1회 폴백."""
        import requests
        url = self.base_url + path
        verify = self.resolve_verify()
        try:
            r = self.session.get(url, params=params, verify=verify, timeout=self.timeout)
        except requests.exceptions.SSLError as e:
            if verify is not False and is_loopback(self.base_url) and not self._fallback_used:
                # [Hypothesis] pem 은 맞지만 호스트명(SAN) 불일치 — 루프백이므로 검증 끄고 재시도
                log.warning("TLS verify with riotgames.pem failed (%s); falling back to verify=False on loopback", e)
                self._fallback_used = True
                self._verify_resolved = False
                self._silence_insecure_warning()
                return self._get_json(path, params)
            return None
        except requests.exceptions.RequestException:
            return None
        if r.status_code != 200:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def get_allgamedata(self) -> Optional[dict]:
        """``/liveclientdata/allgamedata``. 게임 없음/로딩 중(gameData 없음)이면 None."""
        data = self._get_json(ALLGAMEDATA_PATH)
        if not isinstance(data, dict) or "gameData" not in data:
            return None
        if self.recorder is not None:
            try:
                self.recorder.record(data)
            except Exception as e:
                log.warning("recording failed: %s", e)
        return data

    def get_state(self, **parse_kw) -> Optional[GameState]:
        """get_allgamedata + parse_allgamedata."""
        d = self.get_allgamedata()
        return None if d is None else parse_allgamedata(d, **parse_kw)

    def get_endpoint(self, name: str, riot_id: Optional[str] = None, event_id: Optional[int] = None):
        """개별 엔드포인트(``/liveclientdata/<name>``). 플레이어별(playeritems 등)은 ``?riotId=이름#태그``,
        eventdata 는 ``?eventID=`` (다음에 기대하는 이벤트 ID). 실패 시 None."""
        params = {}
        if riot_id is not None:
            params["riotId"] = riot_id
        if event_id is not None:
            params["eventID"] = int(event_id)
        return self._get_json(f"/liveclientdata/{name}", params or None)

    def poll(self, interval: float, callback: Callable[[dict], None], stop_event: Optional[threading.Event] = None,
             max_polls: Optional[int] = None, max_backoff: float = 5.0,
             sleep: Callable[[float], None] = time.sleep) -> int:
        """interval 초마다 폴링해 데이터가 있으면 callback(data). 실패 시 간격을 2배씩 max_backoff 까지 늘림.

        stop_event 가 set 되거나 max_polls(시도 횟수)에 닿으면 종료. 반환: callback 호출 횟수.
        """
        delay = interval
        n_cb = 0
        attempts = 0
        while not (stop_event is not None and stop_event.is_set()):
            if max_polls is not None and attempts >= max_polls:
                break
            attempts += 1
            data = self.get_allgamedata()
            if data is None:
                delay = min(max_backoff, max(interval, delay * 2))
            else:
                delay = interval
                callback(data)
                n_cb += 1
            if stop_event is not None:
                if stop_event.wait(delay):
                    break
            else:
                sleep(delay)
        return n_cb


class ReplaySource:
    """녹화(JSONL/.gz) 또는 스냅샷 목록을 LiveClient 와 같은 인터페이스로 재생.

    speed : 재생 배속(1.0 = 실시간, 4.0 = ×4). 0 이하면 대기 없이 즉시 다음 스냅샷.
    loop : 끝나면 처음부터 반복.
    get_allgamedata() 는 (a) speed>0 이면 시작 후 경과 벽시계 × speed 에 해당하는 스냅샷을,
    (b) speed<=0 이면 호출마다 다음 스냅샷을 돌려준다. 끝나면 None.
    """

    def __init__(self, source: Union[str, Path, Iterable[Snapshot]], speed: float = 1.0, loop: bool = False,
                 clock: Callable[[], float] = time.monotonic):
        """source: 녹화 파일 경로 또는 Snapshot 이터러블."""
        if isinstance(source, (str, Path)):
            self.snapshots = load_recording(source)
        else:
            self.snapshots = list(source)
        self.speed = float(speed)
        self.loop = loop
        self.clock = clock
        self._start: Optional[float] = None
        self._cursor = 0

    def __len__(self) -> int:
        """스냅샷 수."""
        return len(self.snapshots)

    def __iter__(self):
        """Snapshot 순회(대기 없음)."""
        return iter(self.snapshots)

    @property
    def game_times(self) -> list:
        """각 스냅샷의 게임 시간."""
        return [s.game_time for s in self.snapshots]

    def _timeline(self, i: int) -> float:
        """i 번째 스냅샷의 녹화 기준 경과 시간(벽시계, 첫 스냅샷 = 0)."""
        return self.snapshots[i].wall_time - self.snapshots[0].wall_time

    def reset(self) -> None:
        """처음으로 되감기."""
        self._start = None
        self._cursor = 0

    def get_allgamedata(self) -> Optional[dict]:
        """현재 재생 위치의 allgamedata(끝이면 None)."""
        if not self.snapshots:
            return None
        if self.speed <= 0:
            if self._cursor >= len(self.snapshots):
                if not self.loop:
                    return None
                self._cursor = 0
            d = self.snapshots[self._cursor].data
            self._cursor += 1
            return d
        now = self.clock()
        if self._start is None:
            self._start = now
        elapsed = (now - self._start) * self.speed
        total = self._timeline(len(self.snapshots) - 1)
        if elapsed > total:
            if not self.loop:
                return None
            elapsed = elapsed % total if total > 0 else 0.0
        # 경과 시간 이하인 마지막 스냅샷
        idx = 0
        for i in range(len(self.snapshots)):
            if self._timeline(i) <= elapsed:
                idx = i
            else:
                break
        return self.snapshots[idx].data

    def get_state(self, **parse_kw) -> Optional[GameState]:
        """get_allgamedata + parse_allgamedata."""
        d = self.get_allgamedata()
        return None if d is None else parse_allgamedata(d, **parse_kw)

    def poll(self, interval: float, callback: Callable[[dict], None], stop_event: Optional[threading.Event] = None,
             max_polls: Optional[int] = None, sleep: Callable[[float], None] = time.sleep, **_ignored) -> int:
        """모든 스냅샷을 녹화 간격/speed 만큼 쉬며 callback(data). interval 은 인터페이스 호환용(무시).

        반환: callback 호출 횟수. loop=True 면 stop_event/max_polls 로만 끝난다.
        """
        n = 0
        while True:
            for i, snap in enumerate(self.snapshots):
                if stop_event is not None and stop_event.is_set():
                    return n
                if max_polls is not None and n >= max_polls:
                    return n
                if i > 0 and self.speed > 0:
                    sleep(max(0.0, (self._timeline(i) - self._timeline(i - 1)) / self.speed))
                callback(snap.data)
                n += 1
            if not self.loop or not self.snapshots:
                return n
