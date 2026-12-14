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

[Hypothesis] 합성 음성(Yuna)은 사람 목소리·게임 소리·마이크 잡음보다 쉽다 — 정확도는 상한으로 읽을 것.
[Hypothesis] 게임이 CPU 를 쓰는 중에는 CPU 지연이 늘어난다(이 측정은 게임 없이 한다).
"""
from __future__ import annotations

import argparse
import json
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
        return ("spell", sc.champion or sc.position, sc.spell, sc.action) if sc else ("spell", None)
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


def main(argv=None) -> int:
    """CLI 진입점."""
    ap = argparse.ArgumentParser(description="faster-whisper 한국어 명령 받아쓰기 지연·정확도 측정(macOS say 사용)")
    ap.add_argument("--models", default="small,medium")
    ap.add_argument("--devices", default="cpu", help="cpu,mps (mps 는 CTranslate2 실험 백엔드)")
    ap.add_argument("--compute", default="int8")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--voice", default="Yuna")
    ap.add_argument("--out", default="")
    ap.add_argument("--no-prompt-compare", action="store_true", help="힌트 있는 경우만 잰다")
    a = ap.parse_args(argv)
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
