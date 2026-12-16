# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""radiolab.mac80211: the standard's CCMP vector, round trips of every module, and the MATLAB-generated frames replayed
(tests/data/mac80211_matlab_frames.json, written by tests/mac80211_matlab_xval.py)."""
import json
from pathlib import Path

import pytest

from radiolab.mac80211 import aggregate as A, ccmp, encap as E, frames as F, sequence as S, timing as T

FIXTURE = Path(__file__).parent / "data" / "mac80211_matlab_frames.json"
STA, AP, DA = "02a1c0000002", "aabbccddeeff", "02a1c0000001"


@pytest.mark.skipif(not ccmp.AVAILABLE, reason=ccmp.NOTE)
def test_ccmp_matches_the_standard_vector():
    h = bytes.fromhex("0808c32c0fd2e128a57c5030f1844408abaea5b8fcba8033")          # Retry set, Protected clear
    pt = bytes.fromhex("f8ba1a55d02f85ae967bb62fb6cda8eb7e78a050")
    tk = bytes.fromhex("c97c1f67ce371185514a8a19f2bdd52f")
    want = bytes.fromhex("0848c32c0fd2e128a57c5030f1844408abaea5b8fcba80330ce7002076970 3b5f3d0a2fe9a3dbf2342a643e43246e8"
                         "0c3c04d0197845ce0b16f976231d99f066".replace(" ", ""))
    assert ccmp.encrypt(h + pt, tk, 0xB5039776E70C) == want
    assert ccmp.decrypt(want, tk) == (pt, 0xB5039776E70C)
    with pytest.raises(ValueError, match="MIC"):
        ccmp.decrypt(want[:-6] + bytes([want[-6] ^ 1]) + want[-5:-4] + F.fcs(want[:-6] + bytes([want[-6] ^ 1]) + want[-5:-4]), tk)


def test_parse_names_every_field_and_the_reason_a_frame_is_dropped():
    m = F.build_data(b"abc", addr1=AP, addr2=STA, addr3=DA, to_ds=1, seq=4095, frag=3, more_frag=1, retry=1,
                     qos={"tid": 5, "ack_policy": 0})
    p = F.parse(m)
    assert p["ok"] and p["kind"] == "QoS Data" and (p["seq"], p["frag"], p["more_frag"], p["tid"]) == (4095, 3, 1, 5)
    assert F.by_role(p) == {"BSSID": F.show(F.addr(AP)), "SA": F.show(F.addr(STA)), "DA": F.show(F.addr(DA))}
    assert {f["layer"] for f in p["fields"]} == {"MAC"} and all(f["clause"] is None for f in p["fields"])
    assert F.parse(m[:-1] + bytes([m[-1] ^ 1]))["reason"] == "FCS mismatch"
    assert "too short" in F.parse(b"\x00" * 5)["reason"]
    assert F.parse(F.build_ack(STA))["kind"] == "Ack"
    ba = F.parse(F.build_ba(STA, AP, 5, 100, 0b1011))
    assert (ba["kind"], ba["ssn"], ba["tid"], ba["bitmap"]) == ("BlockAck", 100, 5, 0b1011)
    assert F.parse(F.build_bar(AP, STA, 5, 100))["ssn"] == 100


def test_fragmentation_round_trip_duplicates_and_reordering():
    msdu = bytes(range(256)) * 9
    hdr = dict(addr1=AP, addr2=STA, addr3=DA, to_ds=1, qos={"tid": 5})
    mpdus = S.fragment(msdu, 500, seq=7, **hdr)
    assert all(len(m) <= 500 and len(m) % 2 == 0 for m in mpdus[:-1]) and len({len(m) for m in mpdus[:-1]}) == 1
    ps = [F.parse(m) for m in mpdus]
    assert [(p["frag"], p["more_frag"], p["seq"]) for p in ps] == [(k, int(k < len(ps) - 1), 7) for k in range(len(ps))]
    d, dup = S.Defragmenter(), S.DuplicateFilter()
    out = [d.add(p) for p in ps if not dup.is_duplicate(p)]
    assert out[-1] == (msdu, None) and all(o == (None, None) for o in out[:-1])
    again = F.parse(S.fragment(msdu, 500, seq=7, retry=1, **hdr)[-1])
    assert dup.is_duplicate(again)
    d2 = S.Defragmenter()
    assert d2.add(ps[0]) == (None, None) and d2.add(ps[2])[1] is not None          # a gap drops the partial MSDU
    rb = S.ReorderBuffer(4094, 8)
    assert rb.receive(4095) == [] and rb.receive(4094) == [4094, 4095] and rb.receive(1) == []
    assert rb.receive(10) == [1] and rb.win_start == 3                             # beyond the window: it moves
    assert rb.receive(2) == [] and rb.discarded == [2] and rb.bar(10) == [10]
    sb = S.Scoreboard()
    for sn in (4095, 0, 2):
        sb.receive(sn)
    assert sb.bitmap(4095) == 0b1011 and S.acknowledged(0b1011, 4095, [4095, 1]) == {4095: True, 1: False}


def test_aggregation_and_a_damaged_delimiter_is_skipped():
    subs = A.parse_amsdu(A.amsdu([(DA, STA, b"x" * 5), (DA, STA, b"")]))["subframes"]
    assert [s["length"] for s in subs] == [5, 0]
    ms = [F.build_data(bytes([k]) * (10 + k), addr1=AP, addr2=STA, addr3=DA, to_ds=1, seq=k, qos={"tid": 5})
          for k in range(3)]
    for vht in (False, True):
        psdu, pre = A.ampdu(ms, vht=vht, psdu_length=400 if vht else None)
        assert [m["mpdu"] for m in A.deaggregate(psdu, vht)["mpdus"]] == ms
        bad = bytearray(psdu)
        bad[2] ^= 0xFF                                                             # the first delimiter's CRC
        d = A.deaggregate(bytes(bad), vht)
        assert d["skipped"] and [m["mpdu"] for m in d["mpdus"]] == ms[1:]
    assert A.parse_delimiter(A.delimiter(5000, vht=True))["length"] == 5000


def test_ipv4_udp_llc_round_trip_and_checksums():
    dg = E.ipv4(E.udp(b"hello", "192.0.2.2", "192.0.2.1", 50000, 5000), "192.0.2.2", "192.0.2.1", 1)
    assert E.checksum(dg[:20]) == 0
    llc = E.parse_llc(E.llc_snap(dg))
    p = E.parse_ipv4_udp(llc["payload"])
    assert llc["ethertype"] == 0x0800 and p["ok"] and p["payload"] == b"hello"
    assert {f["layer"] for f in llc["fields"] + p["fields"]} == {"LLC-SNAP", "IPv4", "UDP"}
    assert E.parse_ipv4_udp(dg[:10] + b"\x00\x00" + dg[12:])["reason"] == "IPv4 header checksum mismatch"


def test_channel_access_timing():
    assert T.contention_window(3, 15, 1023) == 127 and T.contention_window(9, 7, 15) == 15
    for band in T.BANDS:
        ev = T.access([{"airtime_us": 100, "ok": False}, {"airtime_us": 100}], "AC_VI", seed=1, band=band)
        kinds = [e["event"] for e in ev]
        assert kinds == ["aifs", "backoff", "tx", "no ack", "aifs", "backoff", "tx", "ack"]
        assert ev[5]["cw"] == 15
    assert T.nav({"duration": 60, "addr1": "x"}, 1000.0, own="y") == {"until_us": 1060.0, "duration": 60}


@pytest.mark.parametrize("band, sifs, ext, difs", [("2.4GHz", 10, 6, 28), ("5GHz", 16, 0, 34)])
def test_interframe_spaces_are_the_bands(band, sifs, ext, difs):
    """802.11-2020 Table 19-25 (HT; Table 18-5 ERP, Table 17-21 OFDM): SIFS 10 us + a 6 us signal extension at
    2.4 GHz, SIFS 16 us at 5 GHz; DIFS = SIFS + 2 slots; the Ack exchange's Duration is 60 us in both."""
    assert (T.sifs_us(band), T.signal_ext_us(band), T.aifs_us(2, band)) == (sifs, ext, difs)
    assert T.response_gap_us(band) == 16 and T.ack_duration_us(44, band) == 60
    tx, ack = [e for e in T.access([{"airtime_us": 100, "ack_us": 44}], "AC_BE", band=band) if e["event"] in ("tx", "ack")]
    assert tx["ext_us"] == ext and ack["t_us"] - (tx["t_us"] + 100) == ext + sifs     # the Ack starts 16 us after
    assert f"SIFS {sifs} us" in T.ifs_label(band) and (("signal extension 6 us" in T.ifs_label(band)) == bool(ext))
    with pytest.raises(ValueError, match="band '6GHz'"):
        T.ifs("6GHz")


