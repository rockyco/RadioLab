# RadioLab

RadioLab is a flowgraph lab for radio links that runs in the browser. A demo is a chain of blocks (a source, a transmitter, a channel, a receiver, a compare); every block runs a Python model, and each block's views (spectrum, constellation, packet table and others) are drawn packet by packet. A demo is a profile over a neutral core, so a new application adds a profile, not a copy of the lab.

## Replay

- Static replay (no server, a recorded session): https://rockyco.github.io/radiolab-replay/

## Video

The introduction video is coming.

## Screenshots

![The chain view (desktop)](docs/img/chain.png)

*The chain view (desktop).*

![Inside the receiver block: its processing stages in receive order](docs/img/block.png)

*Inside the receiver block: its processing stages in receive order.*

![The page at phone width](docs/img/phone.png)

*The page at phone width.*

## Demos

The page's Demo menu lists the demos of `radiolab/demos/catalogue.py`. A deployment that runs each demo on a server of its own starts the page with `--demos FILE`, a JSON list of `{"id", "url"}`, so the menu links to them.

### Wi-Fi 802.11 a/n/ac

An 802.11 a/n/ac link -- source, MAC, PHY, channel, receiver and the MAC that answers -- each block a Python model, with the receiver's views drawn packet by packet.

Its default chain (Wi-Fi link: source -> MAC -> TX -> channel -> RX -> compare, MAC RX):

