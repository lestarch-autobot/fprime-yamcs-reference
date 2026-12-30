#!/usr/bin/env python3
""" Demonstrate SDLS anti-replay end to end through YAMCS and tools/sdls_link_tap.py

With the stack of the README's "Sequential IVs and anti-replay" section running, this sends
NO_OP commands through YAMCS, has the tap replay the last TC frame, and checks that:

    1. every NO_OP sent by YAMCS was executed by the deployment,
    2. the replayed frame raised ComCcsdsSdls.decryptor.IvReplayed and was not executed,
    3. commanding still works after the replay.

Exits 0 when all three hold.
"""
import argparse
import os
import signal
import sys
import time

from yamcs.client import YamcsClient

NO_OP = "CdhCore/cmdDisp/CMD_NO_OP"
SETTLE_SECONDS = 2.0


def parse_arguments(arguments=None):
    """ Parse the command line """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tap-pid", type=int, required=True, help="Process id printed by sdls_link_tap.py")
    parser.add_argument("--yamcs", default="localhost:8090", help="YAMCS address. Default: %(default)s")
    parser.add_argument("--instance", default="fprime-project", help="YAMCS instance. Default: %(default)s")
    parser.add_argument("--deployment", default="/FprimeYamcsReference_YamcsDeployment",
                        help="Root space system of the deployment. Default: %(default)s")
    parser.add_argument("--commands", type=int, default=3, help="NO_OPs to send before the replay. Default: %(default)s")
    return parser.parse_args(arguments)


def count_events(archive, start, event_type):
    """ Count archived events of one type generated at or after start """
    return sum(1 for event in archive.list_events(start=start) if (event.event_type or "").endswith(event_type))


def main(arguments=None):
    """ Run the demonstration """
    args = parse_arguments(arguments)
    client = YamcsClient(args.yamcs)
    processor = client.get_processor(args.instance, "realtime")
    archive = client.get_archive(args.instance)
    start = client.get_time(args.instance)

    def send_no_ops(count):
        for _ in range(count):
            processor.issue_command(f"{args.deployment}/{NO_OP}")
            time.sleep(SETTLE_SECONDS)

    send_no_ops(args.commands)
    print(f"[DEMO] Sent {args.commands} NO_OP commands; asking the tap to replay the last TC frame")
    os.kill(args.tap_pid, signal.SIGUSR1)
    time.sleep(SETTLE_SECONDS)
    replayed = count_events(archive, start, ".decryptor.IvReplayed")
    executed_after_replay = count_events(archive, start, ".cmdDisp.NoOpReceived")
    send_no_ops(1)
    executed = count_events(archive, start, ".cmdDisp.NoOpReceived")

    checks = {
        f"{args.commands} NO_OPs executed before the replay": executed_after_replay == args.commands,
        "replayed frame raised IvReplayed and was not executed": replayed == 1,
        "NO_OP executed after the replay": executed == args.commands + 1,
    }
    for description, passed in checks.items():
        print(f"[{'PASS' if passed else 'FAIL'}] {description}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