@pytest.mark.skipif(not FIXTURE.exists(), reason="run tests/mac80211_matlab_xval.py to write the MATLAB fixture")
@pytest.mark.skipif(not (Path(__file__).parent / "mac80211_matlab_xval.py").is_file(),
                    reason="the MATLAB cross-validation script imports scapy (GPL-2.0) and is not in the open edition")
def test_matlab_generated_frames_replay():
    """Each MATLAB-generated frame: our build of the same fields is the same bytes, and our parser reads it back."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("xval", Path(__file__).parent / "mac80211_matlab_xval.py")
    x = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(x)
    frames = json.loads(FIXTURE.read_text())["frames"]
    assert frames
    for c in frames:
        assert x.ours(dict(c)).hex() == c["matlab"], c["id"]
        assert x.our_parse_ok(c, bytes.fromhex(c["matlab"]))[0], c["id"]


def test_edca_defaults_are_table_9_155():
    """802.11-2020 Table 9-155 in aCWmin/aCWmax (15/1023 for the OFDM, ERP and HT PHYs): BK and BE (aCWmin, aCWmax),
    VI ((aCWmin+1)/2-1, aCWmin), VO ((aCWmin+1)/4-1, (aCWmin+1)/2-1); AIFSN 7, 3, 2, 2. DIFS is AIFSN 2."""
    lo, hi = 15, 1023
    want = {"AC_BK": (7, lo, hi), "AC_BE": (3, lo, hi), "AC_VI": (2, (lo + 1) // 2 - 1, lo),
            "AC_VO": (2, (lo + 1) // 4 - 1, (lo + 1) // 2 - 1)}
    assert T.EDCA == want and T.DCF == (2, lo, hi)
    assert {T.TID_AC[t] for t in (1, 2)} == {"AC_BK"} and {T.TID_AC[t] for t in (0, 3)} == {"AC_BE"}
    assert {T.TID_AC[t] for t in (4, 5)} == {"AC_VI"} and {T.TID_AC[t] for t in (6, 7)} == {"AC_VO"}


TXTIME_FIXTURE = Path(__file__).parent / "data" / "mac80211_matlab_txtime.json"


@pytest.mark.skipif(not TXTIME_FIXTURE.exists(), reason="run tests/mac80211_matlab_txtime.py to write the MATLAB fixture")
def test_ofdm_airtime_is_matlabs():
    """17.4.3 against MATLAB's wlanNonHTConfig transmitTime: every 20 MHz rate, PSDUs of 14 (an Ack) to 4095 octets."""
    cases = json.loads(TXTIME_FIXTURE.read_text())["cases"]
    assert len(cases) == 8 * 6 and {c["rate_mbps"] for c in cases} == set(T.N_DBPS)
    for c in cases:
        assert T.ofdm_airtime_us(c["length"], c["rate_mbps"]) == c["matlab_us"], c
    assert T.ack_airtime_us() == 44 and T.txtime_us(14, 6, "2.4GHz") == 50 and T.txtime_us(14, 6, "5GHz") == 44


