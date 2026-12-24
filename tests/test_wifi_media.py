# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The TX source data: images and video in standard 802.11 QoS Data MPDUs, the P2V webcam link's image_link bytes
behind the lab app header (FRAME) in UDP/IPv4."""
import base64
import binascii
import zlib

import pytest

from radiolab.demos import wifi_media as M
from radiolab.demos import wifi as W
from radiolab.demos import wifi_knobs as K
from radiolab.demos.wifi_live import Live
from radiolab.views import protocol

wifi_stages = pytest.importorskip("radiolab.demos.wifi_stages")
private = pytest.mark.skipif(not wifi_stages.AVAILABLE, reason="needs the receiver model")


def test_mpdu_layout_is_the_p2v_app_layer_in_standard_802_11():
    """Built byte by byte (lab app header FRAME | P2V image_link v2 | UDP | IPv4 | LLC/SNAP | QoS Data header | FCS),
    not from the module: the image_link bytes are P2V's, unchanged, after the two-octet FRAME."""
    blob = bytes(range(256)) * 3
    (m, cfg), = M.mpdus([blob], 1000)
    link = bytes([0xA5, 0x5A, 0, 0, 1, 0]) + len(blob).to_bytes(2, "little") + blob
    link += (binascii.crc32(link) & 0xFFFFFFFF).to_bytes(4, "little")
    app = b"\x00\x00" + link                                            # FRAME 0
    assert m[:2] == bytes([0x88, 0x01]) and m[2:4] == (60).to_bytes(2, "little")      # Duration 60 us
    assert m[4:22] == bytes.fromhex("aabbccddeeff02a1c000000202a1c0000001")
    assert m[22:24] == b"\x00\x00" and m[24:26] == bytes([5, 0])          # sequence 0, fragment 0; TID 5
    assert m[26:34] == bytes.fromhex("aaaa030000000800") and m[34] == 0x45 and m[43] == 17
    assert m[62:-4] == app and m[-4:] == zlib.crc32(m[:-4]).to_bytes(4, "little") and cfg == len(m)

def test_round_trip_and_loss_fill():
    frames = [bytes([k]) * 2500 for k in range(3)]
    sent = [m for m, _ in M.mpdus(frames, 1000)]       # a frame: two image_link fragments, each MSDU in two MPDUs
    assert len(sent) == 3 * 4 == M.packets_for(frames, 1000)
    ra = M.Reassembly(sent)
    for s in sent:
        ra.add(s, s)
    assert [ra.frame(k)[0] for k in range(3)] == frames
    ra = M.Reassembly(sent)
    bad = bytearray(sent[1]); bad[100] ^= 1                      # an FCS failure: its MSDU is discarded whole
    for s, r in zip(sent, [sent[0], bytes(bad)] + sent[2:]):
        ra.add(s, r)
    blob, states = ra.frame(0)
    assert states == ["lost", "lost", "ok", "ok"] and set(blob[:M.CHUNK]) == {M.FILL} and blob[M.CHUNK:] == frames[0][M.CHUNK:]


def test_the_receiver_places_a_fragment_by_the_frame_number_it_carries(monkeypatch):
    """The receiver reads the frame from the lab app header it received, not from the run as sent: packets whose
    header says FRAME 1 land in frame 1 though they were sent first."""
    a, b = bytes([1]) * 500, bytes([2]) * 500
    sent = [m for m, _ in M.mpdus([a, b], 1000)]
    monkeypatch.setattr(M, "lab_header", lambda k: (1 - k).to_bytes(2, "little"))
    swapped = [m for m, _ in M.mpdus([a, b], 1000)]                  # same MAC sequence numbers, FRAME swapped
    monkeypatch.undo()
    ra = M.Reassembly(sent)
    ra.add(sent[0], swapped[0])
    assert ra.frame(1)[0] == a and ra.frame(0)[1] == ["lost"] and ra.frame(1)[1] == ["ok"]


def test_builtin_media_are_jpegs_that_fit():
    media = M.builtin()
    assert set(media) == {"image", "video"} and media["image"] and media["video"]
    for kind in media.values():
        for frames in kind.values():
            assert all(M.is_jpeg(f) for f in frames) and M.packets_for(frames, 1000) <= M.MAX_PACKETS


