# Installation and usage

[Back to RadioLab](../README.md)

Clone or download the repository, then open a terminal in its root.

Jump to [demo details](#demos), [architecture](#architecture) or [release history](#releases).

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

The first `pip install` line is enough for the demos. The others add what the tests, the ZeroMQ export and the encryption of 802.11 frames need.

`pip install .` installs a copy that also runs outside the clone, page included. The recorded runs in `data` are not part of it: they are in the clone alone.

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

The Wi-Fi demo with recorded RTL simulation and FPGA board runs: open the URL it prints and choose one in the page's Backend menu (without --no-browser it opens the page itself):

```sh
python -m radiolab.desktop --data data --no-browser
```

The satellite downlink demo: a clone draws the picture sent and the satellite's pass; the signal and receiver models are not in this repository, and the other blocks say so:

```sh
python -m radiolab.demos.starlink serve --port 8132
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

To add a block, a view or a demo of your own, read [EXTENDING.md](EXTENDING.md).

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

### Wi-Fi sync (WLAN_Sync)

The synchronisation front of an 802.11 receiver: find the packet, estimate and remove the carrier offset, find its first sample; each estimate judged against the truth.

Its default chain (wlansync):

- `source` (Source)
- `channel` (Channel)
- `sync` (Sync)
- `judge` (Judge)

### Satellite internet downlink (Ku band)

A satellite passes overhead at 27,000 km/h; a receiver finds its frames, follows their frequency and reads a picture out of them.

Its default chain (starlink_ku):

- `picture` (Picture)
- `frame` (Frame builder)
- `sky` (Satellite pass)
- `find` (Find the frame)
- `follow` (Follow the signal)
- `symbols` (Data symbols)
- `arrival` (Arrival and shift)
- `headers` (Header check)
- `words` (Error correction)
- `shown` (Picture received)

### Tone (`radiolab.demos.tone`)

A generic demo graph: source -> channel -> rx -> compare.

Blocks: `source` -> `channel` -> `rx` -> `compare`.

The Wi-Fi receiver in this repository is `radiolab/models/wifi/rx_open.py`, a floating-point receiver written from IEEE 802.11-2020 clauses 17, 19 and 21: one spatial stream, 20 MHz, BCC and LDPC. It is the receiver a clone runs, and the RX-PHY block's note says so. On a machine where AlgoSilicon's receiver is installed, the demo runs that one instead (the note is then absent); `RADIOLAB_RX=open` selects the open receiver there.

### The wlansync declared chain

`radiolab/flow/declared.py` runs a declared chain: a chain file that declares its own block kinds, tapped points and views (the declared form of the chain file schema) and carries no model code. `data/wlansync/chain.public.json` is one such declaration: the synchronisation front end of an 802.11 receiver (prefilter, packet detect, CFO and timing estimate, align and derotate) as coarse stages, with only its public points drawn.

Its five synthetic plays (`standard`, `formats`, `ack24_train_880`, `data_sifs_ack24_sifs_data`, `data_sifs_ack6_sifs_data`) are in `data/wlansync/` as recorded view streams labelled "model replay (recorded)": each view message is the one the profile sent on a public tier, played back by the static replay. They are model runs; no board or RTL run is claimed for them.

This edition holds no capture reader: a declared chain served here states "no capture reader in this edition" in every block's note, and the recordings are what plays. `tests/test_declared_open.py` holds that, and each recording's digest against `data/wlansync/manifest.json`.

The design's Python model and its HLS C++ are a tutorial of their own, with a testbench and routed results: [github.com/rockyco/WLAN_Sync](https://github.com/rockyco/WLAN_Sync). This repository does not carry them.

### The live wlansync demo (math and RTL on your machine)

`radiolab/demos/wlansync.py` is the live demo: a Source of synthetic 802.11 packets, a Channel (noise and a carrier offset), the Sync (WLAN_Sync's model, opened inside as four stages) and a Judge. It runs WLAN_Sync's own Python package from a clone, so first clone WLAN_Sync at the commit this repository's record was measured on:

```sh
git clone https://github.com/rockyco/WLAN_Sync ../WLAN_Sync
git -C ../WLAN_Sync checkout 8ab2073
```

With that clone the page runs the math backend live (no other tool needed):

```sh
python -m radiolab.demos.wlansync serve --wlansync ../WLAN_Sync --record data/wlansync/sweep-record.json
```

With `--rtl-gallery` the page's Backend menu also offers recorded RTL runs, with no HLS tool and no Verilator:

```sh
python -m radiolab.demos.wlansync serve --wlansync ../WLAN_Sync --record data/wlansync/sweep-record.json --rtl-gallery data/wlansync/rtl-gallery.json
```

`data/wlansync/rtl-gallery.json` holds what the RTL generated from WLAN_Sync's HLS C++ returned in a Verilator simulation, at 13 settings (the presets among them), with the SHA-256 of each input. The model beside it, the limits and the verdicts are computed on your machine on the same input. At any other setting the page says the RTL was not recorded and offers the nearest recorded ones. It is a recorded simulation, not an FPGA board run.

The rtl backend can also run on your machine. This repository ships no Verilog: you generate the RTL from WLAN_Sync's HLS C++ with AMD Vitis HLS 2025.2 (your own installation and licence) and the page runs it in Verilator 5, beside the model on the same input:

```sh
(cd ../WLAN_Sync && python -m wlansync_tutorial.hls --out build/hls)
python -m radiolab.demos.wlansync serve --wlansync ../WLAN_Sync --record data/wlansync/sweep-record.json --rtl-local --rtl-build ../WLAN_Sync/build/hls
```

The Judge's limits come from `data/wlansync/sweep-record.json`, a sweep of the RTL against the model over SNR, CFO and packet position. They were measured on one build: WLAN_Sync 8ab2073, the 99 files whose digest the record names as `build.rtl.sha256` (92811ad5b934...; the digest is sha256 over one line per file of `build/hls/hls/syn/verilog`, in name order, `<name> <sha256 of the file>`). Your own HLS run may write other Verilog, and so another digest. The Judge's note says which: the RTL generated here matches the recorded build (the limits were measured on it), or differs from it (the limits belong to the recorded build).

What cannot run is said on the page, never a crash: no clone, no Verilator, or no generated RTL in `--rtl-build` each reads as a stated absence in the Sync block's note. There is no gateway in this edition: `--rtl-origin` serves the page with that absence stated, and `--rtl-local` is the RTL route. There is no board in this edition: the page says 'no board recording in this build'.

`tests/test_wlansync*.py` and `tests/test_visitor_review034b.py` hold the demo. The tests that need the clone, the record or a generated build read `RADIOLAB_WLANSYNC`, `RADIOLAB_WLANSYNC_RECORD` and `RADIOLAB_WLANSYNC_RTL_BUILD`, and are skipped, by name, where these are not set.

### The satellite downlink demo: what a clone runs

`radiolab/demos/starlink.py` is the page of the satellite downlink demo. In a clone it computes the satellite's pass (`radiolab/models/starlink.py`: distance, speed, frequency shift and loss) and draws the picture to be sent. The models that generate the signal and receive it are AlgoSilicon's and are not in this repository, and neither are the stored RTL results; every block that needs them says so. The [live demo](https://radiolab.algosilicon.com/starlink/) runs all of it.

The demo is independent work, not affiliated with SpaceX. The signal is generated, not recorded, and this repository holds no recording of a satellite. The picture is a NASA photograph in the public domain; its source and terms are in `vectors/starlink/SOURCE.json`.

## Architecture

- `radiolab/core`: the flowgraph. Blocks with typed ports exchange frames; a session runs a graph.
- `radiolab/flow`: the neutral demo loop that every profile uses: knobs, chain files, the block registry, presets and the live session the browser drives.
- `radiolab/views`: what each view computes, the wire protocol, and the server that streams views to the page over a WebSocket.
- `web`: the page. It draws what the server sends and holds no model.
- profiles: each demo (`radiolab/demos/<demo>*.py`) declares its block kinds, its default chain and its views over the core.

A session runs in three steps: **record** (the source and transmitter output, and the channel output, are written as one SigMF recording), **process** (every block runs over the recording; the run record holds each packet's result) and **animate** (the views are streamed to the page and drawn packet by packet).

## What is in this repository

- `radiolab/core` (7 files): the flowgraph: blocks, ports, frames, the graph and the session (record, process)
- `radiolab/flow` (15 files): the neutral demo loop: knobs, chains, the block registry, presets and the live session
- `radiolab/views` (9 files): the view computations, the wire protocol and the view server (animate)
- `radiolab/io` (3 files): SigMF and ZeroMQ input and output
- `radiolab/backends` (3 files): the math backend and the reference-receiver plugin runner
- `radiolab/demos` (42 files): the demo profiles over the core, the catalogue and the chain files
- `radiolab/models/wifi` (12 files): the 802.11 a/n/ac TX, channel and open receiver models (floating point)
- `radiolab/mac80211` (7 files): the 802.11 MAC framing model
- `web` (24 files): the browser page: chain view, block panels and views
- `vectors` (32 files): SigMF test vectors
- `reports` (3 files): cross-validation and throughput reports
- `data` (11 files): recorded evidence data that the Wi-Fi demo's views replay
- `examples` (3 files): a new block and a new demo, as docs/EXTENDING.md builds them
- `tests` (85 files): the test suite and the boundary check

Everything else is listed under What is commercial; `tests/boundary.py` fails if any of it appears in the tree.

## Releases

<!-- releases: rendered by `python -m radiolab.release notes`, held by tests/test_release.py -->
### 0.3.7 (2026-12-26): A satellite downlink joins the public site

- The public site has a third demo: a picture sent over a satellite downlink of the Starlink kind, received step by step. The signal is generated by RadioLab itself. It is independent work, not affiliated with SpaceX.
- The satellite demo runs on two backends: math, computed on the server, and rtl, the results of the hardware design simulated beforehand for the same settings.
- The Demo menu of every public page names every demo the site serves.
- Visitors to the satellite demo share the frames already computed. A setting that a visitor waits for is computed before a frame prepared ahead.

### 0.3.6 (2026-12-26): A tapped block shows its picture, and the page says when a preset changes the backend

- Choosing a block brings its first view onto the screen. Before, the page stopped at the block's note, and on a phone the picture could stay below the screen.
- While a new preset or backend loads, the loading line stays on the screen for a reader who has scrolled into the plots. Before, that reader could see an empty page until the new run came.
- A reason that holds for every view of a block is given once, not once for each view.
- The help text names the double tap and the × button, and the × of an enlarged plot is at least 40 pixels wide and high.
- A preset runs on the backend in use where that backend can run it. Where it cannot, the preset runs on math, and a line on the page says that the backend changed and why. Before, the change came without a word.
- The preset menu names no preset while the backend shows a run of its own: the board's recording, or the recorded RTL runs of the Wi-Fi demo.
- A run with little to show no longer leaves a reader with an empty screen: the page goes to the block.
- A number typed between two steps of a slider is shown as it runs. Before, its box showed the rounded number.
- A number between two recorded points goes to the nearest one, and the page says so. Before, it was refused.
- A setting that the server puts off is sent again, unless a newer value of it was sent after it, and a setting that a new chain does not have is named.
- A run that arrives while a number is typed leaves that box and its digits alone and redraws the others. Before, the digits were lost or sent half typed, and the other boxes kept the values of the run before.
- In the Wi-Fi demo, the visitor's own numbers come back when the backend goes from rtl back to math. Before, the recorded run's numbers stayed.
- The server's answer to a preset gives the backends that cannot run it, each with its reason, in the field not_on. It replaces keeps_backend.

### 0.3.5 (2026-12-25): Menus that keep what was chosen, and a page that says it is loading

- A backend, a preset and a speed chosen one after another all hold, in every order, also while a run is still loading. Before, the later answer could put the backend back, and a speed chosen while a stream opened was shown but not played.
- A preset that names its own backend still runs on it. The server's answer to a settings preset says so in a new field, keeps_backend.
- The menu names the preset that was picked from the pick on, not the old one until the run is there.
- While a run loads, the status and the open panel say so. When no run comes, the panel gives the reason: not connected, or waiting for a place.
- A reader who has scrolled down keeps the place until the new run is there, however long it takes to load.
- An address with ?rate= sets the first speed only; a speed the visitor chose later stays.
- A received picture kept from an earlier run says how many of its fragments it has, and is no longer called whole when some are missing.

### 0.3.4 (2026-12-24): The Wi-Fi sync demo beside the Wi-Fi link

- The public server (radiolab.demos.wifi_public) serves the wlansync demo at /wlansync/ beside the Wi-Fi demo at /, when a wlansync folder with its data lies beside the --gallery file; without one the page is as before.
- On that page WLAN_Sync's own Python model (commit 8ab2073) runs on the server for each visitor; the rtl backend is a gallery recorded from a simulation of the RTL built from WLAN_Sync's HLS C++. A setting that was not recorded says so and names the nearest ones. There is no board backend.
- python -m radiolab.demos.wlansync_public record makes such a gallery; it keeps what the RTL returned and the SHA-256 of its input, and a recording of another input is never drawn beside the model.
- One visitor registry serves both demos: a visitor with both open holds one place, one stream limit and one compute slot.
- A Code listing that is not the model's Python says whose it is (the sync demo's RTL listing is its HLS C++ top function), and follows a change of backend.
- Under a recorded RTL or board run the caption of the RX constellation says it is the software model's and what it was computed from.
- Inside the Sync block of the sync demo, each stage's Code opens the functions of that stage: WLAN_Sync's Python under math, its HLS C++ (hls/src/sync_*.cpp) under rtl.
- Where a setting was not recorded, the sync demo's page has a button for each of the nearest recorded ones; it runs that recording.
- A public server's session header carries top_rate (8), and the page's Speed list ends there; the server never played faster.
- On a phone the way back to the graph stands in the page and covers no plot or code; on a touch screen the small buttons of the graph and the stages answer on at least 32 pixels.
- The sync demo says why the trigger lies before the packet, what parts a found packet position from a refused one, and what the offset does to the tones only when there is an offset.
- A stage's Code left open follows a change of backend. Marker labels in the plots lie on a clear box. The receiving MAC names the preset that uses more of its stages.

### 0.3.3 (2026-12-24): A link that comes back by itself, and controls and presets that do what they say

- A lost connection is noticed (also a silent one, after 20 s), said on the page and retried after 2, 5, 10, 20 and 30 s; the page keeps what it shows and its place, and settings made meanwhile are set on the next stream.
- A visitor's newest page takes the place of that visitor's own oldest stream, so quick reloads are not refused; a page over the limit of its network address says so.
- tests/ui_sweep.py judges every control by runs of the same seed, packet by packet, at or after the control's block.
- The preset Clean link is called Default link (50 ns of multipath, 30 kHz offset); Multipath + CFO, IQ imbalance and Low SNR say what their runs lose, and the page shows a preset's description beside it.
- A fragment that waits for the rest of its MSDU is held, not lost, in the MAC RX picture.
- The opened MAC RX shows a backend's own FCS verdicts where it returns no decoded bytes, never "nothing decoded".
- A finger takes a slider by moving sideways; a swipe up or down scrolls the page. The box of an edge opens beside its label.
- For users of the repository: docs/EXTENDING.md and examples/ show how to add a block, a view and a demo; pip install . carries the page; a plain Wi-Fi run writes no report unless --report FILE is given; the guide shows how to open the recorded RTL and board runs; CITATION.cff says how to cite RadioLab.

### 0.3.2 (2026-12-21): Estimates table layout and concise documentation

- Estimate tables keep their displayed name, value, reference and difference columns together when the verdict column is absent, including in narrow panels on desktop.
- The public README highlights the demonstrations with screenshots and links; setup, simulation commands, architecture and the complete release history are in docs/INSTALL.md.

### 0.3.1 (2026-12-20): The live wlansync demo, and analyzer views, presets and Code on every demo

- radiolab/demos/wlansync.py runs the wlansync demo live: a Source of synthetic 802.11 packets, a Channel (noise and a carrier offset), the Sync (WLAN_Sync's own Python model, from a clone the visitor makes at 8ab2073, opened inside as four stages) and a Judge.
- Its rtl backend (--rtl-local) runs on the visitor's machine: RTL the visitor generates from WLAN_Sync's published HLS C++ with their own Vitis HLS, simulated in Verilator 5 beside the model on the same input; this repository ships no Verilog.
- The Judge holds the RTL against the model with the limits of data/wlansync/sweep-record.json, a sweep over SNR, CFO and packet position measured on one build (its RTL digest is named); a build of another digest is said on the page to differ from the recorded one.
- This edition has no board and no hosted RTL for wlansync: no gateway, so --rtl-origin states that absence, and the page says 'no board recording in this build'; a missing clone, Verilator or generated RTL is a stated absence in the Sync block's note, never a crash.
- The analyzer views, the setting presets and a Code card on every block are in the neutral core, so the Wi-Fi, tone and wlansync demos all carry them.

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
