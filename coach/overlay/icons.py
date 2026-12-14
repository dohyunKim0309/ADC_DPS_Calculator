"""오버레이용 DDragon 아이콘 캐시(`~/.lolcoach/icons/<버전>/<champion|spell|item>/<키>.png`).

웹 화면은 상태 JSON 의 `icon_base`(= `IconCache.base_url()`) 뒤에 `champion/<Key>.png`, `spell/<Key>.png`,
`item/<id>.png` 를 붙여 읽는다(공유 계약). 파일이 없으면 웹이 이름 글자를 그리므로, 여기서는
받을 수 있으면 받아 두고 못 받으면 조용히 None 을 준다(예외 없음).

- 출처: `https://ddragon.leagueoflegends.com/cdn/<ver>/img/<champion|spell|item>/<key>.png`
- 실패한 키는 `retry_after` 초 동안 다시 받지 않는다(0.5초 갱신마다 네트워크를 두드리지 않게).
- 키는 영숫자·`_`·`.`·`-` 만 허용(게임 데이터가 경로를 만들지 못하게).
- `ensure_for_state` 는 백그라운드 스레드에서 불러도 된다(같은 키는 한 번만 받는다).
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("coach.overlay")

DDRAGON_IMG = "https://ddragon.leagueoflegends.com/cdn/{ver}/img/{kind}/{key}.png"
KINDS = ("champion", "spell", "item")
DEFAULT_ROOT = "~/.lolcoach/icons"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_SAFE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")

Fetch = Callable[[str], Optional[bytes]]


def http_fetch(url: str, timeout: float = 5.0) -> Optional[bytes]:
    """기본 내려받기: 200 이면 본문, 아니면 None. 네트워크 오류도 None(예외 없음)."""
    try:
        import requests  # 지연 import — 테스트·오프라인에서 강제하지 않는다
    except ImportError:
        return None
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "lolcoach-overlay/0.1"})
    except Exception:  # requests.RequestException 외 소켓 오류까지
        return None
    return r.content if r.status_code == 200 and r.content else None


def _safe_key(key) -> Optional[str]:
    """정수(아이템 id)·문자열 키를 파일 이름으로 쓸 수 있는 문자열로. 안 되면 None."""
    if isinstance(key, bool) or key is None:
        return None
    if isinstance(key, int):
        key = str(key)
    if not isinstance(key, str) or not _SAFE.match(key) or ".." in key:
        return None
    return key


class IconCache:
    """DDragon 이미지 캐시.

    Args:
        version: DDragon 버전(예 "16.24.1") — 캐시 하위 폴더 이름이자 URL 버전.
        root: 캐시 루트(기본 `~/.lolcoach/icons`).
        fetch: `url -> bytes | None`(실패는 None 또는 예외). 기본 `http_fetch`. 테스트는 가짜를 넣는다.
        retry_after: 실패한 키를 다시 시도하기까지 초.
        clock: 단조 시계(테스트 주입용).
    """

    def __init__(self, version: str, root: Optional[os.PathLike | str] = None,
                 fetch: Optional[Fetch] = None, *, retry_after: float = 300.0,
                 clock: Callable[[], float] = time.monotonic):
        safe_ver = _safe_key(str(version))
        if safe_ver is None:
            raise ValueError(f"이상한 DDragon 버전: {version!r}")
        self.version = safe_ver
        self.root = Path(root if root is not None else DEFAULT_ROOT).expanduser()
        self.fetch: Fetch = fetch or http_fetch
        self.retry_after = float(retry_after)
        self.clock = clock
        self._lock = threading.Lock()          # 내려받기 직렬화(같은 키 중복 방지)
        self._failed: dict[tuple[str, str], float] = {}

    @property
    def dir(self) -> Path:
        """이 버전의 캐시 폴더(`<root>/<version>`)."""
        return self.root / self.version

    def base_url(self) -> str:
        """웹에 줄 `icon_base`: `file:///…/icons/<버전>/`(끝 슬래시 포함)."""
        return self.dir.absolute().as_uri() + "/"

    def path(self, kind: str, key) -> Optional[Path]:
        """캐시 파일 경로(존재 여부 무관). 종류·키가 이상하면 None."""
        k = _safe_key(key)
        if kind not in KINDS or k is None:
            return None
        return self.dir / kind / f"{k}.png"

    def ensure(self, kind: str, key) -> Optional[Path]:
        """캐시에 있으면 그 경로, 없으면 받아서 경로. 받지 못하면 None(예외 없음)."""
        p = self.path(kind, key)
        if p is None:
            return None
        if p.is_file():
            return p
        tag = (kind, p.stem)
        with self._lock:
            if p.is_file():                    # 다른 스레드가 방금 받음
                return p
            failed_at = self._failed.get(tag)
            if failed_at is not None and self.clock() - failed_at < self.retry_after:
                return None
            url = DDRAGON_IMG.format(ver=self.version, kind=kind, key=p.stem)
            try:
                data = self.fetch(url)
            except Exception as e:             # 가짜/진짜 fetch 의 어떤 오류도 None 으로
                log.debug("[overlay] 아이콘 받기 실패 %s: %s", url, e)
                data = None
            if not data or not bytes(data[:8]) == PNG_MAGIC:
                self._failed[tag] = self.clock()
                return None
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_name(p.name + ".part")
                tmp.write_bytes(bytes(data))
                os.replace(tmp, p)
            except OSError as e:
                log.warning("[overlay] 아이콘 저장 실패 %s: %s", p, e)
                self._failed[tag] = self.clock()
                return None
            self._failed.pop(tag, None)
            return p

    @staticmethod
    def keys_for_state(state) -> list[tuple[str, str]]:
        """상태 JSON(공유 계약)에서 필요한 (종류, 키) 목록 — 적 초상화·주문, 구매 목표·하위템. 모양이 이상하면 건너뛴다."""
        out: list[tuple[str, str]] = []

        def add(kind, key):
            k = _safe_key(key)
            if k is not None and (kind, k) not in out:
                out.append((kind, k))

        if not isinstance(state, dict):
            return out
        for e in state.get("enemies") or []:
            if not isinstance(e, dict):
                continue
            add("champion", e.get("champion"))
            for s in e.get("spells") or []:
                if isinstance(s, dict):
                    add("spell", s.get("key"))
        buy = state.get("buy")
        if isinstance(buy, dict):
            tgt = buy.get("target")
            if isinstance(tgt, dict):
                add("item", tgt.get("id"))
            for it in buy.get("now") or []:
                if isinstance(it, dict):
                    add("item", it.get("id"))
        return out

    def ensure_for_state(self, state) -> None:
        """상태에 나오는 아이콘을 전부 확보(없는 것만 받는다). 예외 없음 — 백그라운드 스레드용."""
        for kind, key in self.keys_for_state(state):
            try:
                self.ensure(kind, key)
            except Exception as e:  # 방어: 어떤 경우에도 호출자 스레드를 죽이지 않는다
                log.debug("[overlay] 아이콘 확보 오류 %s/%s: %s", kind, key, e)

    def missing_for_state(self, state) -> list[tuple[str, str]]:
        """상태에 나오지만 아직 캐시에 없는 (종류, 키) — 호스트가 백그라운드 받기 여부를 정할 때 쓴다."""
        miss = []
        for kind, key in self.keys_for_state(state):
            p = self.path(kind, key)
            if p is not None and not p.is_file():
                miss.append((kind, key))
        return miss