def test_upload_refusals():
    jpg = M.builtin()["image"]["rings"][0]
    ok = {"kind": "image", "frames": [base64.b64encode(jpg).decode()]}
    assert M.upload(ok) == ("image", [jpg])
    for bad, why in (({"kind": "audio", "frames": []}, "kind"), ({"kind": "image", "frames": []}, "at least one"),
                     ({"kind": "image", "frames": ["@@"]}, "base64"),
                     ({"kind": "image", "frames": [base64.b64encode(b"GIF89a").decode()]}, "JPEG"),
                     ({"kind": "image", "frames": [base64.b64encode(jpg).decode()] * 2}, "frames"),
                     ({"kind": "video", "frames": [base64.b64encode(b"\xff\xd8" + bytes(M.UPLOAD_MAX_BYTES) + b"\xff\xd9").decode()]}, "at most")):
        with pytest.raises(ValueError, match=why):
            M.upload(bad)


@private
def test_live_image_source_upload_and_public_refusal(tmp_path):
    live = Live(tmp_path / "a")
    r = live.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})
    assert r["state"] == "ready" and "PSDU length 100 -> 1000" in r["message"]
    assert f"framing {W.RAW} -> {W.STD}" in r["message"] and live.values["mac"]["framing"] == W.STD
    msgs = list(live.factory("math"))
    for m in msgs:                        # every message as the server sends it (an unknown view is refused there)
        protocol.encode(*m)
    blocks = {b["name"]: b for b in msgs[0][1]["graph"]["blocks"]}
    tx, src = ({k["name"]: k for k in blocks[n]["knobs"]} for n in ("tx", "source"))
    assert tx["packets"]["locked"].startswith("set by the image") and "upload" in src
    mac = {k["name"]: k for k in blocks["mac"]["knobs"]}["framing"]
    assert mac["disabled"].get(W.RAW) == K.MEDIA_NEEDS_MAC          # an image needs the standard MAC
    sent = [m for m in msgs if m[0] == "media" and m[1]["block"] == "source"]
    got = [m for m in msgs if m[0] == "media" and m[1]["block"] == "mac_rx"]
    assert len(sent) == 1 and got and got[-1][2] == sent[0][2]          # 25 dB: the frame arrives byte-exact
    jpg = M.builtin()["image"]["rings"][0]
    r = live.control({"cmd": "set", "block": "source", "param": "upload",
                      "value": {"kind": "image", "frames": [base64.b64encode(jpg).decode()]}})
    assert r["state"] == "ready" and live.values["source"]["media"] == "upload"
    assert [m for m in live.factory("math") if m[0] == "media" and m[1]["block"] == "source"][0][2] == jpg
    pub = Live(tmp_path / "b", allow_upload=False)
    assert "upload" not in {k["name"] for k in pub.knobs("math")["source"]}
    assert pub.control({"cmd": "set", "block": "source", "param": "upload", "value": {}})["state"] == "refused"


@private
def test_random_data_composes_with_either_mac(tmp_path):
    """The source and the MAC are slots: random data under the standard MAC is one MSDU a packet (no 802.11
    fragment), kept by mac_rx; switching back to the raw PSDU sends what the demo always sent (wifi_request.payload),
    byte for byte. The knob still takes its earlier names ("802.11 data", "FCS only"), as a saved chain carries them."""
    from radiolab.demos.wifi_request import payload
    live = Live(tmp_path, {"tx": {"packets": 3}})
    r = live.control({"cmd": "set", "block": "mac", "param": "framing", "value": "802.11 data"})
    assert r["state"] == "ready" and "re-ran Source, MAC TX, TX-PHY" in r["message"] and live.values["mac"]["framing"] == W.STD
    out = live.session._outputs
    psdus = [bytes(f.data) for f in sorted(out["tx.payload"], key=lambda f: f.meta["packet"])]
    assert [(p["seq"], p["frag"], p["more_frag"]) for p in map(M.parse, psdus)] == [(i, 0, 0) for i in range(3)]
    kept = sorted(out["mac_rx.data"], key=lambda f: f.meta["packet"])
    assert all(f.meta["mac"]["msdu"] == i and f.meta["mac"]["why"] is None and f.data.size for i, f in enumerate(kept))
    assert not any(m[0] == "media" for m in live.factory("math"))      # random data: no media views
    assert live.control({"cmd": "set", "block": "mac", "param": "framing", "value": "FCS only"})["state"] == "ready"
    assert live.values["mac"]["framing"] == W.RAW
    cfg, seed = K.tx_cfg(live.values["tx"]), live.values["channel"]["seed"]
    assert [bytes(f.data) for f in sorted(live.session._outputs["tx.payload"], key=lambda f: f.meta["packet"])] == \
        [payload(cfg, seed + i) for i in range(3)]


