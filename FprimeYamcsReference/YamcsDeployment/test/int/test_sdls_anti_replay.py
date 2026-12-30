"""test_sdls_anti_replay.py:

Test that the deployment refuses a replayed SDLS TC frame.

The link must run through tools/sdls_link_tap.py started with --pid-file; the tap holds no key and
re-sends the last TC frame, byte for byte, when signalled. The tests are skipped when the tap is
not running.
"""

import os
import signal
import time
from pathlib import Path

import pytest

NO_OP_EVENT = "CdhCore.cmdDisp.NoOpReceived"
DECRYPTION_FAILED_EVENT = "ComCcsdsSdls.sdlsDeframer.DecryptionFailed"
# Time for an event to travel deployment -> YAMCS -> test API
SETTLE_SECONDS = 5


@pytest.fixture
def tap_pid():
    """Process id of the running link tap; skips the test when there is none"""
    pid_file = Path(os.environ.get("SDLS_TAP_PID_FILE", "sdls_link_tap.pid"))
    if not pid_file.is_file():
        pytest.skip(f"SDLS link tap is not running (no {pid_file})")
    pid = int(pid_file.read_text(encoding="utf-8").strip())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pytest.skip(f"SDLS link tap {pid} is not running")
    return pid


def send_no_op(fprime_test_api):
    """Send CMD_NO_OP and require that it executed"""
    fprime_test_api.send_and_assert_command(
        fprime_test_api.get_mnemonic("Svc.CommandDispatcher") + ".CMD_NO_OP",
        max_delay=1,
        timeout=15,
    )


def count_events(fprime_test_api, name, start):
    """Count events of one name received since history index start"""
    history = fprime_test_api.get_event_test_history().retrieve(start)
    return sum(1 for event in history if event.get_template().get_full_name() == name)


def test_replayed_tc_frame_is_refused(fprime_test_api, tap_pid):
    """A TC frame sent a second time is authenticated, refused, and not executed"""
    # Establish the anti-replay reference and leave a NO_OP as the last TC frame on the link
    send_no_op(fprime_test_api)
    send_no_op(fprime_test_api)
    time.sleep(SETTLE_SECONDS)
    start = fprime_test_api.get_event_test_history().size()

    os.kill(tap_pid, signal.SIGUSR1)

    # The decryptor also raises IvReplayed, which YAMCS shows; fprime-yamcs 0.3.0a2 cannot hand an
    # event with array arguments to the test API, so the refusal is asserted on the deframer's event
    failed = fprime_test_api.await_event(DECRYPTION_FAILED_EVENT, start=start, timeout=15)
    assert failed is not None, "replayed frame was not reported as a decryption failure"
    assert "ANTI_REPLAY_FAILURE" in failed.get_display_text()

    time.sleep(SETTLE_SECONDS)
    assert count_events(fprime_test_api, NO_OP_EVENT, start) == 0, "replayed NO_OP was executed"


def test_commanding_continues_after_replay(fprime_test_api, tap_pid):
    """A refused replay leaves the anti-replay reference where it was"""
    send_no_op(fprime_test_api)
    os.kill(tap_pid, signal.SIGUSR1)
    time.sleep(SETTLE_SECONDS)
    send_no_op(fprime_test_api)