@pytest.mark.parametrize("band", ["2.4GHz", "5GHz"])
def test_control_response_duration_is_9_2_5_7(band):
    """The response's Duration = the eliciting frame's minus SIFS minus the response's TXTIME (with the extension)."""
    ack = T.txtime_us(T.ACK_LEN, 6, band)
    assert T.response_duration(T.ack_duration_us(band=band), band=band) == 0       # an unfragmented MSDU's Ack
    frag2 = 300                                                                    # a fragment followed by another
    d = 3 * T.sifs_us(band) + 2 * ack + frag2
    assert T.response_duration(d, band=band) == 2 * T.sifs_us(band) + frag2 + ack   # SIFS, fragment 2, SIFS, its Ack
    rts = 2 * T.sifs_us(band) + T.txtime_us(T.CTS_LEN, 6, band) + 500
    assert T.response_duration(rts, T.CTS_LEN, band=band) == T.sifs_us(band) + 500
    assert T.response_duration(5, band=band) == 0                                  # never below 0


def test_ack_timeout_is_10_3_2_11():
    """aSIFSTime + aSlotTime + aRxPHYStartDelay (20 us, Table 17-21 / Table 18-5): 39 us at 2.4 GHz, 45 at 5 GHz (the
    5 GHz value is MATLAB netmod edcaMAC's NonHTResponseTimeout, SIFS 16 + slot 9 + 20)."""
    assert (T.ack_timeout_us("2.4GHz"), T.ack_timeout_us("5GHz")) == (39, 45)