@private
def test_webcam_source_takes_the_cameras_frames_and_marks_the_runs_last_packet(tmp_path):
    """The webcam is a source component fed by the page's camera over the upload path: greyed until a capture
    arrives (with the reason), then the captured JPEG is the source, and the run's last mac_rx frame carries done
    (the page's live camera sends its next frame on it)."""
    live = Live(tmp_path / "a")
    data = {k["name"]: k for k in live.knobs("math")["source"]}
    assert data["data"]["disabled"].get("webcam") == K.WEBCAM_WAITS and data["camera"]["type"] == "camera"
    assert live.control({"cmd": "set", "block": "source", "param": "data", "value": "webcam"})["state"] == "refused"
    jpg = next(iter(M.builtin()["video"].values()))[0]
    r = live.control({"cmd": "set", "block": "source", "param": "camera",
                      "value": {"kind": "webcam", "frames": [base64.b64encode(jpg).decode()]}})
    assert r["state"] == "ready" and r["message"].startswith("Source: uploaded webcam, 1 frame(s)")
    assert live.values["source"]["data"] == "webcam" and live.values["mac"]["framing"] == W.STD
    src = {k["name"]: k for k in live.knobs("math")["source"]}
    assert not src["data"]["disabled"] and "media" not in src        # one choice: the frames the page captured
    msgs = list(live.factory("math"))
    sent = [m for m in msgs if m[0] == "media" and m[1]["block"] == "source"]
    got = [m for m in msgs if m[0] == "media" and m[1]["block"] == "mac_rx"]
    assert [m[2] for m in sent] == [jpg] and got[-1][2] == jpg             # 25 dB: byte-exact
    assert [bool(m[1].get("done")) for m in got] == [False] * (len(got) - 1) + [True]
    pub = Live(tmp_path / "b", allow_upload=False)
    pdata = {k["name"]: k for k in pub.knobs("math")["source"]}
    assert pdata["data"]["disabled"].get("webcam") == K.WEBCAM_OFF and "camera" not in pdata
    assert pub.control({"cmd": "set", "block": "source", "param": "camera", "value": {}})["state"] == "refused"


def _media(msgs, block):
    return [m for m in msgs if m[0] == "media" and m[1]["block"] == block]


@private
def test_the_mac_nodes_show_the_image_its_cut_and_what_was_rebuilt(tmp_path):
    """Under an image the source, MAC TX, compare and MAC RX nodes show the frame: MAC TX its cut (a cell per
    fragment, one MPDU each, by its bytes, with the sequence number), compare and MAC RX the frame as rebuilt; the
    first three draw it as their mini-plot. At -5 dB fragments are lost: their cells say so and their bytes are 0x80."""
    live = Live(tmp_path)
    assert live.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})["state"] == "ready"
    msgs = list(live.factory("math"))
    blocks = {b["name"]: b for b in msgs[0][1]["graph"]["blocks"]}
    for name in ("source", "mac", "mac_rx"):
        # the image is their glance (wifi_live.IMAGE_GLANCE), their data view follows as a panel
        assert blocks[name]["views"][0] == "media" == blocks[name]["mini"] and len(blocks[name]["views"]) == 2
    assert blocks["compare"]["views"] == ["packets", "bytes", "media"] and blocks["compare"]["mini"] == "packets"
    (sent,) = _media(msgs, "source")
    (cut,) = _media(msgs, "mac")
    n = len(live.session._outputs["tx.payload"])                      # one MPDU a fragment, one packet an MPDU
    jpg = sent[2]
    assert cut[2] == jpg and len(cut[1]["cut"]) == n and sum(cut[1]["cut"]) == len(jpg)
    # a cell an MPDU, labelled by the sequence and fragment numbers it is sent with (one sequence number an MSDU)
    psdus = [f.data.tobytes() for f in sorted(live.session._outputs["tx.payload"], key=lambda f: f.meta["packet"])]
    assert [(p["seq"], p["frag"]) for p in map(M.parse, psdus)] == list(zip(cut[1]["seqs"], cut[1]["frags"]))
    sns = list(dict.fromkeys(cut[1]["seqs"]))
    assert f"in {len(sns)} image-link MSDU(s)" in cut[1]["say"] and f"sent in {n} MPDU(s)" in cut[1]["say"]
    assert all(f == (cut[1]["seqs"][:j].count(s)) for j, (s, f) in enumerate(zip(cut[1]["seqs"], cut[1]["frags"])))
    assert sent[1]["frame"] == 0 and sent[1]["frames"] == 1 and f"{len(jpg)} B of JPEG" in sent[1]["say"]
    body = M.threshold(cut[1]["mpdu"]) - M.MAC_LEN - M.FCS_LEN        # an MPDU's frame body: no cell carries more
    assert all(0 < c <= body for c in cut[1]["cut"]) and "fragments" not in cut[1]
    for block in ("compare", "mac_rx"):
        got = _media(msgs, block)
        assert len(got) == n and got[-1][2] == jpg and got[-1][1]["fragments"] == ["ok"] * n
        assert [m[1]["arrived"] for m in got] == list(range(1, n + 1))     # the rebuild's progress, a packet a cell
        assert all(m[1]["seqs"] == cut[1]["seqs"] and m[1]["frags"] == cut[1]["frags"] for m in got)
        assert got[-1][1]["cut"] == cut[1]["cut"]
    assert [bool(m[1].get("done")) for m in _media(msgs, "compare")] == [False] * n   # one camera trigger a run
    assert live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": -5})["state"] == "ready"
    msgs = list(live.factory("math"))
    for block in ("compare", "mac_rx"):
        last = _media(msgs, block)[-1]
        states, body, at = last[1]["fragments"], last[2], 0
        assert "lost" in states
        for s, size in zip(states, last[1]["cut"]):
            assert s == "ok" or body[at:at + size] == bytes([M.FILL]) * size   # a lost fragment: 0x80
            at += size


