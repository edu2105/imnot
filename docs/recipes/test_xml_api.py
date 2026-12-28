"""Recipe: an API that speaks XML.

Mock: partners/alderxml/partner.yaml. `rooms_left` and `guest_name` stand in for your code.
"""

import xml.etree.ElementTree as ET

import httpx


def rooms_left(base_url: str, hotel: str, token: str) -> int:
    request = f'<AvailabilityRequest EchoToken="{token}"><Hotel Code="{hotel}"/></AvailabilityRequest>'
    response = httpx.post(f"{base_url}/alderxml/availability", content=request, headers={"Content-Type": "text/xml"})
    response.raise_for_status()
    answer = ET.fromstring(response.content)
    assert answer.get("EchoToken") == token  # the answer to this request, not to another one
    return int(answer.find(f"Hotel[@Code='{hotel}']/Room").get("Available"))


def guest_name(base_url: str) -> str:
    return ET.fromstring(httpx.get(f"{base_url}/alderxml/reservations/current").content).findtext("Guest")


def test_the_answer_repeats_the_token_of_the_request(imnot_session):
    assert rooms_left(imnot_session.base_url, "LIS01", "t-1") == 3


def test_a_request_with_another_root_element_is_rejected(imnot_session):
    response = httpx.post(f"{imnot_session.base_url}/alderxml/availability", content="<Ping/>")

    assert response.status_code == 400
    assert ET.fromstring(response.content).text == "body.AvailabilityRequest: required"


def test_the_payload_file_is_served_as_written(imnot_session):
    imnot_session.use_global("alderxml", "reservation")

    assert guest_name(imnot_session.base_url) == "Zoë Núñez"


def test_an_answer_for_this_test(imnot_session):
    imnot_session.set_payload("alderxml", "reservation", "<Reservation><Guest>Ana Lee</Guest></Reservation>")

    assert guest_name(imnot_session.base_url) == "Ana Lee"


def test_an_invented_reservation(imnot_session):
    booking = imnot_session.create("alderxml", "booking", guest="Smith & Sons")  # escaped for you

    assert guest_name(imnot_session.base_url) == booking["guest"]
