from backend.announce import SERVICE_TYPE, own_address, service_info


def test_announces_only_the_public_address():
    info = service_info("https://budget.test/path", "10.0.0.5")
    assert (info.type, info.port) == (SERVICE_TYPE, 443)
    assert info.properties == {b"url": b"https://budget.test"}
    assert info.parsed_addresses() == ["10.0.0.5"]
    assert service_info("https://budget.test:8443", "10.0.0.5").port == 8443


def test_without_https_there_is_nothing_to_announce():
    assert service_info("http://localhost:8746", "10.0.0.5") is None


def test_knows_its_own_address():
    assert own_address().count(".") == 3
