from agent.factory.retry import backoff_delays
import random


def test_zero_retries_gives_no_delays():
    assert backoff_delays(0, 2, 30, 0.25, random.Random(0)) == []
