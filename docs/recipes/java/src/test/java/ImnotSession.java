import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpRequest.BodyPublishers;
import java.net.http.HttpResponse.BodyHandlers;
import java.util.Map;
import java.util.UUID;

/** A test session of an imnot server. Copy this class into your tests: it needs Java 17 and Jackson. */
class ImnotSession {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HttpClient HTTP = HttpClient.newHttpClient();

    final String id = UUID.randomUUID().toString();
    final String url = System.getenv().getOrDefault("IMNOT_URL", "http://localhost:8000");

    /** Give your code this base URL... */
    final String baseUrl = url + "/imnot/s/" + id;

    /** ...or {@link #url} and this as its API key, token or client secret. */
    final String apiKey = "imnot_" + id;

    /** What the API answers, for this session only. */
    void setPayload(String partner, String datapoint, Object data) {
        admin("POST", "/" + partner + "/" + datapoint + "/payload/session", data);
    }

    /** Make up an entity of the partner's {@code entities:}; {@code values} fixes some of its fields. */
    JsonNode create(String partner, String entity, Map<String, ?> values) {
        String path = "/partners/" + partner + "/entities/" + entity;
        return admin("POST", path, Map.of("values", values)).at("/items/0/values");
    }

    /** Send the webhook of a {@code callback} datapoint. Returns once your service has answered. */
    JsonNode fireWebhook(String partner, String datapoint, String webhookUrl) {
        return admin("POST", "/" + partner + "/" + datapoint + "/callback/fire", Map.of("url", webhookUrl));
    }

    /** What your code sent in this session, newest first. */
    JsonNode requests() {
        return admin("GET", "/requests?session=" + id, null);
    }

    private JsonNode admin(String method, String path, Object body) {
        try {
            HttpRequest.Builder request = HttpRequest.newBuilder(URI.create(url + "/imnot/admin" + path))
                    .header("Content-Type", "application/json")
                    .header("X-Imnot-Session", id)
                    .method(method, body == null
                            ? BodyPublishers.noBody()
                            : BodyPublishers.ofString(JSON.writeValueAsString(body)));
            String adminKey = System.getenv("IMNOT_ADMIN_KEY");
            if (adminKey != null) request.header("Authorization", "Bearer " + adminKey);
            var response = HTTP.send(request.build(), BodyHandlers.ofString());
            if (response.statusCode() >= 400) {
                throw new IllegalStateException(
                        "imnot: " + method + " " + path + " answered " + response.statusCode() + ": " + response.body());
            }
            return JSON.readTree(response.body());
        } catch (IOException e) {
            throw new IllegalStateException("imnot does not answer at " + url, e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }
}
