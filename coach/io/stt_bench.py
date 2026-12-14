"""STT 지연·정확도 측정(스펙 §6.5 "맥북에서 small/medium 의 지연·정확도를 재서 기본값을 정한다").

마이크 없이 돈다: macOS ``say -v Yuna`` 로 음성 명령 10문장을 16kHz 모노 WAV 로 만들고(앞뒤 0.25초 무음 —
푸시투토크 녹음 흉내), 앱과 **같은 경로**(``coach.io.input.STT.transcribe``)로 받아쓴다.

재는 것(문장마다 ``--repeat`` 회, 모델은 미리 올리고 무음 1회로 데운 뒤):
  · 지연 = ``transcribe()`` 호출 시간(버튼을 뗀 뒤 텍스트가 나올 때까지와 같다 — 녹음 정지는 즉시)
  · 받아쓰기 일치 = 띄어쓰기·문장부호를 뺀 글자가 원문과 같은가
  · 명령 일치 = ``normalize_utterance`` → ``route`` 결과(주문이면 대상·주문·동작)가 원문으로 만든 것과 같은가
    — 실제로 중요한 지표(받아쓰기가 조금 달라도 같은 명령이면 맞음)
  · 힌트 유무 = ``hint_prompt(그 판 챔피언)`` 을 initial_prompt 로 줄 때와 안 줄 때

실행(저장소 루트, 첫 실행은 모델 다운로드 — small ≈ 0.5GB, medium ≈ 1.5GB):
  .venv/bin/python -m coach.io.stt_bench
  .venv/bin/python -m coach.io.stt_bench --models small,medium --devices cpu,mps --repeat 3 --out /tmp/sttb

**실제 목소리 모드**(두 번째 실게임 시험 2026-12-14 — 합성 음성 10/10 인데 실게임에서 오인식이 나왔다):
  .venv/bin/python -m coach.io.stt_bench --record            # 게임 밖에서: 대표 명령 ~20개를 하나씩 보여 준다.
      Enter → 녹음 시작, 읽고 Enter → 정지, Enter → 저장(r = 다시). 16kHz WAV + 정답 문장(labels.jsonl)을
      ~/.lolcoach/voice_clips/ 에 둔다(내 목소리 — 저장소에 넣지 않는다).
  .venv/bin/python -m coach.io.stt_bench --clips ~/.lolcoach/voice_clips   # medium vs large-v3-turbo(mps, int8)
      모델별 문장당 지연과 명령 정확도(앱과 같은 정규화·받아쓰기 보정 뒤 — 되묻고 맞힌 수 따로)를 표로.
      large-v3-turbo 는 처음에 약 1.6GB 를 내려받는다(--models 로 바꿀 수 있다).

[Hypothesis] 합성 음성(Yuna)은 사람 목소리·게임 소리·마이크 잡음보다 쉽다 — 정확도는 상한으로 읽을 것.
[Hypothesis] 게임이 CPU 를 쓰는 중에는 CPU 지연이 늘어난다(이 측정은 게임 없이 한다).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

# (말할 문장, 설명). 스펙 §6.5 의 말투·명령을 고루 담는다.
SENTENCES = [
    ("케틀 노플", "줄임말+노플"),
    ("다리 노텔", "앞부분+노텔"),
    ("카사 노점", "줄임말+노점"),
    ("적 원딜 플", "포지션 기록"),
    ("케틀 플 언제", "주문 조회"),
    ("케틀 통찰 있어", "통찰 고치기"),
    ("지금 뭐 사", "즉답 구매"),
    ("용 언제", "즉답 타이머"),
    ("바론 언제", "즉답 타이머"),
    ("조용히", "조용히"),
]
# 가상의 판(10명). 힌트와 명령 해석에 쓴다.
GAME_NAMES = ["가렌", "리 신", "아리", "카이사", "노틸러스", "다리우스", "녹턴", "제드", "케이틀린", "쓰레쉬"]
PAD_SECONDS = 0.25
SR = 16000

# ── 실제 목소리 모드(--record / --clips) ──
VOICE_CLIPS_DIR = "~/.lolcoach/voice_clips"   # 저장소 밖(내 목소리 녹음은 커밋하지 않는다)
LABELS_FILE = "labels.jsonl"                   # 한 줄에 {"file", "text", "desc", "names", "recorded"}
MIN_CLIP_S = 0.3                               # 이보다 짧으면 다시 녹음(앱의 너무 짧은 누름과 같은 기준)
CLIP_MODELS = "medium,large-v3-turbo"
# 녹음용 판(두 번째 실게임 시험의 적 이렐리아·카서스·브랜드 + 채움). 힌트와 명령 해석에 쓴다.
RECORD_GAME = ["가렌", "리 신", "아리", "카이사", "노틸러스", "이렐리아", "카서스", "브랜드", "케이틀린", "쓰레쉬"]
# 녹음할 대표 명령 20개(말투·주문·포지션·즉답·대화). 실게임 오인식 문장 2개 포함.
RECORD_SENTENCES = [
    ("케틀 노플", "줄임말+노플"),
    ("카서스 탈진 없어", "실게임 오인식('가오스 설진 없어')"),
    ("적 미드 노텔", "실게임 오인식('자꾸 미드 노텔')"),
    ("이렐리아 노플", "이름+노플"),
    ("브랜드 노점", "노점(점화)"),
    ("리신 노플", "붙여 쓴 이름"),
    ("노틸 노플", "앞부분 줄임말"),
    ("탑 텔 빠짐", "포지션+빠짐"),
    ("적 원딜 플", "포지션 기록"),
    ("서폿 노힐", "포지션+노힐"),
    ("우리 정글 강타 있음", "우리 팀 돌아옴"),
    ("카서스 플 있음", "돌아옴 보고"),
    ("케틀 플 언제", "주문 조회"),
    ("케틀 통찰 있어", "통찰 고치기"),
    ("지금 뭐 사", "즉답 구매"),
    ("용 언제", "즉답 타이머"),
    ("바론 언제", "즉답 타이머"),
    ("조용히", "조용히"),
    ("취소", "취소"),
    ("안녕", "대화(LLM)"),
]


def synth(text: str, path: Path, voice: str = "Yuna") -> None:
    """``say`` 로 16kHz 모노 16비트 WAV 생성."""
    subprocess.run(["say", "-v", voice, "--file-format=WAVE", "--data-format=LEI16@16000", "-o", str(path), text],
                   check=True, capture_output=True)


def load_wav(path: Path, pad: float = PAD_SECONDS):
    """WAV → float32 numpy(앞뒤 무음 pad 초)."""
    import numpy as np
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2, "16k mono s16 필요"
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
    z = np.zeros(int(SR * pad), dtype="float32")
    return np.concatenate([z, data, z])


def command_key(text: str, names=GAME_NAMES) -> tuple:
    """받아쓴 문장 → 비교용 명령 키(앱과 같은 정규화·라우팅)."""
    from coach.io.commands import route
    from coach.io.voice_text import compact, normalize_utterance
    from coach.live.spells import parse_spell_command
    norm = normalize_utterance(text, names)
    cmd = route(norm, names)
    if cmd.kind == "spell":
        sc = parse_spell_command(cmd.arg, names)
        return ("spell", sc.champion or sc.position, sc.spell, sc.action, sc.team) if sc else ("spell", None)
    if cmd.kind == "cosmic":
        who = next((n for n in names if n in norm), None)
        c = compact(norm)
        val = "no" if "없" in c else ("unknown" if "몰" in c else "yes")
        return ("cosmic", who, val)
    if cmd.kind == "quick":
        return ("quick", cmd.arg)
    return (cmd.kind,)


def run(models, devices, compute: str, repeat: int, out: Path, voice: str = "Yuna",
        prompts=(False, True)) -> list:
    """측정 실행 → 설정별 결과 dict 목록(문장별 상세 포함). 결과 JSON 을 out 에 쓴다."""
    from coach.io.input import STT
    from coach.io.voice_text import compact, hint_prompt
    out.mkdir(parents=True, exist_ok=True)
    clips = []
    for i, (text, _) in enumerate(SENTENCES):
        p = out / f"s{i:02d}.wav"
        if not p.exists():
            synth(text, p, voice)
        clips.append((text, load_wav(p)))
    hint = hint_prompt(GAME_NAMES)
    results = []
    for model in models:
        for dev in devices:
            ct = compute
            stt = STT(model_size=model, device=dev, compute_type=ct)
            t0 = time.perf_counter()
            try:
                m = stt._ensure()
            except Exception as e:
                print(f"[bench] {model}/{dev}/{ct} 로드 실패: {type(e).__name__}: {e}", flush=True)
                continue
            load_s = time.perf_counter() - t0
            stt.warmup()
            ptoks = None
            try:
                ptoks = len(m.hf_tokenizer.encode(" " + hint.strip(), add_special_tokens=False).ids)
            except Exception:
                pass
            for use_prompt in prompts:
                rows = []
                for text, audio in clips:
                    lat, got = [], ""
                    for _ in range(repeat):
                        t1 = time.perf_counter()
                        got = stt.transcribe(audio, initial_prompt=hint if use_prompt else None)
                        lat.append(time.perf_counter() - t1)
                    rows.append({"ref": text, "got": got, "lat": lat, "audio_s": round(len(audio) / SR, 2),
                                 "exact": compact(got) == compact(text),
                                 "cmd_ok": command_key(got) == command_key(text)})
                allv = [x for r in rows for x in r["lat"]]
                med = [statistics.median(r["lat"]) for r in rows]
                res = {"model": model, "device": stt.device_used or dev, "compute": ct, "prompt": use_prompt,
                       "load_s": round(load_s, 1),
                       "prompt_tokens": ptoks if use_prompt else 0,
                       "mean_s": round(statistics.mean(allv), 3), "p50_s": round(statistics.median(med), 3),
                       "p90_s": round(sorted(med)[max(0, int(round(0.9 * len(med))) - 1)], 3),
                       "max_s": round(max(allv), 3),
                       "exact": sum(r["exact"] for r in rows), "cmd_ok": sum(r["cmd_ok"] for r in rows),
                       "n": len(rows), "rows": rows}
                results.append(res)
                print(f"[bench] {model:6s} {dev:3s} {ct:12s} prompt={'Y' if use_prompt else 'N'} "
                      f"mean={res['mean_s']:.3f}s p50={res['p50_s']:.3f}s max={res['max_s']:.3f}s "
                      f"exact={res['exact']}/{res['n']} cmd={res['cmd_ok']}/{res['n']}", flush=True)
            del stt
    (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return results


def table(results: list) -> str:
    """결과 → 마크다운 표(요약) + 틀린 받아쓰기 목록."""
    lines = ["| 모델 | 장치 | 연산 | 힌트 | 문장당 평균 | 중앙값 | 최대 | 받아쓰기 일치 | 명령 일치 | 로드 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['model']} | {r['device']} | {r['compute']} | {'있음' if r['prompt'] else '없음'} | "
                     f"{r['mean_s']:.2f}s | {r['p50_s']:.2f}s | {r['max_s']:.2f}s | {r['exact']}/{r['n']} | "
                     f"{r['cmd_ok']}/{r['n']} | {r['load_s']}s |")
    miss = []
    for r in results:
        for row in r["rows"]:
            if not row["cmd_ok"] or not row["exact"]:
                miss.append(f"- {r['model']}/{r['device']}/힌트{'O' if r['prompt'] else 'X'}: "
                            f"'{row['ref']}' → '{row['got']}'{'' if row['cmd_ok'] else ' (명령 틀림)'}")
    return "\n".join(lines) + ("\n\n틀린 받아쓰기:\n" + "\n".join(miss) if miss else "")


# ─────────────────────────── 실제 목소리 모드 ───────────────────────────
def save_wav(path: Path, audio) -> None:
    """float32 모노 16kHz 배열 → 16비트 WAV(-1~1 로 자른다)."""
    import numpy as np
    data = (np.clip(np.asarray(audio, dtype="float32"), -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())


def save_clip(out_dir: Path, text: str, audio, *, names=None, desc: str = "") -> Path:
    """녹음 하나를 ``out_dir`` 에 WAV 로 저장하고 정답 줄을 ``LABELS_FILE`` 에 덧붙인다 → WAV 경로.

    파일 이름은 ``clip-<날짜시각>-<번호>.wav``(예전 녹음을 덮어쓰지 않는다). names = 그 녹음의 판(힌트·해석용).
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    n = 1
    while (out_dir / f"clip-{stamp}-{n:03d}.wav").exists():
        n += 1
    path = out_dir / f"clip-{stamp}-{n:03d}.wav"
    save_wav(path, audio)
    label = {"file": path.name, "text": text, "desc": desc, "names": list(names or RECORD_GAME),
             "recorded": _dt.datetime.now().isoformat(timespec="seconds")}
    with open(out_dir / LABELS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(label, ensure_ascii=False) + "\n")
    return path


