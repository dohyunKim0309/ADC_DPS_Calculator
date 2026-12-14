"""coach.io.stt_bench 실제 목소리 모드(--record / --clips) — 마이크·모델 없이(가짜 녹음기·가짜 받아쓰기)."""
import json
import wave

import numpy as np
import pytest

from coach.io import stt_bench as B


class FakeRecorder:
    """누를 때마다 정해 둔 길이의 소리를 돌려주는 녹음기(마이크를 열지 않는다)."""

    def __init__(self, seconds):
        self.seconds = list(seconds)
        self.started = 0

    def start(self):
        self.started += 1

    def stop(self):
        n = int(B.SR * self.seconds.pop(0))
        return (0.2 * np.sin(np.arange(n) / 10.0)).astype("float32")


def test_record_sentences_cover_commands_and_real_mishearings():
    texts = [t for t, _ in B.RECORD_SENTENCES]
    assert 18 <= len(texts) <= 22
    assert "카서스 탈진 없어" in texts and "적 미드 노텔" in texts          # 두 번째 실게임 시험의 오인식 문장
    kinds = [B.command_key(t, B.RECORD_GAME)[0] for t in texts]
    assert kinds.count("spell") >= 12 and "quick" in kinds and "ask" in kinds


def test_record_session_saves_16k_wav_and_labels(tmp_path):
    sentences = [("케틀 노플", "a"), ("적 미드 노텔", "b"), ("용 언제", "c"), ("조용히", "d")]
    # 1: 녹음(Enter, Enter) → 저장(Enter) · 2: 녹음 → 다시(r) → 녹음 → 저장 · 3: 건너뛰기(s) · 4: 끝(q)
    answers = iter(["", "", "", "", "", "r", "", "", "", "s", "q"])
    rec = FakeRecorder([1.2, 0.9, 1.5])
    lines = []
    saved = B.record_session(tmp_path, sentences, input_fn=lambda prompt="": next(answers), recorder=rec,
                             print_fn=lines.append)
    assert len(saved) == 2 and rec.started == 3
    labels = [json.loads(x) for x in (tmp_path / B.LABELS_FILE).read_text(encoding="utf-8").splitlines()]
    assert [x["text"] for x in labels] == ["케틀 노플", "적 미드 노텔"]
    assert labels[0]["names"] == B.RECORD_GAME
    with wave.open(str(saved[1]), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        assert w.getnframes() == int(16000 * 1.5)                     # 다시 녹음한 것이 남는다
    assert any("「케틀 노플」" in x for x in lines)
    clips = B.load_clips(tmp_path)
    assert [c[0]["text"] for c in clips] == ["케틀 노플", "적 미드 노텔"] and clips[0][1].dtype == np.float32


def test_record_session_rejects_too_short(tmp_path):
    answers = iter(["", "", "", "", ""])
    rec = FakeRecorder([0.1, 1.0])
    lines = []
    saved = B.record_session(tmp_path, [("케틀 노플", "a")], input_fn=lambda prompt="": next(answers),
                             recorder=rec, print_fn=lines.append)
    assert len(saved) == 1 and any("짧" in x for x in lines)


class FakeSTT:
    """모델 이름별로 정해 둔 받아쓰기를 차례로 돌려준다(모델 다운로드 없음)."""
    outputs = {}

    def __init__(self, model_size="small", device="auto", compute_type="int8", **kw):
        self.model_size, self.device_used, self.compute_type = model_size, device, compute_type
        self._out = list(self.outputs[model_size])
        self.prompts = []

    def _ensure(self):
        return self

    def warmup(self):
        pass

    def transcribe(self, audio, initial_prompt=None):
        self.prompts.append(initial_prompt)
        return self._out.pop(0)


def _write_clips(tmp_path, texts):
    for t in texts:
        B.save_clip(tmp_path, t, np.zeros(B.SR, dtype="float32"), names=B.RECORD_GAME)


def test_bench_clips_compares_models_with_correction(tmp_path):
    _write_clips(tmp_path, ["카서스 탈진 없어", "적 미드 노텔", "용 언제"])
    FakeSTT.outputs = {
        "medium": ["가오스 설진 없어.", "자꾸 미드 노텔.", "용 언제?"],          # 실게임 오인식 → 보정·되묻기로 맞음
        "large-v3-turbo": ["카서스 탈진 없어.", "적 미드 노텔.", "용 언 제"],
    }
    res = B.bench_clips(tmp_path, ["medium", "large-v3-turbo"], device="mps", compute="int8", stt_factory=FakeSTT,
                        print_fn=lambda *_: None)
    by = {r["model"]: r for r in res}
    assert by["medium"]["n"] == 3 and by["medium"]["cmd_ok"] == 3 and by["medium"]["confirm"] == 1
    assert by["medium"]["exact"] == 1
    assert by["large-v3-turbo"]["cmd_ok"] == 3 and by["large-v3-turbo"]["confirm"] == 0
    assert by["medium"]["device"] == "mps" and by["medium"]["compute"] == "int8"
    table = B.clips_table(res)
    assert "medium" in table and "large-v3-turbo" in table and "3/3" in table and "되물" in table


def test_main_clips_mode_uses_saved_clips(tmp_path, monkeypatch, capsys):
    _write_clips(tmp_path, ["케틀 노플"])
    FakeSTT.outputs = {"medium": ["케틀 노플."], "large-v3-turbo": ["케틀 노플."]}
    import coach.io.input as inp
    monkeypatch.setattr(inp, "STT", FakeSTT)
    assert B.main(["--clips", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "medium" in out and "large-v3-turbo" in out and "1/1" in out


def test_main_record_mode_needs_no_model(tmp_path, monkeypatch):
    called = {}
    monkeypatch.setattr(B, "record_session", lambda out, *a, **k: called.setdefault("out", out) and [])
    assert B.main(["--record", str(tmp_path)]) == 0
    assert called["out"] == tmp_path


@pytest.mark.parametrize("bad", ["", "없는폴더"])
def test_load_clips_empty_or_missing(tmp_path, bad):
    assert B.load_clips(tmp_path / bad if bad else tmp_path) == []
