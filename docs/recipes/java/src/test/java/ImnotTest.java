import static org.junit.jupiter.api.Assertions.assertEquals;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpResponse.BodyHandlers;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.Test;

/** Recipe: retries and webhooks, tested from Java. {@code getWithRetries} and the receiver stand in for your code. */
class ImnotTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HttpClient HTTP = HttpClient.newHttpClient();

    static HttpResponse<String> get(String url) throws Exception {
        return HTTP.send(HttpRequest.newBuilder(URI.create(url)).build(), BodyHandlers.ofString());
    }

    static HttpResponse<String> getWithRetries(String url) throws Exception {
        HttpResponse<String> response = get(url);
        for (int retries = 3; retries > 0 && response.statusCode() >= 500; retries--) {
            Thread.sleep(1000 * response.headers().firstValueAsLong("Retry-After").orElse(1));
            response = get(url);
        }
        return response;
    }

    @Test
    void twoFailuresAndThenItRecovers() throws Exception {
        var imnot = new ImnotSession();
        imnot.setPayload("flakyco", "availability", Map.of("rooms", 3));

        var response = getWithRetries(imnot.baseUrl + "/flakyco/v1/availability");

        assertEquals(3, JSON.readTree(response.body()).get("rooms").asInt());
        assertEquals(List.of(200, 503, 503), imnot.requests().findValues("status").stream().map(JsonNode::asInt).toList());
    }

    @Test
    void aNewReservationIsFetchedAndStored() throws Exception {
        var imnot = new ImnotSession();
        var saved = new CopyOnWriteArrayList<JsonNode>();
        var service = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        service.createContext("/webhooks", exchange -> {
            try (exchange) {
                String id = JSON.readTree(exchange.getRequestBody()).get("reservationId").asText();
                saved.add(JSON.readTree(get(imnot.baseUrl + "/harbourpms/v1/reservations/" + id).body()));
                exchange.sendResponseHeaders(200, -1);
            } catch (Exception e) {
                throw new RuntimeException(e);
            }
        });
        service.start();
        try {
            var booking = imnot.create("harbourpms", "reservation", Map.of("nights", 3));

            String url = "http://127.0.0.1:" + service.getAddress().getPort() + "/webhooks";
            var delivery = imnot.fireWebhook("harbourpms", "reservation-created", url);

            assertEquals("delivered", delivery.get("status").asText());
            assertEquals(booking.get("id"), saved.get(0).get("id"));
            assertEquals(booking.get("check_out"), saved.get(0).get("checkOut"));
        } finally {
            service.stop(0);
        }
    }
}
