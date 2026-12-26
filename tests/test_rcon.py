from factorio_llm_worker.rcon import AUTH, AUTH_RESPONSE, EXEC_COMMAND, decode_packet, encode_packet


def test_encode_packet_roundtrip():
    raw = encode_packet(7, EXEC_COMMAND, "hello")
    size = int.from_bytes(raw[:4], "little", signed=True)
    assert size == len(raw) - 4
    assert decode_packet(raw[4:]) == (7, EXEC_COMMAND, b"hello")


def test_encode_packet_auth():
    req_id, kind, body = decode_packet(encode_packet(1, AUTH, "secret")[4:])
    assert (req_id, kind, body) == (1, AUTH, b"secret")


def test_decode_packet_rejects_short_payload():
    import pytest
    from factorio_llm_worker.rcon import RconError
    with pytest.raises(RconError):
        decode_packet(b"\x01\x02")


def test_auth_response_constant():
    assert AUTH_RESPONSE == 2