def test_control_response_rate_is_10_6_6_5():
    basic = (6, 12, 24)
    assert [T.response_rate(r, basic) for r in (54, 24, 18, 9, 6, 1)] == [24, 24, 12, 6, 6, 6]
    assert T.response_rate(54) == 6                                                # the lab's basic set {6}
    with pytest.raises(ValueError, match="rate 7 Mb/s"):
        T.ofdm_airtime_us(14, 7)


def test_receive_filter_and_the_response_owed():
    """9.2.4.3.3/.7 (RA, the Individual/Group bit), 9.2.4.3.4 (BSSID), 10.3.6 (group addressed: never answered),
    10.3.2.11 and 9.2.4.5.4 (which frames earn an Ack)."""
    me, other = STA, "02a1c0000009"
    def data(**kw):
        return F.parse(F.build_data(b"x", **{"addr1": me, "addr2": AP, "addr3": DA, "from_ds": 1, **kw}))
    r = F.receive(data(qos={"tid": 5, "ack_policy": 0}), me, AP)
    assert (r["accept"], r["respond"], r["clause"]) == (True, "Ack", "10.3.2.11")
    assert F.receive(data(), me, AP)["respond"] == "Ack"                                 # non-QoS Data: always
    for pol in (1, 2, 3):
        r = F.receive(data(qos={"tid": 5, "ack_policy": pol}), me, AP)
        assert r["accept"] and r["respond"] is None and r["clause"] == "9.2.4.5.4"
    r = F.receive(data(addr1=other), me, AP)
    assert (r["accept"], r["respond"], r["clause"]) == (False, None, "9.2.4.3.7")
    r = F.receive(data(addr1=F.BROADCAST), me, AP)                                     # BSSID (Address 2) = AP
    assert (r["accept"], r["respond"], r["clause"]) == (True, None, "10.3.6")
    assert F.receive(data(addr1="01005e000001"), me, AP)["accept"]                    # multicast: the I/G bit
    r = F.receive(data(addr1=F.BROADCAST, addr2=other), me, AP)                       # another BSS's broadcast
    assert (r["accept"], r["clause"]) == (False, "9.2.4.3.4")
    assert F.receive(data(addr1=F.BROADCAST, addr2=other), me)["accept"]              # no BSS given: any
    assert F.receive(F.parse(F.build_bar(me, AP, 5, 100)), me, AP)["respond"] == "BlockAck"
    assert F.receive(F.parse(F.build_ack(me)), me, AP)["respond"] is None
    m = F.build_data(b"x", addr1=me, addr2=AP, addr3=DA, from_ds=1)
    r = F.receive(F.parse(m[:-1] + bytes([m[-1] ^ 1])), me, AP)
    assert (r["accept"], r["respond"], r["clause"]) == (False, None, "9.2.4.8") and "FCS" in r["why"]
    assert F.is_group(F.BROADCAST) and not F.is_group(me)


