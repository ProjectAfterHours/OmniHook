"""The hands-free record (SDP) says what the AT+BRSF handshake says."""
from bluetooth import at_handler as AT


def test_hd_voice_is_in_the_record_when_offered():
    assert AT.sdp_features("msbc") & (1 << 5)          # wide band speech
    assert not AT.sdp_features("cvsd") & (1 << 5)


def test_record_matches_the_handshake_features():
    brsf = int(AT.cmd_brsf("msbc").split("=")[1])
    sdp = AT.sdp_features("msbc")
    for bit in (0, 1, 2, 4):                            # same meaning in both
        assert bool(sdp & (1 << bit)) == bool(brsf & (1 << bit))
    assert not sdp & (1 << 3)                           # no voice recognition in either
    assert AT.HFP_SDP_VERSION == 0x0107
