#!/usr/bin/env python3
""" UDP tap between YAMCS and the deployment that shows SDLS IVs and can replay a TC frame

The tap sits on both directions of the link. It prints the security parameter index and the
12-byte AES-GCM initialization vector (IV) of every frame it relays, and on request re-sends a
telecommand (TC) frame it has already relayed. It holds no key: it reads only the clear SDLS
header, exactly as an eavesdropper on the link would.

    deployment --TM--> [tm-listen] tap --> YAMCS downlink port
    YAMCS      --TC--> [tc-listen] tap --> deployment uplink port

Frame layout (Svc.ComCcsdsSdls):

    TM: primary header (6) | SPI (2) | IV (12) | ciphertext | MAC (16) | FECF (2)
    TC: primary header (5) | SPI (2) | IV (12) | ciphertext | MAC (16) | FECF (2)

Send SIGUSR1 to replay the most recent TC frame once, or pass --replay-after N to replay the
N-th TC frame right after relaying it.
"""
import argparse
import os
import selectors
import signal
import socket
import sys

SPI_SIZE = 2
IV_SIZE = 12
TM_PRIMARY_HEADER_SIZE = 6
TC_PRIMARY_HEADER_SIZE = 5
MAX_DATAGRAM_SIZE = 65535


def parse_arguments(arguments=None):
    """ Parse the command line """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", default="127.0.0.1", help="Address to bind and forward on. Default: %(default)s")
    parser.add_argument("--tm-listen-port", type=int, default=51000,
                        help="Port the deployment sends TM to (its -p). Default: %(default)s")
    parser.add_argument("--tm-forward-port", type=int, default=50000,
                        help="YAMCS downlink port (--udp-downlink-port). Default: %(default)s")
    parser.add_argument("--tc-listen-port", type=int, default=50001,
                        help="Port YAMCS sends TC to (--udp-uplink-port). Default: %(default)s")
    parser.add_argument("--tc-forward-port", type=int, default=51001,
                        help="Port the deployment receives TC on (its -p plus one). Default: %(default)s")
    parser.add_argument("--replay-after", type=int, default=0, metavar="N",
                        help="Replay the N-th TC frame once, right after relaying it. Default: never")
    parser.add_argument("--quiet-tm", action="store_true", help="Do not print TM frames")
    parser.add_argument("--pid-file", default=None,
                        help="Write the process id here once relaying, for scripts that request a replay")
    return parser.parse_args(arguments)


def sdls_header(frame, primary_header_size):
    """ Read the SPI and IV that follow the transfer frame primary header

    Args:
        frame: transfer frame bytes
        primary_header_size: length of the frame's primary header
    Returns:
        (spi, iv as int) or None when the frame is too short to carry them
    """
    start = primary_header_size
    if len(frame) < start + SPI_SIZE + IV_SIZE:
        return None
    spi = int.from_bytes(frame[start:start + SPI_SIZE], "big")
    iv = int.from_bytes(frame[start + SPI_SIZE:start + SPI_SIZE + IV_SIZE], "big")
    return spi, iv


class Direction:
    """ One direction of the tap: where it listens, where it forwards, and the last IV seen """

    def __init__(self, name, address, listen_port, forward_port, primary_header_size, quiet=False):
        self.name = name
        self.destination = (address, forward_port)
        self.primary_header_size = primary_header_size
        self.quiet = quiet
        self.count = 0
        self.last_iv = None
        self.last_frame = None
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind((address, listen_port))

    def describe(self, frame):
        """ Describe a frame's SDLS header and the step from the previous IV """
        header = sdls_header(frame, self.primary_header_size)
        if header is None:
            return "too short for an SDLS header"
        spi, iv = header
        step = "first" if self.last_iv is None else f"{(iv - self.last_iv) % (1 << (8 * IV_SIZE)):+d}"
        self.last_iv = iv
        return f"spi={spi} iv={iv:024x} step={step}"

    def relay(self):
        """ Relay one datagram and report it """
        frame, _ = self.socket.recvfrom(MAX_DATAGRAM_SIZE)
        self.count += 1
        self.last_frame = frame
        description = self.describe(frame)
        if not self.quiet:
            print(f"[{self.name} {self.count:6d}] {description}", flush=True)
        self.socket.sendto(frame, self.destination)

    def replay(self):
        """ Send the most recently relayed frame again, unchanged """
        if self.last_frame is None:
            print(f"[{self.name} REPLAY] nothing relayed yet", flush=True)
            return
        spi, iv = sdls_header(self.last_frame, self.primary_header_size) or (0, 0)
        print(f"[{self.name} REPLAY] re-sending frame {self.count}: spi={spi} iv={iv:024x}", flush=True)
        self.socket.sendto(self.last_frame, self.destination)


def main(arguments=None):
    """ Relay both directions until interrupted """
    args = parse_arguments(arguments)
    tm = Direction("TM", args.address, args.tm_listen_port, args.tm_forward_port, TM_PRIMARY_HEADER_SIZE,
                   quiet=args.quiet_tm)
    tc = Direction("TC", args.address, args.tc_listen_port, args.tc_forward_port, TC_PRIMARY_HEADER_SIZE)

    replay_requested = []
    signal.signal(signal.SIGUSR1, lambda *_: replay_requested.append(True))

    selector = selectors.DefaultSelector()
    selector.register(tm.socket, selectors.EVENT_READ, tm)
    selector.register(tc.socket, selectors.EVENT_READ, tc)
    print(f"[TAP] TM {args.tm_listen_port} -> {args.tm_forward_port}, TC {args.tc_listen_port} -> "
          f"{args.tc_forward_port}; kill -USR1 {os.getpid()} replays the last TC frame", flush=True)
    if args.pid_file:
        with open(args.pid_file, "w", encoding="utf-8") as pid_file:
            pid_file.write(f"{os.getpid()}\n")
    try:
        while True:
            for key, _ in selector.select(timeout=0.2):
                direction = key.data
                direction.relay()
                if direction is tc and args.replay_after and tc.count == args.replay_after:
                    tc.replay()
            while replay_requested:
                replay_requested.pop()
                tc.replay()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
