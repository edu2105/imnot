// Recipe: retries and webhooks, tested from Node. Run it with `node --test`; see README.md.
// `getWithRetries` and `reservationSync` stand in for your code.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { test } from "node:test";

import { ImnotSession } from "./imnot.mjs";

async function getWithRetries(url, attempts = 4) {
  let response;
  for (let i = 0; i < attempts; i++) {
    response = await fetch(url);
    if (response.status !== 429 && response.status < 500) break;
    await new Promise((resolve) => setTimeout(resolve, 1000 * (response.headers.get("retry-after") ?? 1)));
  }
  return response;
}

// On each webhook, fetches the reservation it announces and stores it
function reservationSync(apiUrl) {
  const saved = [];
  const server = createServer(async (request, response) => {
    const { reservationId } = await new Response(request).json();
    const reservation = await fetch(`${apiUrl}/harbourpms/v1/reservations/${reservationId}`);
    saved.push(await reservation.json());
    response.end();
  });
  return { saved, server };
}

test("two failures, and then it recovers", async () => {
  const imnot = new ImnotSession();
  await imnot.setPayload("flakyco", "availability", { rooms: 3 });

  const response = await getWithRetries(`${imnot.baseUrl}/flakyco/v1/availability`);

  assert.deepEqual(await response.json(), { rooms: 3 });
  assert.deepEqual((await imnot.requests()).map((r) => r.status), [503, 503, 200]);
});

test("a new reservation is fetched and stored", async (t) => {
  const imnot = new ImnotSession();
  const { saved, server } = reservationSync(imnot.baseUrl);
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => server.close());
  const booking = await imnot.create("harbourpms", "reservation", { values: { nights: 3 } });

  const url = `http://127.0.0.1:${server.address().port}/webhooks`;
  const delivery = await imnot.fireWebhook("harbourpms", "reservation-created", url);

  assert.equal(delivery.status, "delivered");
  assert.equal(saved[0].id, booking.id);
  assert.equal(saved[0].checkOut, booking.check_out);
});
