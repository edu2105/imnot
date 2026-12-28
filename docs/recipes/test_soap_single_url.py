"""Recipe: SOAP with a single URL, where what is inside <Body> says which operation it is.

Mock: partners/kestrelpms/partner.yaml. `Pms` stands in for your code.
"""

import xml.etree.ElementTree as ET

import httpx
import pytest

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"


class Pms:
    def __init__(self, base_url: str) -> None:
        self.url = f"{base_url}/kestrelpms/soap"

    def call(self, message: str) -> ET.Element:
        """Send *message* in an envelope and return what comes inside the <Body> of the answer."""
        envelope = f'<s:Envelope xmlns:s="{SOAP}"><s:Header/><s:Body>{message}</s:Body></s:Envelope>'
        response = httpx.post(self.url, content=envelope, headers={"Content-Type": "text/xml; charset=utf-8"})
        answer = ET.fromstring(response.content).find(f"{{{SOAP}}}Body")[0]
        if answer.tag == f"{{{SOAP}}}Fault":
            raise RuntimeError(answer.findtext("faultstring"))
        return answer


def test_each_message_gets_its_own_answer(imnot_session):
    pms = Pms(imnot_session.base_url)
    imnot_session.set_payload(
        "kestrelpms",
        "get-reservation",
        f'<s:Envelope xmlns:s="{SOAP}"><s:Body><GetReservationResponse><Guest>Ana Lee</Guest>'
        "</GetReservationResponse></s:Body></s:Envelope>",
    )

    created = pms.call('<CreateReservationRequest xmlns="urn:kestrel" EchoToken="t-1"/>')
    found = pms.call('<k:GetReservationRequest xmlns:k="urn:kestrel" Id="K-1"/>')

    assert created.get("EchoToken") == "t-1"
    assert found.findtext("Guest") == "Ana Lee"
    # The journal tells them apart too, though the URL is the same; newest first
    assert [r["datapoint"] for r in imnot_session.requests()] == ["get-reservation", "create-reservation"]


def test_an_unknown_message_is_a_fault(imnot_session):
    with pytest.raises(RuntimeError, match="Unknown message"):
        Pms(imnot_session.base_url).call("<CancelReservationRequest/>")