def test_the_source_note_says_what_an_image_or_video_source_sends(tmp_path):
    """Under an image or a video the source's note names its JPEG frames, never the random octets it sends otherwise."""
    live = Live(tmp_path)
    for data in ("image", "video"):
        assert live.control({"cmd": "set", "block": "source", "param": "data", "value": data})["state"] == "ready"
        frames = live.media_frames(live.values)
        note = live.block_note("source", "math")
        assert "random octets" not in note.lower() and f"{len(frames)} frame(s), {sum(map(len, frames))} B of JPEG" in note
        assert note.startswith({"image": "The image as JPEG", "video": "The video clip as JPEG"}[data])


def test_the_reassembly_counts_the_cells_placed():
    """Reassembly.arrived: how many of a frame's cells have been placed (arrived or lost), in packet order."""
    frames = [bytes(range(256)) * 9, bytes(range(255, -1, -1)) * 5]
    order = [m for m, _ in M.mpdus(frames, 400)]
    re_ = M.Reassembly(order)
    assert sorted(re_.layout) == [0, 1] and sum(map(len, (re_.packets(0), re_.packets(1)))) == len(order)
    for j, b in enumerate(order):
        k = re_.add(b, None if j == 1 else b)
        assert re_.arrived(k) == re_.packets(k).index(j) + 1
    assert "lost" in re_.frame(0)[1] and re_.frame(1)[1] == ["ok"] * len(re_.packets(1))   # one MPDU lost: its MSDU


def test_without_an_image_the_mac_nodes_say_so(tmp_path):
    """Random data (and the rtl run, random data, and the board run, its recorded test data): source, MAC TX and MAC RX show no image view;
    their note's first sentence (the node's text) says there is no image and why."""
    live = Live(tmp_path, {"tx": {"packets": 2}})
    hdr = {b["name"]: b for b in live.session_header("math")["graph"]["blocks"]}
    for name in ("source", "mac", "mac_rx"):
        assert "media" not in hdr[name]["views"] and hdr[name]["mini"] == hdr[name]["views"][0] and \
            hdr[name]["note"].endswith(". No image in this run: the source sends random data.")
    assert "media" not in hdr["compare"]["views"]
    assert live.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})["state"] == "ready"
    for be in ("rtl", "board"):
        assert live.block_views("mac", be) == ["segments"] and \
            live.block_note("mac", be).endswith(". No image in this run: " + {"rtl": "the rtl run carries random data.",
                                                                  "board": "the board run carries its recorded test data."}[be])


def test_a_fragment_that_waits_for_its_msdu_is_held_and_not_lost():
    """The fragmentation preset counted up to six "lost" of a picture that arrived whole (reviewer, 24 December 2026)."""
    sent = [m for m, _ in M.mpdus([bytes(range(250)) * 4], 300)]           # one MSDU in several MPDUs
    assert len(sent) > 3
    re_ = M.Reassembly(sent)
    k = re_.frame_of(sent[0])
    for i, psdu in enumerate(sent[:-1]):
        re_.add(psdu, psdu)
        states = re_.frame(k)[1][:i + 1]
        assert "lost" not in states and states[-1] == "held", (i, states)
    re_.add(sent[-1], sent[-1])
    assert set(re_.frame(k)[1]) == {"ok"}
    gone = M.Reassembly(sent)                                  # one never arrives: at the end of its MSDU all of it is lost
    for i, psdu in enumerate(sent):
        gone.add(psdu, None if i == 1 else psdu)
        if i == 1:
            assert gone.frame(k)[1][:2] == ["held", "lost"]
    assert set(gone.frame(k)[1]) == {"lost"}
