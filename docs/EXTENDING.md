# Add a block, a view or a demo

[Installation and usage](INSTALL.md) comes first: the commands below need the first `pip install` line of that guide and run from the root of the clone. Each `--serve` command prints the address of its page; Ctrl-C stops it.

## Add a block

The example puts a clipping amplifier into the Wi-Fi link: [clip_block.py](../examples/clip_block.py) and its chain file [wifi_clip.json](../examples/wifi_clip.json).

1. Write a function. It takes a list of frames and returns a list of frames. A `Frame` holds samples (`data`) and a dictionary (`meta`); pass `meta` on, because it carries the packet number.
2. Describe the block with a `Kind`: a name, a title, its input and output ports, its parameters with their defaults, and the parameters the page may change (`knobs`), each with its range. Register it in `wifi_blocks.REGISTRY`.
3. Name it in a chain file. Copy `radiolab/demos/chains/wifi_link.json`, add the block to `blocks`, and change `edges` so that the signal goes through it. A chain file holds at most 16 blocks.
4. Run the Wi-Fi demo with your chain:

```sh
python examples/clip_block.py --serve --chain examples/wifi_clip.json
```

The page draws the block with its title, note, setting and output spectrum. No JavaScript is needed. Lower the backoff to 0 dB and watch packets fail.

To keep a block in RadioLab itself, add its `Kind` to `radiolab/demos/wifi_blocks.py` instead of a script of your own.

## Add a view

A view is a drawing of the frames at one output. In a small demo, `Session` takes a `taps` dictionary from a view to a `block.port`:

```python
taps={"spectrum": "noise.out", "constellation": "noise.out"}
```

`Session` knows four taps: `spectrum` (the waterfall comes with it), `constellation`, `correlation` and `packets`. Point one at another output, run the demo again, and the page draws it there.

A block you add to a Wi-Fi chain shows its output spectrum. Other views on it need code in the Wi-Fi profile: `block_views` in `radiolab/demos/wifi_live.py` and `messages` in `radiolab/demos/wifi_views.py`.

A new type of view needs three changes: its name in `VIEWS` of `radiolab/views/protocol.py`, the code that computes and sends its data, and its drawing code in `web/`.

## Add a demo

[mini_demo.py](../examples/mini_demo.py) is a whole demo in one file: QPSK symbols through noise.

1. Write one function per block.
2. Build a `Graph`: `add` each `Block` with its ports and `connect` them.
3. Make a `Session` with the graph and its `taps`, then call `record` and `process`.
4. Give `session.views()` to `serve`.

Without a page, it prints what it computed:

```sh
python examples/mini_demo.py
```

In the browser:

```sh
python examples/mini_demo.py --serve
```

This short form has no settings, presets, chain editor or Code buttons, and it is not in the Demo menu. Those need a profile: a subclass of `Live` (`radiolab/flow/live.py`, whose first lines list what a profile provides) and an entry in `radiolab/demos/catalogue.py`. `radiolab/demos/wifi_live.py` is a complete example.
