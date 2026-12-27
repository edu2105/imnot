// A test session of an imnot server. Copy this file into your tests: it needs nothing but Node 20+.
import { randomUUID } from "node:crypto";

export class ImnotSession {
  constructor(url = process.env.IMNOT_URL ?? "http://localhost:8000", adminKey = process.env.IMNOT_ADMIN_KEY) {
    this.url = url.replace(/\/$/, "");
    this.id = randomUUID();
    this.baseUrl = `${this.url}/imnot/s/${this.id}`; // give your code this base URL...
    this.apiKey = `imnot_${this.id}`; // ...or this.url and this as its API key, token or client secret
    this.adminHeaders = { "Content-Type": "application/json", "X-Imnot-Session": this.id };
    if (adminKey) this.adminHeaders.Authorization = `Bearer ${adminKey}`;
  }

  // What the API answers, for this session only
  setPayload(partner, datapoint, data) {
    return this.#admin("POST", `/${partner}/${datapoint}/payload/session`, data);
  }

  // Make up an entity of the partner's `entities:`; `values` fixes some of its fields
  async create(partner, entity, { variant, values } = {}) {
    const { items } = await this.#admin("POST", `/partners/${partner}/entities/${entity}`, { variant, values });
    return items[0].values;
  }

  // Send the webhook of a `callback` datapoint to `url`. Resolves once your service has answered
  fireWebhook(partner, datapoint, url, options = {}) {
    return this.#admin("POST", `/${partner}/${datapoint}/callback/fire`, { url, ...options });
  }

  // What your code sent in this session, oldest first
  async requests() {
    return (await this.#admin("GET", `/requests?session=${this.id}`)).reverse();
  }

  async #admin(method, path, body) {
    const response = await fetch(`${this.url}/imnot/admin${path}`, {
      method,
      headers: this.adminHeaders,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`imnot: ${method} ${path} answered ${response.status}: ${await response.text()}`);
    return response.json();
  }
}
