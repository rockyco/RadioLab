# RadioLab

**Explore radio signals, packet by packet.**

RadioLab is an interactive radio lab in your browser. Connect signal-processing blocks, change channel settings and see how the waveforms, spectra, constellations and receiver decisions change.

[Try the Wi-Fi demo in your browser](https://radiolab.algosilicon.com/) · [Watch the recorded demos](https://rockyco.github.io/radiolab-replay/) · [Install and run](docs/INSTALL.md)

![Interactive radio flowgraph](docs/img/chain.png)

*Select a block to inspect its signal, settings and code. Run the chain again to see the result.*

## Demos

- **Wi-Fi 802.11 a/n/ac** — An 802.11 a/n/ac link -- source, MAC, PHY, channel, receiver and the MAC that answers -- each block a Python model, with the receiver's views drawn packet by packet.
- **Wi-Fi sync (WLAN_Sync)** — The synchronisation front of an 802.11 receiver: find the packet, estimate and remove the carrier offset, find its first sample; each estimate judged against the truth. [Watch the recorded model and RTL runs](https://rockyco.github.io/radiolab-replay/#live) or [run RTL locally](docs/INSTALL.md#the-live-wlansync-demo-math-and-rtl-on-your-machine). The [WLAN_Sync project](https://github.com/rockyco/WLAN_Sync) provides the Python model and HLS C++.
- **Tone** — A generic demo graph: source -> channel -> rx -> compare.

The Demo menu follows `radiolab/demos/catalogue.py`. See the [guide](docs/INSTALL.md#demos) for the `--demos` option and demo configuration.

![WLAN_Sync recorded RTL simulation](docs/img/wlansync-replay.png)

*WLAN_Sync replay: synthetic packets, channel, synchroniser and Judge, with a recorded RTL run selected.*

## See the processing inside

Follow the signal through a chain, inspect the spectrum and waterfall, try different settings and open the code behind a block. The interface adapts to desktop and phone.

[Receiver stages](docs/img/block.png) · [Phone layout](docs/img/phone.png)

## Get started

[**Installation and simulation guide**](docs/INSTALL.md) — setup, demo commands, local RTL simulation, tests and architecture.

[**Add a block, a view or a demo**](docs/EXTENDING.md) — step by step, with short examples to run.

**Current release: 0.3.3** — A link that comes back by itself, and controls and presets that do what they say. [Release history](docs/INSTALL.md#releases).

## Open source and evaluation

The open edition contains Python models, the browser interface and tests. The recorded demonstrations include RTL simulation and FPGA results; WLAN_Sync also supports simulation of RTL you generate locally. AlgoSilicon provides commercial Wi-Fi RTL evaluation and board design packages.

[Apache-2.0](LICENSE) · [Attribution](NOTICE) · hello@algosilicon.com