def record_session(out_dir, sentences=None, *, input_fn=input, recorder=None, print_fn=print,
                   names=None) -> list:
    """대표 명령을 하나씩 보여 주고 사용자의 목소리를 녹음해 저장한다(``--record``, 게임 밖에서) → 저장한 WAV 경로 목록.

    문장마다: Enter → 녹음 시작, 읽고 Enter → 정지, Enter → 저장(r = 다시 녹음). 시작 때 s = 건너뛰기, q = 끝내기.
    ``MIN_CLIP_S`` 초보다 짧으면 다시 녹음한다. recorder/input_fn/print_fn 은 테스트 주입용(기본: 마이크 녹음기
    ``coach.io.input._Recorder``, 콘솔). 녹음은 ``out_dir``(기본 ``VOICE_CLIPS_DIR``)에만 남는다.
    """
    sentences = list(sentences or RECORD_SENTENCES)
    names = list(names or RECORD_GAME)
    if recorder is None:
        from coach.io.input import _Recorder
        recorder = _Recorder(SR)
    out_dir = Path(out_dir)
    print_fn(f"녹음 {len(sentences)}문장 → {out_dir} (이 컴퓨터에만 저장). 가상의 판: {', '.join(names)}")
    saved = []
    i = 0
    while i < len(sentences):
        text, desc = sentences[i]
        print_fn(f"[{i + 1}/{len(sentences)}] 말할 문장: 「{text}」 ({desc})")
        k = input_fn("  Enter = 녹음 시작 (s = 건너뛰기, q = 끝내기): ").strip().lower()
        if k == "q":
            break
        if k == "s":
            i += 1
            continue
        recorder.start()
        input_fn("  녹음 중… 다 읽었으면 Enter: ")
        audio = recorder.stop()
        secs = len(audio) / SR
        if secs < MIN_CLIP_S:
            print_fn(f"  너무 짧아요({secs:.1f}초) — 다시 녹음합니다.")
            continue
        peak = float(abs(audio).max()) if len(audio) else 0.0
        k = input_fn(f"  {secs:.1f}초, 최대 음량 {peak:.2f}. Enter = 저장하고 다음, r = 다시: ").strip().lower()
        if k == "r":
            continue
        path = save_clip(out_dir, text, audio, names=names, desc=desc)
        saved.append(path)
        print_fn(f"  저장: {path}")
        i += 1
    print_fn(f"끝: {len(saved)}개 저장. 비교: python -m coach.io.stt_bench --clips {out_dir}")
    return saved


