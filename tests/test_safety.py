import pytest

from dvl.runner import SubprocessRunner
from dvl.safety import SafetyError, assert_safe_command


def test_rm_rf_rejected():
    with pytest.raises(SafetyError):
        assert_safe_command(["bash", "-lc", "rm -rf /tmp/foo"])


def test_subprocess_runner_blocks_rm_rf():
    runner = SubprocessRunner()
    with pytest.raises(SafetyError):
        runner.run(["rm", "-rf", "/tmp/dvl-should-not-run"])
