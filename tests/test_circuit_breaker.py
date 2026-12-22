from dvl.circuit_breaker import check_circuit_breaker


def test_same_error_hash_twice_trips():
    result = check_circuit_breaker("abc123", ["abc123"], round_count=2)
    assert result["tripped"] is True
    assert any("连续失败" in r for r in result["reasons"])


def test_three_rounds_trip_even_if_hash_changes():
    result = check_circuit_breaker("hash3", ["hash1", "hash2"], round_count=3)
    assert result["tripped"] is True
    assert any("总轮次" in r for r in result["reasons"])


def test_first_failure_does_not_trip():
    result = check_circuit_breaker("abc123", [], round_count=1)
    assert result["tripped"] is False