def load_clips(clip_dir) -> list:
    """``clip_dir`` 의 ``LABELS_FILE`` → [(정답 dict, float32 오디오)]. 폴더·파일이 없거나 WAV 가 없으면 건너뛴다."""
    d = Path(clip_dir)
    lf = d / LABELS_FILE
    if not lf.exists():
        return []
    out = []
    for line in lf.read_text(encoding="utf-8").splitlines():
        try:
            lab = json.loads(line)
            out.append((lab, load_wav(d / lab["file"], pad=0.0)))
        except Exception:
            continue
    return out


def needs_confirm(text: str, names) -> bool:
    """받아쓴 말이 앱에서 '고친 뜻으로 되묻기'(중간 확신 보정)를 거치는가."""
    from coach.io.commands import route
    from coach.io.voice_text import FUZZY_HIGH, interpret_utterance
    it = interpret_utterance(text, names)
    return bool(it.guesses) and it.confidence < FUZZY_HIGH and route(it.text, names).kind in ("spell", "cosmic")


def bench_clips(clip_dir, models, device: str = "mps", compute: str = "int8", *, stt_factory=None,
                hint: bool = True, print_fn=print) -> list:
    """녹음한 실제 목소리로 모델별 지연·명령 정확도를 잰다(``--clips``) → 모델별 결과 dict 목록.

    앱과 같은 경로: ``STT.transcribe``(그 녹음의 판 이름 힌트) → ``command_key``(정규화 + 받아쓰기 보정 + 라우팅).
    결과 키: model, device(실제로 올린 장치 — mps 실패면 cpu), compute, n, cmd_ok(명령 일치), confirm(그중 되묻고 맞힌 수),
    exact(받아쓰기 글자 일치), mean_s·p50_s·max_s(문장당 받아쓰기 시간), load_s, rows(문장별).
    stt_factory : 테스트 주입(기본 ``coach.io.input.STT``). 모델 로드가 실패하면(내려받기 실패 등) 그 모델은 건너뛴다.
    """
    from coach.io.voice_text import compact, hint_prompt
    if stt_factory is None:
        from coach.io.input import STT as stt_factory
    clips = load_clips(clip_dir)
    if not clips:
        print_fn(f"[bench] 녹음 없음: {clip_dir} — 먼저 python -m coach.io.stt_bench --record")
        return []
    results = []
    for model in models:
        stt = stt_factory(model_size=model, device=device, compute_type=compute)
        t0 = time.perf_counter()
        try:
            stt._ensure()
        except Exception as e:
            print_fn(f"[bench] {model}/{device}/{compute} 로드 실패: {type(e).__name__}: {e}")
            continue
        load_s = time.perf_counter() - t0
        stt.warmup()
        rows = []
        for lab, audio in clips:
            names = lab.get("names") or RECORD_GAME
            t1 = time.perf_counter()
            got = stt.transcribe(audio, initial_prompt=hint_prompt(names) if hint else None)
            lat = time.perf_counter() - t1
            ok = command_key(got, names) == command_key(lab["text"], names)
            rows.append({"ref": lab["text"], "got": got, "lat": [lat], "file": lab.get("file"),
                         "exact": compact(got) == compact(lab["text"]), "cmd_ok": ok,
                         "confirm": ok and needs_confirm(got, names)})
        lats = [r["lat"][0] for r in rows]
        res = {"model": model, "device": getattr(stt, "device_used", "") or device, "compute": compute,
               "prompt": hint, "load_s": round(load_s, 1), "n": len(rows),
               "mean_s": round(statistics.mean(lats), 3), "p50_s": round(statistics.median(lats), 3),
               "max_s": round(max(lats), 3), "exact": sum(r["exact"] for r in rows),
               "cmd_ok": sum(r["cmd_ok"] for r in rows), "confirm": sum(r["confirm"] for r in rows), "rows": rows}
        results.append(res)
        print_fn(f"[bench] {model} {res['device']} {compute} mean={res['mean_s']:.3f}s cmd={res['cmd_ok']}/{res['n']} "
                 f"(되묻고 맞음 {res['confirm']})")
        del stt
    return results


