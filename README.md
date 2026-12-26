# RadioLab

**Explore radio signals, packet by packet.**

RadioLab is an interactive radio lab in your browser. Connect signal-processing blocks, change channel settings and see how the waveforms, spectra, constellations and receiver decisions change.

Try it in your browser at https://radiolab.algosilicon.com/: [the Wi-Fi link](https://radiolab.algosilicon.com/) and [the Wi-Fi sync](https://radiolab.algosilicon.com/wlansync/) · [Watch the recorded demos](https://rockyco.github.io/radiolab-replay/) · [Install and run](docs/INSTALL.md)

![Interactive radio flowgraph](docs/img/chain.png)

*Select a block to inspect its signal, settings and code. Run the chain again to see the result.*

## Demos

- **Wi-Fi 802.11 a/n/ac** — An 802.11 a/n/ac link -- source, MAC, PHY, channel, receiver and the MAC that answers -- each block a Python model, with the receiver's views drawn packet by packet. [Open it in your browser](https://radiolab.algosilicon.com/).
- **Wi-Fi sync (WLAN_Sync)** — The synchronisation front of an 802.11 receiver: find the packet, estimate and remove the carrier offset, find its first sample; each estimate judged against the truth. [Open it in your browser](https://radiolab.algosilicon.com/wlansync/), [watch the recorded model and RTL runs](https://rockyco.github.io/radiolab-replay/#live), or [run it on your machine](docs/INSTALL.md#the-live-wlansync-demo-math-and-rtl-on-your-machine) with recorded RTL runs or with RTL you generate. The [WLAN_Sync project](https://github.com/rockyco/WLAN_Sync) provides the Python model and HLS C++.
- **Tone** — A generic demo graph: source -> channel -> rx -> compare.

The Demo menu follows `radiolab/demos/catalogue.py`. See the [guide](docs/INSTALL.md#demos) for the `--demos` option and demo configuration.

![WLAN_Sync recorded RTL simulation](docs/img/wlansync-replay.png)

*The Wi-Fi sync demo: synthetic packets, channel, synchroniser and Judge, with a recorded RTL simulation selected.*

## See the processing inside

Follow the signal through a chain, inspect the spectrum and waterfall, try different settings and open the code behind a block. The interface adapts to desktop and phone.

[Receiver stages](docs/img/block.png) · [Phone layout](docs/img/phone.png)

## Get started

[**Installation and simulation guide**](docs/INSTALL.md) — setup, demo commands, local RTL simulation, tests and architecture.

[**Add a block, a view or a demo**](docs/EXTENDING.md) — step by step, with short examples to run.

**Current release: 0.3.6** — A tapped block shows its picture, and the page says when a preset changes the backend. [Release history](docs/INSTALL.md#releases).

## Open source and evaluation

The open edition contains Python models, the browser interface and tests. The recorded runs include RTL simulation and FPGA results for the Wi-Fi link, and RTL simulation for the Wi-Fi sync, which can also simulate RTL you generate on your machine. AlgoSilicon provides commercial Wi-Fi RTL evaluation and board design packages.

[Apache-2.0](LICENSE) · [Attribution](NOTICE) · hello@algosilicon.com
