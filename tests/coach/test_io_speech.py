"""SpeechQueue — 우선순위·TTL·중복 억제·교전 억제·LLM priority 0 금지·끼어들기."""
from coach.io.speech import ConsoleSink, SpeechQueue, make_sink
from coach.live.state import Alert


class RecSink:
    def __init__(self):
        self.said = []
        self.stops = 0

    def say(self, text, alert=None):
        self.said.append(text)

    def stop(self):
        self.stops += 1


def mk(now=0.0):
    clock = {"t": now}
    sink = RecSink()
    q = SpeechQueue(sink, now_fn=lambda: clock["t"])
    return q, sink, clock


def A(key, pri, t=0.0, ttl=5.0, src="rules", dw=30.0, text=None):
    return Alert(key=key, text=text or key, priority=pri, created_at=t, ttl=ttl, source=src, dedupe_window=dw)


def test_priority_order_then_fifo():
    q, sink, _ = mk()
    for a in (A("info", 3), A("b1", 1), A("urgent", 0), A("b2", 1)):
        q.push(a)
    q.speak_pending()
    assert sink.said == ["urgent", "b1", "b2", "info"]


def test_ttl_expired_dropped():
    q, sink, clock = mk()
    q.push(A("old", 1, t=10.0, ttl=5.0))
    q.push(A("fresh", 2, t=14.0, ttl=5.0))
    clock["t"] = 16.0
    q.speak_pending()
    assert sink.said == ["fresh"]
    assert q.dropped[0][0] == "ttl"


def test_dedupe_window():
    q, sink, clock = mk()
    assert q.push(A("k", 2, t=100.0))
    assert not q.push(A("k", 2, t=120.0))         # 30초 안 → 버림
    assert q.push(A("k", 2, t=131.0, ttl=50))     # 창 밖 → 받음
    assert q.push(A("other", 2, t=120.0, ttl=50))
    clock["t"] = 131.0
    q.speak_pending()
    assert sink.said == ["k", "other"]


def test_fight_suppresses_non_urgent_until_over():
    q, sink, clock = mk()
    q.set_in_fight(True)
    q.push(A("agent-advice", 2, ttl=10, src="agent", dw=0))
    q.push(A("dragon", 0, ttl=10))
    q.speak_pending()
    assert sink.said == ["dragon"]
    assert q.pending() == 1
    q.set_in_fight(False)
    clock["t"] = 3.0
    q.speak_pending()
    assert sink.said == ["dragon", "agent-advice"]


def test_fight_suppressed_items_expire():
    q, sink, clock = mk()
    q.set_in_fight(True)
    q.push(A("advice", 2, ttl=5))
    clock["t"] = 8.0
    q.set_in_fight(False)
    q.speak_pending()
    assert sink.said == []


def test_agent_cannot_emit_priority0():
    q, sink, _ = mk()
    q.set_in_fight(True)
    q.push(A("llm", 0, src="agent", dw=0))
    q.speak_pending()
    assert sink.said == []          # 0 으로 올라오지 않았으므로 교전 중 억제


def test_urgent_interrupts_current_interruptible():
    q, sink, _ = mk()
    q._speaking = A("long", 3)
    q.push(A("urgent", 0))
    assert sink.stops == 1


def test_threaded_worker_speaks():
    import time
    q, sink, _ = mk()
    q.start()
    q.push(A("hello", 2))
    for _ in range(50):
        if sink.said:
            break
        time.sleep(0.02)
    q.stop()
    assert sink.said == ["hello"]


def test_make_sink_text_only_and_console_format():
    lines = []
    sink, why = make_sink(text_only=True, print_fn=lines.append)
    assert isinstance(sink, ConsoleSink) and "text-only" in why
    sink.say("안녕", A("x", 1, src="rules"))
    assert lines == ["[코치·rules] 안녕"]
