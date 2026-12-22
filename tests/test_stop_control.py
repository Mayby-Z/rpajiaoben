"""Offline tests for the GUI stop button cancellation plumbing."""

from __future__ import annotations

import threading
import time
import unittest
from pathlib import Path

from src import cancel
from src.cancel import RunCancelled
from src.rawrunner import RawFlow
from src.runner import AutomationRunner


class _FakeCdp:
    def ev(self, expr: str):
        return False


class StopControlTests(unittest.TestCase):
    def tearDown(self) -> None:
        cancel.clear_stop()

    def test_wait_for_is_interrupted_by_stop(self) -> None:
        flow = object.__new__(RawFlow)
        flow.cdp = _FakeCdp()  # type: ignore[assignment]
        flow.val = lambda expr: flow.cdp.ev(expr)  # type: ignore[method-assign]
        caught: list[BaseException] = []

        def worker() -> None:
            try:
                flow.wait_for("false", timeout=10, interval=0.05)
            except BaseException as exc:  # noqa: BLE001
                caught.append(exc)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        time.sleep(0.15)
        cancel.request_stop()
        thread.join(timeout=1.5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(caught), 1)
        self.assertIsInstance(caught[0], RunCancelled)

    def test_runner_stop_job_emits_finished_stopped(self) -> None:
        runner = AutomationRunner()
        runner.start()
        runner.request_stop(Path("."), Path("."))
        deadline = time.time() + 2
        found = None
        while time.time() < deadline:
            for event in runner.poll():
                if event and event[0] == "finished":
                    found = event[1]
                    break
            if found is not None:
                break
            time.sleep(0.02)
        self.assertEqual(found, {"stopped": True})
        cancel.clear_stop()

    def test_running_job_stop_emits_single_finished(self) -> None:
        runner = AutomationRunner()
        runner.start()
        started = threading.Event()

        def fake_precheck(*_args, **_kwargs) -> None:
            started.set()
            while not cancel.is_stop_requested():
                time.sleep(0.01)
            cancel.check_stop()

        runner._run_precheck = fake_precheck  # type: ignore[method-assign]
        runner.submit("precheck", None, None, Path("."), Path("."))  # type: ignore[arg-type]
        self.assertTrue(started.wait(1.0))
        runner.request_stop(Path("."), Path("."))
        events: list[tuple[object, ...]] = []
        deadline = time.time() + 2
        while time.time() < deadline:
            events.extend(runner.poll())
            if any(e and e[0] == "finished" for e in events):
                time.sleep(0.1)
                events.extend(runner.poll())
                break
            time.sleep(0.02)
        finished = [e for e in events if e and e[0] == "finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0][1], {"stopped": True})


if __name__ == "__main__":
    unittest.main()