def test_rts_ps_poll_and_management_are_read_and_answered():
    """Table 9-1's kinds; 10.3.2.9 (a CTS to an RTS, only while the NAV is idle), 10.3.2.11 (Management but Action No Ack,
    PS-Poll); a reserved subtype is named and never answered."""
    a1, a2 = F.addr(STA), F.addr(AP)                                                # the octets by hand, then the FCS
    assert F.build_rts(STA, AP, 2000)[:-4] == bytes.fromhex("b400d007") + a1 + a2
    assert F.build_cts(AP, 1940)[:-4] == bytes.fromhex("c4009407") + a2
    assert F.build_ps_poll(AP, STA, aid=1)[:-4] == bytes.fromhex("a40001c0") + a2 + a1
    assert F.build_mgmt("Action", b"", addr1=STA, addr2=AP, addr3=AP)[:-4] == bytes.fromhex("d0000000") + a1 + a2 + a2 + b"\0\0"
    rts = F.parse(F.build_rts(STA, AP, 2000))
    assert rts["ok"] and (rts["kind"], rts["addr1"], rts["addr2"], rts["duration"], rts["length"]) == (
        "RTS", F.show(F.addr(STA)), F.show(F.addr(AP)), 2000, 20)
    r = F.receive(rts, STA, AP)
    assert (r["accept"], r["respond"], r["clause"]) == (True, "CTS", "10.3.2.9")
    r = F.receive(rts, STA, AP, nav_idle=False)
    assert (r["accept"], r["respond"], r["clause"]) == (True, None, "10.3.2.9")
    cts = F.parse(F.build_cts(AP, 1940))
    assert cts["ok"] and (cts["kind"], cts["duration"], cts["length"]) == ("CTS", 1940, 14)
    assert F.receive(cts, AP)["respond"] is None                                    # a response, not answered
    poll = F.parse(F.build_ps_poll(AP, STA, aid=1))
    assert poll["ok"] and (poll["kind"], poll["duration"], poll["roles"]) == ("PS-Poll", 0xC001, ["BSSID", "TA"])
    assert F.receive(poll, AP)["respond"] == "Ack" and T.response_duration(poll["duration"]) == 0
    for kind in (k for k, (t, _) in F.KINDS.items() if t == 0):
        m = F.parse(F.build_mgmt(kind, b"body", addr1=STA, addr2=AP, addr3=AP, seq=9))
        assert m["ok"] and (m["kind"], m["seq"], m["body"], m["roles"]) == (kind, 9, b"body", ["DA", "SA", "BSSID"])
        assert F.receive(m, STA, AP)["respond"] == (None if kind == "Action No Ack" else "Ack"), kind
    b = F.receive(F.parse(F.build_mgmt("Beacon", b"", addr1=F.BROADCAST, addr2=AP, addr3=AP)), STA, AP)
    assert b["accept"] and b["respond"] is None
    for t, subs in {0: (7, 15), 1: (0, 1, 2, 15), 2: (1, 2, 3, 5, 6, 7, 13)}.items():
        for sub in subs:
            h = F.u16((t << 2) | (sub << 4)) + F.u16(60) + F.addr(STA) + F.addr(AP) + F.addr(AP) + F.u16(0) + F.u16(0)
            q = F.receive(F.parse(h + F.fcs(h)), STA, AP)
            assert not q["accept"] and q["respond"] is None and "reserved" in q["why"], (t, sub)
    for kind in ("QoS Data +CF-Ack", "QoS Data +CF-Poll", "QoS Data +CF-Ack +CF-Poll"):
        for pol in range(4):
            h = (F.u16(F.frame_control(kind)) + F.u16(60) + F.addr(STA) + F.addr(AP) + F.addr(AP) + F.u16(0)
                 + F.u16(F.qos_control(ack_policy=pol)))
            assert F.receive(F.parse(h + F.fcs(h)), STA)["respond"] == ("Ack" if pol == 0 else None), (kind, pol)


def test_a_response_goes_to_the_nonbandwidth_signaling_ta():
    """9.3.1.3, 9.3.1.4: the RA of a CTS or an Ack is the eliciting frame's TA with its Individual/Group bit at 0."""
    ta = "03a1c0000009"
    for build in (F.build_ack, F.build_cts):
        assert F.parse(build(ta))["addr1"] == "02:a1:c0:00:00:09" and build(AP)[4:10] == F.addr(AP)


def test_an_id_is_never_a_duration():
    """9.2.4.2: with bit 15 at 1 the field is no duration, so a response to the frame carries 0."""
    for v in (0x8000, 0xC001, 0xFFFF):
        assert T.response_duration(v) == 0
    assert T.response_duration(0x7FFF) == 0x7FFF - 60
