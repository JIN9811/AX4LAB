"""Exercise driver adapters with neither a robot nor an installed policy."""
from types import ModuleType, SimpleNamespace
import sys
import threading

import pytest

from scripts.lerobot_runtime_compat import rollout_arguments


@pytest.mark.parametrize("option", [
    ["--rtc.enabled=true"], ["--rtc.enabled", "true"], ["--rtc.enabled=YES"],
    ["--inference.type=rtc"], ["--inference.type", "rtc"],
])
def test_rtc_selectors_keep_single_inference_mode(option):
    from scripts.lerobot_live_rollout_wrapper import _rtc_requested
    assert _rtc_requested(option)
    args = rollout_arguments([*option, "--policy.path=./test", "--rtc.execution_horizon=7"])
    assert args.count("--inference.type=rtc") == 1
    assert "--policy.path=./test" in args and "--inference.rtc.execution_horizon=7" in args
    assert not set(args).intersection({"true", "rtc", "--inference.type=sync"})
    assert "--return_to_initial_position=false" in args


def test_separate_fps_and_control_arguments_preserve_explicit_values():
    args = rollout_arguments(["--rtc.enabled", "false", "--dataset.fps", "24",
                              "--action_queue_size_to_get_new_actions", "12",
                              "--strategy.type", "base", "--return_to_initial_position", "false"])
    assert args == ["--dataset.fps=24", "--fps=24", "--inference.queue_threshold=12",
                    "--strategy.type=base", "--return_to_initial_position=false", "--inference.type=sync"]
    explicit = rollout_arguments(["--dataset.fps=24", "--fps=15", "--return_to_initial_position=true"])
    assert [v for v in explicit if v.startswith("--fps=")] == ["--fps=15"]
    assert [v for v in explicit if v.startswith("--return_to_initial_position=")] == ["--return_to_initial_position=true"]


def test_queue_without_labels_preserves_consumed_index_and_never_retries(monkeypatch):
    from scripts.lerobot_rtc_queue_alignment import install_rtc_queue_alignment

    class LegacyQueue:
        cfg = SimpleNamespace(enabled=True)
        lock = threading.Lock()
        original_queue = None
        last_index = 2

        def get_action_index(self):
            return self.last_index

        def get_left_over(self):
            return self.original_queue

        def merge(self, original, processed, delay, index):
            calls.append(("append", delay))

        def _replace_actions_queue(self, original, processed, delay):
            calls.append(("replace", delay))
            if original == "break":
                raise TypeError("after mutation")

    calls = []
    for name in ("lerobot", "lerobot.policies", "lerobot.policies.rtc", "lerobot.policies.rtc.action_queue"):
        module = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, module)
    module.ActionQueue = LegacyQueue
    install_rtc_queue_alignment()
    install_rtc_queue_alignment()
    queue = LegacyQueue()
    queue.merge("initial", None, 9, 1)
    with pytest.raises(TypeError, match="after mutation"):
        queue.merge("break", None, 8, 0)
    with pytest.raises(TypeError, match="task labels"):
        queue.merge("no task support", None, 8, 0, task="fixture")
    queue.cfg.enabled = False
    queue.merge("append", None, 4, 0)
    assert calls == [("replace", 1), ("replace", 2), ("append", 4)]
