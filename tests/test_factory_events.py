import threading

from agent.factory.events import EventBus


def test_ordered_delivery_with_concurrent_publishers():
    bus = EventBus("r1")
    seen = []
    bus.subscribe(lambda e: seen.append(e.seq))

    def pub(i):
        for k in range(125):
            bus.publish("x", n=k)
    ts = [threading.Thread(target=pub, args=(i,)) for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert seen == sorted(seen) and seen == list(range(1, 1001))


def test_listener_exception_isolated_and_warned_once():
    bus = EventBus("r1")
    got = []
    bus.subscribe(lambda e: 1 / 0)
    bus.subscribe(lambda e: got.append(e.type))
    bus.publish("a"); bus.publish("b")
    assert got.count("warning") == 1 and "a" in got and "b" in got


def test_scrub_applies_to_nested_strings_and_since():
    bus = EventBus("r1", scrub=lambda s: s.replace("SECRETKEY123", "***"))
    bus.publish("tool_result", preview="x SECRETKEY123 y", nested={"a": ["SECRETKEY123"]})
    ev = bus.since(0)[0]
    assert "SECRETKEY123" not in str(ev.to_json())
    assert bus.since(1) == [] and bus.last_seq() == 1


def test_unsubscribe():
    bus = EventBus("r")
    got = []
    off = bus.subscribe(lambda e: got.append(e.seq))
    bus.publish("a"); off(); bus.publish("b")
    assert got == [1]