def clips_table(results: list) -> str:
    """실제 목소리 결과 → 마크다운 표 + 틀린 명령 목록."""
    lines = ["| 모델 | 장치 | 연산 | 문장당 평균 | 중앙값 | 최대 | 명령 일치 | 그중 되물은 뒤 맞음 | 받아쓰기 일치 | 로드 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['model']} | {r['device']} | {r['compute']} | {r['mean_s']:.2f}s | {r['p50_s']:.2f}s | "
                     f"{r['max_s']:.2f}s | {r['cmd_ok']}/{r['n']} | {r['confirm']} | {r['exact']}/{r['n']} | "
                     f"{r['load_s']}s |")
    miss = [f"- {r['model']}: '{row['ref']}' → '{row['got']}'" for r in results for row in r["rows"]
            if not row["cmd_ok"]]
    return "\n".join(lines) + ("\n\n명령이 틀린 받아쓰기:\n" + "\n".join(miss) if miss else "")


def main(argv=None) -> int:
    """CLI 진입점."""
    ap = argparse.ArgumentParser(description="faster-whisper 한국어 명령 받아쓰기 지연·정확도 측정(macOS say 사용)")
    ap.add_argument("--models", default=None, help="기본: 합성 모드 small,medium · --clips 모드 " + CLIP_MODELS)
    ap.add_argument("--devices", default=None, help="cpu,mps (mps 는 CTranslate2 실험 백엔드). 기본: 합성 cpu · "
                                                    "--clips 는 macOS 면 mps")
    ap.add_argument("--compute", default="int8")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--voice", default="Yuna")
    ap.add_argument("--out", default="")
    ap.add_argument("--no-prompt-compare", action="store_true", help="힌트 있는 경우만 잰다")
    ap.add_argument("--record", nargs="?", const=VOICE_CLIPS_DIR, default=None, metavar="DIR",
                    help=f"실제 목소리 녹음(게임 밖에서, 기본 {VOICE_CLIPS_DIR})")
    ap.add_argument("--clips", default=None, metavar="DIR", help="녹음한 목소리로 모델 비교(--record 결과 폴더)")
    a = ap.parse_args(argv)
    split = (lambda v: [x.strip() for x in v.split(",") if x.strip()])
    if a.record is not None:
        record_session(Path(os.path.expanduser(a.record)))
        return 0
    if a.clips is not None:
        devices = split(a.devices) if a.devices else ["mps" if sys.platform == "darwin" else "cpu"]
        res = []
        for dev in devices:
            res += bench_clips(Path(os.path.expanduser(a.clips)), split(a.models or CLIP_MODELS), dev, a.compute)
        print()
        print(clips_table(res))
        return 0
    a.models = a.models or "small,medium"
    a.devices = a.devices or "cpu"
    if sys.platform != "darwin":
        print("macOS `say` 가 필요합니다.", file=sys.stderr)
        return 2
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="stt_bench_"))
    res = run([m.strip() for m in a.models.split(",") if m.strip()],
              [d.strip() for d in a.devices.split(",") if d.strip()], a.compute, a.repeat, out, a.voice,
              prompts=(True,) if a.no_prompt_compare else (False, True))
    print()
    print(table(res))
    print(f"\n상세: {out / 'results.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
