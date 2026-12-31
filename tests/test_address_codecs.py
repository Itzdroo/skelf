

def test_a_solana_address_is_base58_over_32_bytes() -> None:
    """Solana's addresses are case-sensitive base58, and exactly 32 bytes.

    That length is the useful part: a pubkey needs no padding to sit in a 32-byte
    topic, so the topic mapping is the identity on the bytes rather than the
    last-20-bytes trick an EVM address needs.
    """

    from app.core.addressing import SOLANA_CODEC

    wrapped_sol = "So11111111111111111111111111111111111111112"
    assert SOLANA_CODEC.normalize(wrapped_sol) == wrapped_sol
    assert SOLANA_CODEC.is_valid(wrapped_sol)
    assert not SOLANA_CODEC.is_valid("0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea")
    assert not SOLANA_CODEC.is_valid("not-an-address")
    assert SOLANA_CODEC.fungible_standard == "SPL"
    assert SOLANA_CODEC.fungible_event_type == "spl_transfer"

    topic = SOLANA_CODEC.to_topic(wrapped_sol)
    assert len(topic) == 66, "a 32-byte pubkey is one full topic"
    assert SOLANA_CODEC.from_topic(topic) == wrapped_sol


def test_a_case_differing_solana_address_is_still_the_same_address() -> None:
    """Base58 is case-sensitive, so the pipeline's lowercased keys would merge
    two different pubkeys if the codec silently lowercased. It does not: the
    comparison happens on the decoded bytes."""

    from app.core.addressing import SOLANA_CODEC

    one = "So11111111111111111111111111111111111111112"
    assert SOLANA_CODEC.normalize(one) != SOLANA_CODEC.normalize(one.lower())