- `source` (Source): the TX data: random octets, an image or a video (the page's source knobs)
- `mac` (MAC TX): the PSDU: the data and its FCS, or 802.11 Data fragments
- `tx` (TX-PHY (802.11 a/n/ac)): the 802.11 a/n/ac PPDU of each PSDU
- `channel` (Channel): multipath, CFO and AWGN over the whole recording
- `rx` (RX-PHY): the receiver: the open floating-point receiver, or a recorded result where the page offers one
- `compare` (Compare): the decoded bytes against the sent MPDU, and the FCS
- `mac_rx` (MAC RX): what the receiving MAC keeps of each packet

Other block kinds a chain may name:

- `iq_imbalance` (I/Q imbalance): I/Q gain and phase mismatch, y = mu x + nu conj(x); 0 dB and 0 deg pass the samples unchanged
- `multipath` (Multipath): exponential power-delay profile, taps at 50 ns out to 5 tau, unit power; 0 ns passes the samples unchanged
- `awgn` (AWGN): y = x + n, |n|^2 = P / 10^(SNR/10), P the measured signal power; 100 dB adds no noise
- `cfo` (CFO): y[n] = x[n] exp(j 2 pi cfo n / fs); 0 Hz passes the samples unchanged
- `phase_noise` (Phase noise): a Wiener phase, increments N(0, 2 pi linewidth / fs); 0 Hz passes the samples unchanged
- `interferer` (Interferer): a tone or band-limited noise at an offset, its power relative to the signal, on a duty cycle; duty 0 adds nothing

### Tone (`radiolab.demos.tone`)

A generic demo graph: source -> channel -> rx -> compare.

Blocks: `source` -> `channel` -> `rx` -> `compare`.

The Wi-Fi receiver in this repository is `radiolab/models/wifi/rx_open.py`, a floating-point receiver written from IEEE 802.11-2020 clauses 17, 19 and 21: one spatial stream, 20 MHz, BCC and LDPC. It is the receiver a clone runs, and the RX-PHY block's note says so. On a machine where AlgoSilicon's receiver is installed, the demo runs that one instead (the note is then absent); `RADIOLAB_RX=open` selects the open receiver there.

### The wlansync declared chain

`radiolab/flow/declared.py` runs a declared chain: a chain file that declares its own block kinds, tapped points and views (the declared form of the chain file schema) and carries no model code. `data/wlansync/chain.public.json` is one such declaration: the synchronisation front end of an 802.11 receiver (prefilter, packet detect, CFO and timing estimate, align and derotate) as coarse stages, with only its public points drawn.

Its five synthetic plays (`standard`, `formats`, `ack24_train_880`, `data_sifs_ack24_sifs_data`, `data_sifs_ack6_sifs_data`) are in `data/wlansync/` as recorded view streams labelled "model replay (recorded)": each view message is the one the profile sent on a public tier, played back by the static replay. They are model runs; no board or RTL run is claimed for them.

This edition holds no capture reader: a declared chain served here states "no capture reader in this edition" in every block's note, and the recordings are what plays. `tests/test_declared_open.py` holds that, and each recording's digest against `data/wlansync/manifest.json`.

The design's Python model and its HLS C++ are a tutorial of their own, with a testbench and routed results: [github.com/rockyco/WLAN_Sync](https://github.com/rockyco/WLAN_Sync). This repository does not carry them.

## Architecture

- `radiolab/core`: the flowgraph. Blocks with typed ports exchange frames; a session runs a graph.
- `radiolab/flow`: the neutral demo loop that every profile uses: knobs, chain files, the block registry, presets and the live session the browser drives.
- `radiolab/views`: what each view computes, the wire protocol, and the server that streams views to the page over a WebSocket.
- `web`: the page. It draws what the server sends and holds no model.
- profiles: each demo (`radiolab/demos/<demo>*.py`) declares its block kinds, its default chain and its views over the core.

A session runs in three steps: **record** (the source and transmitter output, and the channel output, are written as one SigMF recording), **process** (every block runs over the recording; the run record holds each packet's result) and **animate** (the views are streamed to the page and drawn packet by packet).

## Run locally

Python >=3.10. In a clone of this repository:

```sh
python3 -m venv ../radiolab-venv
. ../radiolab-venv/bin/activate
pip install -e .
pip install -e '.[test]'
pip install -e '.[zmq]'
pip install -e '.[crypto]'
```

The tests and the boundary check (the boundary check fails if anything that is not open appears in the tree):

```sh
python -m pytest
python tests/boundary.py .
```

The demos. A command with `--serve` prints the URL of its view server (on 127.0.0.1); open it in a browser and stop the server with Ctrl-C.

Record and process four packets, then print each packet's status (no server):

```sh
python -m radiolab.demos.wifi --packets 4
```

The Wi-Fi demo in the browser:

```sh
python -m radiolab.demos.wifi --serve
```

The Wi-Fi demo on another chain file (an I/Q imbalance block in the link):

```sh
python -m radiolab.demos.wifi --serve --chain radiolab/demos/chains/wifi_iq.json
```

The tone demo: a tone through a channel, the smallest complete profile:

```sh
python -m radiolab.demos.tone --serve
```

Generate an 802.11ac (VHT) packet through a channel and write it as a SigMF recording:

```sh
python - <<'PY'
from radiolab.models import wifi as model
from radiolab.io.sigmf import write_sigmf
cfg = next(c for c in model.GRID if (c["format"], c["mcs"], c["coding"]) == ("VHT", 4, "LDPC"))
x = model.transmit(cfg, model.mpdu_for(cfg))
y = model.apply(x, snr_db=20.0, cfo_hz=30e3, delay_spread_ns=50.0, seed=1)
write_sigmf("vht_mcs4", y.astype("complex64"), 20e6, [], "cf32_le")
print(cfg, len(y), "samples")
PY
```

Read a SigMF recording and compute its spectrum, waterfall and envelope:

```sh
python - <<'PY'
from radiolab.io.sigmf import read_sigmf
from radiolab.views import compute
x, meta = read_sigmf("vectors/wifi/htmf_bcc_mcs3_l100")      # or your own recording's base name
print(meta["global"]["core:sample_rate"], "S/s,", x.size, "samples")
print("spectrum (dB):", compute.spectrum(x, 64).round(1)[:8], "...")
print("waterfall:", compute.waterfall_rows(x, 64, 16).shape, " envelope:", compute.envelope(x)[0].shape)
PY
```

## What is in this repository

- `radiolab/core` (7 files): the flowgraph: blocks, ports, frames, the graph and the session (record, process)
- `radiolab/flow` (9 files): the neutral demo loop: knobs, chains, the block registry, presets and the live session
- `radiolab/views` (8 files): the view computations, the wire protocol and the view server (animate)
- `radiolab/io` (3 files): SigMF and ZeroMQ input and output
- `radiolab/backends` (3 files): the math backend and the reference-receiver plugin runner
- `radiolab/demos` (31 files): the demo profiles over the core, the catalogue and the chain files
- `radiolab/models/wifi` (12 files): the 802.11 a/n/ac TX, channel and open receiver models (floating point)
- `radiolab/mac80211` (7 files): the 802.11 MAC framing model
- `web` (22 files): the browser page: chain view, block panels and views
- `vectors` (30 files): SigMF test vectors
- `reports` (3 files): cross-validation and throughput reports
- `data` (9 files): recorded evidence data that the Wi-Fi demo's views replay
- `tests` (69 files): the test suite and the boundary check

Everything else is listed under What is commercial; `tests/boundary.py` fails if any of it appears in the tree.

## Releases

<!-- releases: rendered by `python -m radiolab.release notes`, held by tests/test_release.py -->
### 0.3.0 (2026-12-18): Declared chains and the wlansync replay

- A chain file can be declared: its points, kinds and views name what a design measured elsewhere, and the frames come from a capture by point id; a declared chain runs nothing.
- The views read a declaration's fields, markers, flags, references and tolerances; an estimate judged against another estimate reads 'agrees' or 'disagrees', never pass.
- The wlansync profile ships its declaration and five synthetic plays recorded as replay streams, with its coarse stages (prefilter, detect, estimate, output) public; the open edition has no capture reader and says so.
- A Wi-Fi stage with no code in this edition says why in the Code tab, never an empty card.

Breaks:

- A profile names the flowgraph series it is written for: a profile written for 0.2 sets SERIES = "0.3" (radiolab/demos/wifi_live.py, radiolab/flow/declared.py) after checking its hooks against this release.

### 0.2.1 (2026-12-17): Fixes to the open edition's words, Code tab and command line

- The Low SNR preset's description says what the run shows: near the decoding threshold, an occasional packet is lost over many runs.
- Under the open receiver the Code tab lists its own code for the demapping, deinterleaving, BCC, LDPC, FCS and receive control stages.
- python -m radiolab.demos.wifi: --chain without --serve is refused with one line; --seed and --cfo-hz set the channel of the run they are given to.
- The README names RADIOLAB_RX=open, and 0.2.0 carries its release date.

### 0.2.0 (2026-12-16): A neutral core, the MAC, and a release series

- The flowgraph core (radiolab/flow) is neutral: a demo is a profile over it, and its chain is a file the page can edit, check and run.
- The Wi-Fi demo opens the receiver, the transmitter and the MAC into their stages, with vetted preset chains.
- The MAC model covers RTS, CTS, PS-Poll, Management and QoS Data frames and the responses to them; its Ack view says which frames the RTL answers.
- The flowgraph has a release series: this list, the page's release panel, and python -m radiolab.release updates --from SOURCE.
<!-- /releases -->

## What is commercial

These are AlgoSilicon products, available through hello@algosilicon.com:

- the Wi-Fi receiver and its RTL (evaluation packages under licence);
- the board path: the receiver running on a ZU67DR board, with its views served live;
- the hosted evaluation: the RTL run on AlgoSilicon's server with a time-limited invitation.

## Licence

Apache-2.0: see `LICENSE`. `NOTICE` carries the attribution notices. The licence grants no right to use the AlgoSilicon name or marks (Apache-2.0 section 6); `NOTICE` states this.
