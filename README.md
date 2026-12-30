# FprimeYamcsReference F´ project

This is a basic project that shows F Prime/YAMCS integration. It has two key features:

1. It uses `Drv.Udp` as the communication driver
2. It has YAMCS and F Prime/YAMCS packages in `requirements.txt`
3. It encrypts the space link with SDLS AES-256-GCM (`Svc.ComCcsdsSdls` with `Svc.Ccsds.AesGcmEncryptor`/`AesGcmDecryptor`)

## Building

Install the tooling into a virtual environment first: `python3 -m venv fprime-venv && . fprime-venv/bin/activate &&
pip install -r requirements.txt`. `requirements.txt` includes the framework's `lib/fprime/requirements.txt`, which
carries `fprime-gds`, `fprime-yamcs`, `yamcs-client`, and `fprime-xtce`.

The AES-GCM components require OpenSSL 3.0 or newer. If it is not the system default, point CMake at it with
`-DOPENSSL_ROOT_DIR=/path/to/openssl` when generating.

Building is done in the standard F Prime way:

1. `fprime-util generate`
2. `fprime-util build`

## Running

The deployment and YAMCS share one 32-byte AES-256 key, read by `Svc.Ccsds.SdlsFileKeyManager` on the flight side
and by YAMCS's `SecurityAssociationAes256Gcm128` on the ground side. Generate one at the project root (it is
`.gitignore`d; never commit real key material):

```sh
head -c 32 /dev/urandom > sdls.key
```

Then run `fprime-yamcs` and open `http://localhost:8090` in your browser! `fprime-gds.yml` passes
`--communication-selection udp`, so the deployment's `Drv.Udp` talks to YAMCS directly instead of through the
`fprime-yamcs-comm` bridge that `fprime-yamcs` starts by default for TCP/UART deployments, and
`--yamcs-sdls-key-file sdls.key`, which configures YAMCS to decrypt TM/encrypt TC on SPI 1, and
`--application-arguments -p 50000 -a 0.0.0.0 -k sdls.key`, which launches the deployment with the same key.
Running the binary by hand: `./FprimeYamcsReference_YamcsDeployment -a 127.0.0.1 -p 50000 -k sdls.key`.

## Sequential IVs and anti-replay

The deployment is built against the F´ branch that makes the SDLS IV a sequence number
([lestarch-autobot/fprime#567](https://github.com/lestarch-autobot/fprime/pull/567)):

- **Virtual channel.** `configureTopology` restricts `ComCcsds::tcDeframer` to virtual channel 1, the one YAMCS
  uplinks on, so the security association is used with that channel only; TC frames on any other are dropped.
- **Downlink.** `Svc.Ccsds.AesGcmEncryptor` sends each TM frame under an IV one greater than the frame before. The
  sequence starts from a random 96-bit value at every start of the deployment, so a restart under the same key file
  does not repeat an IV.
- **Uplink.** Anti-replay is on by default in `Svc.Ccsds.AesGcmDecryptor`; `configureTopology` states the window
  explicitly with `ComCcsdsSdls::decryptor.configureAntiReplay(true, 10)`. YAMCS sends TC frames
  under an incrementing IV; the decryptor accepts an authenticated frame only when its IV is 1 to 10 ahead of the last
  one it accepted, and otherwise drops it with the `IvReplayed` warning. The first frame after a start is accepted
  whatever its IV and sets the reference.

YAMCS's own check of the TM sequence (`verifySeqNum`) stays off: the downlink sequence jumps at every restart of the
deployment, and `fprime-yamcs` does not expose that option.

### Seeing it

`tools/sdls_link_tap.py` is a UDP relay that sits on the link, prints the SPI and IV of every frame, and re-sends the
last TC frame on `SIGUSR1`. It has no key; it reads what an eavesdropper would. Run the three pieces in separate
terminals from the project root:

```sh
# 1. YAMCS only (-n: do not start the deployment)
fprime-yamcs -n --skip-browser-open

# 2. The tap: deployment TM 51000 -> YAMCS 50000, YAMCS TC 50001 -> deployment 51001
python3 tools/sdls_link_tap.py

# 3. The deployment, pointed at the tap instead of YAMCS
./build-artifacts/Linux/FprimeYamcsReference_YamcsDeployment/bin/FprimeYamcsReference_YamcsDeployment \
    -a 127.0.0.1 -p 51000 -k sdls.key
```

The tap shows TM frames stepping by one from a random start:

```
[TM      1] spi=1 iv=605b1c7bbb76d5c88093edd8 step=first
[TM      2] spi=1 iv=605b1c7bbb76d5c88093edd9 step=+1
[TM      3] spi=1 iv=605b1c7bbb76d5c88093edda step=+1
```

Then run the demonstration with the process id the tap printed:

```sh
python3 tools/sdls_replay_demo.py --tap-pid <pid>
```

It sends `CMD_NO_OP` through YAMCS, has the tap replay the last TC frame, and checks that the replay was refused and
that commanding still works afterwards. YAMCS shows the refusal as two events:

```
ComCcsdsSdls.decryptor.IvReplayed: Frame dropped on SA 1: IV [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 4] is reused or
    outside the anti-replay window after [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 4]
ComCcsdsSdls.sdlsDeframer.DecryptionFailed: Failed to decrypt frame: ANTI_REPLAY_FAILURE
```

The same check runs in CI as an integration test,
`FprimeYamcsReference/YamcsDeployment/test/int/test_sdls_anti_replay.py`: the CI link runs through the tap (started
with `--pid-file sdls_link_tap.pid`), and the test has it replay a `CMD_NO_OP` frame, requires the
`ANTI_REPLAY_FAILURE` event and no second execution, then commands again. The test is skipped when no tap is running.

### Limits of this reference

- Nothing is persisted across a restart of the deployment. After a restart the first authenticated TC frame is
  accepted, so one recorded frame can be replayed once. A flight project restores the reference with
  `setLastAcceptedIv` (and the downlink position with `setNextIv`) from non-volatile storage.
- If more than 10 TC frames in a row are lost, later frames fall outside the window and are refused until the
  deployment is restarted. Size the window for the link.
- YAMCS keeps its TC counter in its data directory. Deleting that directory restarts the counter at zero under the
  same key: that reuses IVs on the uplink, and a deployment still running refuses every frame because the counter
  went backwards. Change the key and restart the deployment when you do that.

