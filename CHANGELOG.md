# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
## [1.14.0] - 2026-12-28

### Added

- Asynchronous SOAP answers: a callback URL inside the XML, and an acknowledgement of your own ([9cdaf28](https://github.com/edu2105/imnot/commit/9cdaf2891b94c22e95b9f081f631e17a440758ae))
- Several endpoints on one URL, told apart by the request with `match:` ([a56e2d4](https://github.com/edu2105/imnot/commit/a56e2d4994b7f8189bf284a8280dce915712d7a4))
- XML in answers, requests, webhooks and payload files ([c221dda](https://github.com/edu2105/imnot/commit/c221dda32a1666c5af2be46fc29e3607deb9536e))

### Fixed

- Secrets inside XML requests are redacted in the request journal ([ea29430](https://github.com/edu2105/imnot/commit/ea29430307502f740f77c549cda8b7bfe958e8d8))

## [1.13.0] - 2026-12-27

### Added

- Test classes and recipes for Node and Java ([c4f1850](https://github.com/edu2105/imnot/commit/c4f18506ec84e7c9007de1b10b9d57d098c20d49))
- `pytest-imnot`, a package that installs imnot and its pytest plugin ([71358ab](https://github.com/edu2105/imnot/commit/71358ab5ec9de71b2bff18f8d4ce82fc9f18dd80))
- Import an OpenAPI document from the admin UI, or with `POST /imnot/admin/partners/import/openapi` ([fe1c228](https://github.com/edu2105/imnot/commit/fe1c22899cb58e4be489a6b61acf4301dfa3688c))
- The OpenAPI import joins jobs with a result on another path, or shared by several operations ([81146e0](https://github.com/edu2105/imnot/commit/81146e04117385cd5b0795bda007fe335a70866c))

### Fixed

- Keep the body of requests that offer HTTP/2, such as every POST of Java's HttpClient ([e44e769](https://github.com/edu2105/imnot/commit/e44e769b76dec3308ba187eade7c366e0204ce16))
- `imnot import openapi --force` leaves no payload files of the earlier import, and partner.yaml is always UTF-8 ([47536cb](https://github.com/edu2105/imnot/commit/47536cb81a7cea5aaadc060328649435aa29e6c7))
- Polling jobs whose result is on another path run in the tester and survive a Builder save ([348849d](https://github.com/edu2105/imnot/commit/348849d189f0a5dfa09a8d16b77cd58c69a48f71))

## [1.12.0] - 2026-12-27

### Added

- `imnot import openapi` creates a partner from an OpenAPI 3 or Swagger 2 document ([ec09c1a](https://github.com/edu2105/imnot/commit/ec09c1a9ff213117daa45ceac2fd43c3b0760b56))

### Documentation

- Say what imnot is useful for beyond missing partner access ([c3538fb](https://github.com/edu2105/imnot/commit/c3538fb2b6d0abc8ba6e96f6a019dc8d719ce088))

### Fixed

- Polling fills every path parameter in `id_header_value`, not only `{id}` ([3a1f8f0](https://github.com/edu2105/imnot/commit/3a1f8f0a0666dfd06689c6b67a897bc666f1cfcc))
- `static` answers with `204` or `304` no longer send a body, which made the server log an error ([03c2b24](https://github.com/edu2105/imnot/commit/03c2b2420c124dfa32c937e6ae4201b30253a169))

## [1.11.0] - 2026-12-27

### Added

- Generated data that is the same in the webhook, the detail and the list ([0c441fb](https://github.com/edu2105/imnot/commit/0c441fb6b3f48adc2431a7eef17902fe66144c70))
- Every common rate limit algorithm, partner-wide rules and a compliance report ([7fd34b6](https://github.com/edu2105/imnot/commit/7fd34b605d2873ca7d5e15564039b71621ac6695))
- Real signature formats and webhooks with no submit ([ada976d](https://github.com/edu2105/imnot/commit/ada976d0256b5ae7266cf8cab0cd13b0bb95b1f3))
- Join a session from the base URL or a credential ([7426a5d](https://github.com/edu2105/imnot/commit/7426a5da245961e98d6a55d1b453152ad8cc5698))

### Changed

- `rate_limit` counts each session apart; before, all sessions shared one count ([7fd34b6](https://github.com/edu2105/imnot/commit/7fd34b605d2873ca7d5e15564039b71621ac6695))
- `rate_limit` is checked before `delay_ms` and `fail:`: a simulated failure uses quota, and a `429` is not delayed ([7fd34b6](https://github.com/edu2105/imnot/commit/7fd34b605d2873ca7d5e15564039b71621ac6695))

### Documentation

- README opens with what imnot is for and a smoke test with an invented reservation

## [1.10.0] - 2026-12-08

### Added

- Pytest plugin and Python client ([c541bb0](https://github.com/edu2105/imnot/commit/c541bb0d940c2b067f582af7a3563f7cae352c58))

### Changed

- One default for max_request_bytes ([491785c](https://github.com/edu2105/imnot/commit/491785c3313b5d033d8a5a2edc9088a8506e749f))

### Documentation

- Recipes by flow, each with a partner.yaml and a test that runs in CI ([8b72f54](https://github.com/edu2105/imnot/commit/8b72f549f51814a45e0629d74166102823603726))
- README first screen shows the problem, a demo and a working example ([3e633d0](https://github.com/edu2105/imnot/commit/3e633d0595482767bf0785ac10efeeb9a3784afa))
- Version placeholder, container logs on a failed start, files imnot start creates ([69e7427](https://github.com/edu2105/imnot/commit/69e742719d6319ca32b972dc7679ad47f60e3ab6))
- First mock in 5 minutes, CI recipes, glossary ([ef3a437](https://github.com/edu2105/imnot/commit/ef3a4379c6afc1dacacf5a1c00f26fe78b909256))
- The admin UI and API are open unless IMNOT_ADMIN_KEY is set ([46257eb](https://github.com/edu2105/imnot/commit/46257ebbc026cd99105449c2d31f7a9796ffc181))

### Fixed

- An empty X-Imnot-Session on the global upload counts as absent; E2E follows the polling session rule ([8d72472](https://github.com/edu2105/imnot/commit/8d724722cd5677e94fb255b05078a839d92f334c))
- Polling ids keep their session, session header trap on global upload, callback and Load Test hardening ([678391d](https://github.com/edu2105/imnot/commit/678391daf20fcac548c5d5e4436a28d409c7589f))
- Reject only the values that failed at runtime ([6eba080](https://github.com/edu2105/imnot/commit/6eba080a716668a78abbd9e1bab6557841b282f8))
- Reserve imnot's own paths, reject YAML that failed at runtime, apply force edits whole ([cf8f655](https://github.com/edu2105/imnot/commit/cf8f65550af1c278b630e3227e87b1b9a351a30e))
- Bound what unauthenticated traffic can make imnot keep (request size, journal, counters, rows) ([dd167f2](https://github.com/edu2105/imnot/commit/dd167f2d13228bb3098d892b1d84240aac7c6c6a))
- Run docs/recipes as its own pytest project ([3a14b7e](https://github.com/edu2105/imnot/commit/3a14b7e1228cf4ee3e6c9594bd8202762f0a4055))

## [1.9.0] - 2026-11-19

### Added

- Optional Prometheus metrics at /imnot/metrics ([ba9b247](https://github.com/edu2105/imnot/commit/ba9b2479da1025d80eb43b42e48431ded389f1dd))
- JSON logs with structured HTTP fields ([625d0b4](https://github.com/edu2105/imnot/commit/625d0b44ee88f87a7686136ee0e023d103417f63))
- Every [logging], [pagination] and [ui] setting from IMNOT_<SECTION>_<KEY> ([de9c65b](https://github.com/edu2105/imnot/commit/de9c65b9e85288a46f08775d9fbe1228e4144aa5))

### Documentation

- Prometheus metrics ([4444d4e](https://github.com/edu2105/imnot/commit/4444d4e9bbf3c220ffb4123f4f8b794c24b095f3))
- Config from environment variables and JSON logs ([b25cee1](https://github.com/edu2105/imnot/commit/b25cee1c5016d86653770b322b8e3089ee4c043e))

### Fixed

- Count an unhandled error as a 500; document the skipped result ([bc1807c](https://github.com/edu2105/imnot/commit/bc1807c94c7be6891e5cf25fe3496272b126d041))
- A --strict refusal reaches the console as JSON with file-only logs; skip prefixed Kubernetes service links ([ae7af2d](https://github.com/edu2105/imnot/commit/ae7af2dea18e0a1fb5654696dfc56dce4e2a99d8))
- Strict partner checks are logged in JSON mode; skip Kubernetes service-link variables ([7bcf0be](https://github.com/edu2105/imnot/commit/7bcf0be6d27a1e615b00fdd93be5e7ea0ede8cff))

## [1.8.0] - 2026-11-19

### Documentation

- The egress check narrows DNS rebinding, it does not pin ([df01d92](https://github.com/edu2105/imnot/commit/df01d928da46adb088ddc5ff653939060ee7e7ac))
- Where a callback may go and IMNOT_CALLBACK_ALLOWED_HOSTS ([f994a49](https://github.com/edu2105/imnot/commit/f994a49503653adcd81eb9d6666d1e5b853fb5f1))
- Admin key hardening and journal body redaction ([9c18272](https://github.com/edu2105/imnot/commit/9c1827265d9b28497ef1c8f8427a4dc78d3ae21e))

### Fixed

- Reject Infinity and NaN with 422 instead of 500 ([92f1130](https://github.com/edu2105/imnot/commit/92f113022cdc242f90649f09437522635be64d5f))
- Never call link-local or metadata addresses; opt-in allowed hosts ([626e332](https://github.com/edu2105/imnot/commit/626e332d1cd0dc1a4ef0e6e3b8c0cab990e43f3a))
- Bound field names in the redaction regexes; one more real name out of the changelog ([f73af8e](https://github.com/edu2105/imnot/commit/f73af8ef281155df932810fb0e66c88344044dc8))
- Redact secret-named fields in the query and JSON/form bodies ([9e365d4](https://github.com/edu2105/imnot/commit/9e365d47ea99187ef3602682e7973310fa8b8b32))
- Slow down failed admin logins, warn on short keys, --require-admin-key ([8cee05c](https://github.com/edu2105/imnot/commit/8cee05c34ababa962ac0f6620cfc8c83b1727423))

### Maintenance

- Keep a real product name out of the changelog ([e2b2e3d](https://github.com/edu2105/imnot/commit/e2b2e3d4022290718b3a3a7638694e9056c210e4))

## [1.7.0] - 2026-11-19

### Added

- First-use empty state with Create your first partner and Load examples ([150e5e6](https://github.com/edu2105/imnot/commit/150e5e654f6b66347bd89f5246ed198713c7f0ad))
- Load the example partners from the admin API, init --empty, strict accepts an empty partners dir ([7041b1b](https://github.com/edu2105/imnot/commit/7041b1badcb1ecaba998085dc4b33041f75f164c))
- --instance-name labels an instance in the UI and /healthz ([aa8fcb1](https://github.com/edu2105/imnot/commit/aa8fcb10fd782f753db44d1f0c8c97e166386183))
- Stateless banner, download partner.yaml, reload warning ([cefd2b2](https://github.com/edu2105/imnot/commit/cefd2b2acd57988815036b37bb5a022c2a924fd1))
- Partners changed through the admin API live in memory ([de7baa9](https://github.com/edu2105/imnot/commit/de7baa968938dbf49abcf42cc9f704836927672a))
- Stateless and strict modes, options from environment variables ([059415c](https://github.com/edu2105/imnot/commit/059415c6a50bd3c9203a44ee55a7ebcb001a59aa))

### Documentation

- Start without init, Builder, one instance per team ([3f9344e](https://github.com/edu2105/imnot/commit/3f9344e3859eab78ccdcb3c595f977929d2dcae0))
- Init --empty, the examples endpoint and the empty-directory rule of --strict/validate ([d9da135](https://github.com/edu2105/imnot/commit/d9da1358256e4428e12ea03c473679508c2c13d0))
- Changing partners on a stateless server ([4f95add](https://github.com/edu2105/imnot/commit/4f95add586a247cc876456c0224895161ba407e9))
- Shorter container bullet, clearer one-replica limit ([f602639](https://github.com/edu2105/imnot/commit/f602639ee913a96bbec176f2e0be4e9aff118344))
- Container mode, deployment model and upgrade notes ([034235a](https://github.com/edu2105/imnot/commit/034235a1d2c5c2066d43f454c1a75c669da07be9))

### Fixed

- Say 'created' only when partners/ was actually created ([9a35472](https://github.com/edu2105/imnot/commit/9a35472efd79f12539b171f179c65de5125b6a17))
- Create partners/ next to the database when none is found ([9feda64](https://github.com/edu2105/imnot/commit/9feda6407042bcaf643fd1946ed2a13d324db569))
- Download keeps the partner name in the file name ([0736b40](https://github.com/edu2105/imnot/commit/0736b400ee7f80c0e39ed6f8d98e25e86217e854))
- Load test without target_url, body rules in paginated, cursor scope ([66f07b7](https://github.com/edu2105/imnot/commit/66f07b7daf1b4c68fb70fe53edbae82bbff20243))

### Maintenance

- Regenerate openapi.json with the examples endpoint ([0cb5db0](https://github.com/edu2105/imnot/commit/0cb5db08d90d98d774967561cd3afc6216c7c945))

## [1.6.0] - 2026-11-18

### Added

- One X-Imnot-Session can cover several datapoints ([43e838d](https://github.com/edu2105/imnot/commit/43e838da3cfddbb5542dfb9f04d301eb702c009f))
- Partner-shaped error: blocks for validate: and rate_limit: ([02f57e4](https://github.com/edu2105/imnot/commit/02f57e4f8fa4160f2850b59f62685593ef0a326d))
- Custom headers, HMAC signature and retries ([565e01e](https://github.com/edu2105/imnot/commit/565e01eaacc8afc63a411ec719960b4a4cf65eae))
- Unregister routes whose endpoint, datapoint or partner was removed ([0a8e0f2](https://github.com/edu2105/imnot/commit/0a8e0f277dfde641332f604c9a4c924406f70269))
- A third example partner so imnot init covers all six patterns ([a31fc91](https://github.com/edu2105/imnot/commit/a31fc91ef6a98ad98863ae388d15537a64abcd31))
- Builder edits keep every field; only ask for an admin key when needed ([981b4ea](https://github.com/edu2105/imnot/commit/981b4ea03961c70aa0acdc8178c6145611590596))
- Startup summary, 404 hints, upload checks and project-root discovery ([44874ac](https://github.com/edu2105/imnot/commit/44874ac93c8a9a85b8a13852a3e55ffbbe00fe95))
- Response templating with {{path.x}}, {{query.x}}, {{headers.x}}, {{body.x}} and {{request_id}} ([478d959](https://github.com/edu2105/imnot/commit/478d959c2039ffb5f633ba7f38c22f370e181e6b))
- Payload_by picks a response per path parameter value ([36a06a5](https://github.com/edu2105/imnot/commit/36a06a5d3730582072729c43ddef6137a0fa2795))
- Pending responses N times per id, and 404 for unknown ids ([b0f0336](https://github.com/edu2105/imnot/commit/b0f033658399cc60a66bae1017f27d577c13e090))
- Fault injection with endpoint-level delay_ms and fail: blocks ([827c869](https://github.com/edu2105/imnot/commit/827c869037c1f6f91fb3de8c35d5b844b16a85cf))
- Load partners/<partner>/payloads/<datapoint>.json as global payloads ([1b0fe91](https://github.com/edu2105/imnot/commit/1b0fe914d561dd0d91c3404bbc682fc3330f3cdc))
- One strict YAML validator for start, reload, generate and imnot validate ([0ddce85](https://github.com/edu2105/imnot/commit/0ddce8554212f6423c45ade4195bb4faedfcf16e))
- Request journal at GET/DELETE /imnot/admin/requests ([1011499](https://github.com/edu2105/imnot/commit/1011499f39cd8dae970d9c09e8845015d43709d1))

### Changed

- One payload shape rule for uploads and payload files; drop load_partners(quiet) ([287144d](https://github.com/edu2105/imnot/commit/287144dc397e9c104dfd61b50848d94aa13a5ce8))
- Name the payload_by lookup value param_value ([8015b2e](https://github.com/edu2105/imnot/commit/8015b2e0261f3a1f054dc9605f65be47ff13f9b2))
- Pass the endpoint to _add instead of looking it up again ([f0fb0c2](https://github.com/edu2105/imnot/commit/f0fb0c26f2e6dd4f4c25c76cccfd6ce54c1ab909))
- Keep the callback and generates_id rules only in the loader ([df0b83c](https://github.com/edu2105/imnot/commit/df0b83ce9f442bbb03e242043f3781a1b9e79775))

### Documentation

- Fix stale defaults and claims in README, cli.md, load-test.md and the toml template ([4c45c03](https://github.com/edu2105/imnot/commit/4c45c03bf27d025421f69df118c1cc9ca8101d2e))

### Fixed

- Don't say an unknown key is 'ignored' when it is an error ([4692e55](https://github.com/edu2105/imnot/commit/4692e5552a1873104661254d6244c03da55864d6))
- Migrate inside an explicit transaction; warn before deleting a multi-datapoint session ([2ff9065](https://github.com/edu2105/imnot/commit/2ff9065032a39b751a299247a98325e9bde965ca))
- Empty body when error: has none, joined list headers, shared status check ([7eb7c2f](https://github.com/edu2105/imnot/commit/7eb7c2fdaff3f565993cd92e8c2c6689099689e9))
- Omit headers whose placeholder has no value; document delivery settings ([b050524](https://github.com/edu2105/imnot/commit/b0505246559cd2bf19b7245e47d62c7edf53426c))
- Protect HTTP-registered partners and stop re-registering live routes ([1254606](https://github.com/edu2105/imnot/commit/125460652985b8910091e1dbd78b8854dc05ee20))
- Carry only keys the new pattern accepts; warn about endpoints the form drops ([e7ea69e](https://github.com/edu2105/imnot/commit/e7ea69e8d681c15a05b2fbd2227d2aa1b481b978))
- Give header-mode callbacks the submit body and share the render helper ([ee9a14f](https://github.com/edu2105/imnot/commit/ee9a14f565ac33e301d4f49e8546265ea2317f9b))
- Seed payload files from the app lifespan, after the store is initialised ([dfbe5f6](https://github.com/edu2105/imnot/commit/dfbe5f67aa0582aff535ddcf54c4d02d2a14219d))
- Record mock routes like /docsign and clarify what is redacted ([596051e](https://github.com/edu2105/imnot/commit/596051e6e128fdc69ff7d3c4011b272c5f8eff42))
- Copy partners/README.md into the build so the wheel can bundle it ([338c40e](https://github.com/edu2105/imnot/commit/338c40e42a5dcf307a380c373b9d2154247198e7))
- Write module loggers (loader, callback, store) to the CLI log ([39258fa](https://github.com/edu2105/imnot/commit/39258fa3eed11f7374361447727271de541f5121))
- Serve imnot's own READMEs from /imnot/docs in pip installs ([2182625](https://github.com/edu2105/imnot/commit/218262509462c80ffcb27d385df0af7dfec922e0))
- Disable Builder Save until the edit form changes ([8956e6d](https://github.com/edu2105/imnot/commit/8956e6d6448495ced70d4424b09fd54d0cff9b07))
- Stop the Builder edit mode from silently dropping YAML fields ([fb4c8db](https://github.com/edu2105/imnot/commit/fb4c8db985dc178f6f20a71822cd0c6f986b0baa))
- Unregister a partner's routes when it is deleted ([eb674ca](https://github.com/edu2105/imnot/commit/eb674ca79d7db2e7b0e24fe47839a14ca2c212bf))
- Report the package version in the OpenAPI schema ([2712c69](https://github.com/edu2105/imnot/commit/2712c69e07da03a069f108107297668c81235a35))
- Serve list and falsy bodies verbatim and apply response headers ([9d6ec1e](https://github.com/edu2105/imnot/commit/9d6ec1e2a8f6c748b7444a0ca1e94e8028fff87c))
- Keep imnot.toml settings under start --reload ([892b96d](https://github.com/edu2105/imnot/commit/892b96d150087d065ec795f02522a45d2987c7d2))
- Skip empty or non-mapping partner.yaml instead of crashing ([7bf307a](https://github.com/edu2105/imnot/commit/7bf307a3e22dd43d8092834a0e052fc55622692b))
- Fall back to python3 when there is no .venv ([c997c6b](https://github.com/edu2105/imnot/commit/c997c6bf1fe9728add06a1f008c1c0417f8d77a7))

### Maintenance

- Show the E2E output when it fails ([a55709d](https://github.com/edu2105/imnot/commit/a55709d20d18eeb967f835820f5e002d01e1c8f0))
- Tidy the PAYLOAD_PATTERNS comment and unused test fixture ([af20897](https://github.com/edu2105/imnot/commit/af20897cc914cc1d97c45424ed7d82f399527b8f))
- Replace real product names with fictional ones ([a821f08](https://github.com/edu2105/imnot/commit/a821f08a2bc0e4832e0ac2dd5d4e27903837f080))
- Share the version constant with /healthz and refresh openapi.json ([a5582ca](https://github.com/edu2105/imnot/commit/a5582cae7b399d6f82bc97a512f1bb3835dbddf2))
- Add tools/verify.sh and use the venv python in Makefile ([473befd](https://github.com/edu2105/imnot/commit/473befd9cf25f07e9a24247b811480a79c1c9c32))

## [1.5.0] - 2026-08-29

### Added

- Add total_pages field to page_number_url style ([8ac1c8a](https://github.com/edu2105/imnot/commit/8ac1c8a417a3bea78107170ee9ae5430d97b6718))
- Add page_number_url style for DRF-style pagination ([d56323f](https://github.com/edu2105/imnot/commit/d56323f72a557fd374dbb3a9e85cf8ea42769b9f))

### Fixed

- Warn that page_number_url rate_limit edits need a restart ([b7624ac](https://github.com/edu2105/imnot/commit/b7624acc287f8489fa2b00054b2804495c274d3d))

## [1.4.0] - 2026-08-28

### Added

- Add requests_per_minute field to Builder for fetch pattern ([6bf05d5](https://github.com/edu2105/imnot/commit/6bf05d5a9fcd8daf01681338381a7a2ab83d013a))
- Simulate 429 rate limiting via token bucket, fetch pattern only ([4561df6](https://github.com/edu2105/imnot/commit/4561df6f2d9ebd7edf015089524a069d8b16555f))
- Opt-in request validation via validate: block ([53b386f](https://github.com/edu2105/imnot/commit/53b386fcaad8d5e99228b46d2d2dd10d57a8a713))
- Add static schema export and make openapi target ([7c726a3](https://github.com/edu2105/imnot/commit/7c726a3ba90b356b78b73d7e7807a6d90c0b0649))
- Add cursor and page-number pagination styles ([8fad8a7](https://github.com/edu2105/imnot/commit/8fad8a7dbc9254a52f84aed78c1a2a28690633f1))

### Documentation

- Remove real company names and improve paginated examples ([2728d4e](https://github.com/edu2105/imnot/commit/2728d4ed67a386a01cbd9c3ccae74c62e28f4570))

### Fixed

- Bump pinned pypa/gh-action-pypi-publish to v1.14.2 ([d3aa8c7](https://github.com/edu2105/imnot/commit/d3aa8c7efa413e32227570a6bc04bf4a07c16711))
- Warn when editing rate_limit on an already-registered fetch endpoint ([d4c3ad5](https://github.com/edu2105/imnot/commit/d4c3ad5bced06e1e4befccf1eaf454c412fd6d83))
- Tooltip overflow on right-edge fields; unblock CI on setuptools CVE ([bdb72aa](https://github.com/edu2105/imnot/commit/bdb72aa9e168403ab2323bba8fa70d7dc4f0ece3))
- Guard Semaphore against zero and remove redundant rate guard ([5c41ab3](https://github.com/edu2105/imnot/commit/5c41ab335502bc8c6b0fd09cfc33713451376176))
- Enforce rate/volume ceiling and audit log on run start ([a840f4f](https://github.com/edu2105/imnot/commit/a840f4f61024ff2fe746998381e68bd5cedd912e))
- Suppress bandit B104 false positive on host comparison ([45ee03e](https://github.com/edu2105/imnot/commit/45ee03e85d472f0698ee478a4294c7388e5b4b24))
- OWASP quick wins — httpx timeout, security headers, admin key warning, symlink guard (fix #57) ([686f643](https://github.com/edu2105/imnot/commit/686f643f4ec3c6daf85b395b5dbe670d1d012ae9))
- Remove unused variable and assert script exit code in openapi test ([cb8c227](https://github.com/edu2105/imnot/commit/cb8c2275dea09c97159f02b47ead9452c07f5034))
- Hot-swap pagination config on edit without restart ([0a424de](https://github.com/edu2105/imnot/commit/0a424de5f5d2e3ae2a2864cd6758ec55cd885444))
- Pre-fill edit mode for callback/paginated; reset after save ([5de188d](https://github.com/edu2105/imnot/commit/5de188ddca069695265f8af99496c4e3fe79f94a))
- Default log_dir to logs/ and archived to logs/archived/ ([fb489d9](https://github.com/edu2105/imnot/commit/fb489d9220f60f9f9b08870b3aae158ba9f78a3b))

### Maintenance

- Add uv.lock and pip-audit CVE scan to CI (fix #59) ([665ef62](https://github.com/edu2105/imnot/commit/665ef62b87ba9e033544258d010644e88d1374cb))
- Update GitHub Actions to Node 24-compatible SHAs (fix #10) ([52ab408](https://github.com/edu2105/imnot/commit/52ab40841e16986cf04b78a55479c7b25eac3b8e))

## [1.3.0] - 2026-05-11

### Added

- Add Load Test tab and /imnot/admin/stress/... endpoints ([ec689a2](https://github.com/edu2105/imnot/commit/ec689a2b233d56f717e99dfc5b8549d8260a9a10))

### Documentation

- Add load-test.md and link from README ([6344676](https://github.com/edu2105/imnot/commit/63446765c2869464e7a23fc7caf3ccb27c623337))

### Fixed

- Allow POST/PUT/PATCH selection for callback pattern endpoints ([dfb6d1f](https://github.com/edu2105/imnot/commit/dfb6d1fa357e9b983230180586151f81cdf7e93f))
- Add brand top border to Load Test form panel ([bbeedb1](https://github.com/edu2105/imnot/commit/bbeedb1002b77c5d30c95db5fae68d6c9ff0c120))
- Template card top accent + security warning in docs ([5019092](https://github.com/edu2105/imnot/commit/501909278be27b7cae0ef45e5a15bc417bf1d5c7))
- Add divider above templates, use palette red for delete buttons ([9f866e2](https://github.com/edu2105/imnot/commit/9f866e25f6e84790dbf79c6d7cf2cc5737e490c3))
- UX polish — templates at top, inline name dialog, delete run history ([4138c01](https://github.com/edu2105/imnot/commit/4138c01ab3018a246f497894b5ab61b2819890dc))

### Maintenance

- Inline CSS after make ui ([5074c95](https://github.com/edu2105/imnot/commit/5074c956adbcdf381377311d97c66e4684a94d86))

## [1.2.0] - 2026-05-10

### Added

- Sticky builder footer — Cancel/Save always visible while scrolling ([13a1e4b](https://github.com/edu2105/imnot/commit/13a1e4b7520c5a94fd13633d8cb0994d7184abbe))
- Builder polish, partner delete, and static hot-swap fix ([7406b4f](https://github.com/edu2105/imnot/commit/7406b4f0385f5f0979fcc126747aa663dfd17526))
- Partner Builder tab — form-driven partner create and edit ([e58f5c6](https://github.com/edu2105/imnot/commit/e58f5c66b5401918536af852e5c59b4dd14dece7))

### Documentation

- Slim README to marketing focus; extract reference into docs/ ([4416fb9](https://github.com/edu2105/imnot/commit/4416fb90b37acee4709d212b5b8b2a30112230dd))

### Fixed

- Revert bundled examples to E2E-compatible versions ([69f1dc3](https://github.com/edu2105/imnot/commit/69f1dc31f5a7426766052a60000a45d67203fbcb))

### Maintenance

- Merge main (PR55 README restructure) into feat/admin-ui-partner-builder ([5555a29](https://github.com/edu2105/imnot/commit/5555a292b54e38d44cb20efe6b0b4633b487ac49))
- Sync bundled examples with current working partners ([1f8f4cd](https://github.com/edu2105/imnot/commit/1f8f4cdee4d535748cec5048e5ddc40898c76977))

## [1.1.0] - 2026-05-08

### Added

- Session-aware endpoint testing and session management ([b1a4f14](https://github.com/edu2105/imnot/commit/b1a4f14a5399018d745bb2f7ae4b47da193a0f9e))

### Fixed

- Red Delete button and table accent stripe; cover last_used migration ([e470983](https://github.com/edu2105/imnot/commit/e470983ff1a45456c6a92d3b5f69165c121fbcf8))
- Restore session ID label hint and add clipboard copy in sessions table ([d644407](https://github.com/edu2105/imnot/commit/d644407e4b93fb56e3f82d14ca1c7683bb53516f))
- Split upload button into Upload Global and Upload New Session ([dc7a6c1](https://github.com/edu2105/imnot/commit/dc7a6c1a971cc36bbca6647a9c179a35b876f7e7))

## [1.0.2] - 2026-05-07

### Fixed

- Remove auto-loaded payload preview from Payload Manager ([80b5a81](https://github.com/edu2105/imnot/commit/80b5a81b4d016077a1b6259b299f6712ee4c9b51))

## [1.0.1] - 2026-04-25

### Fixed

- Allow browser access to admin UI when IMNOT_ADMIN_KEY is set ([c77c52d](https://github.com/edu2105/imnot/commit/c77c52d81122e3aef0c6bc920043e2a8f3a0cbd6))

## [1.0.0] - 2026-04-25

### Added

- Datapoint accordion panel — payload manager + endpoint tester ([c29e8c6](https://github.com/edu2105/imnot/commit/c29e8c63e25bd3512565cf05ce8187981423657a))
- Replace single-scroll layout with tabbed sub-nav ([c2470b2](https://github.com/edu2105/imnot/commit/c2470b21fdfa7111c5971fe2efe2770159285372))
- Show pattern on partner card datapoint tags ([7817115](https://github.com/edu2105/imnot/commit/781711581c19d8a2cd6c42d45597ca6eea5bc810))
- Dark mode default, toast notifications ([138a132](https://github.com/edu2105/imnot/commit/138a1328dfdd49b26152e2d5dc142ea2f24d0c4d))
- Add admin web UI served at /imnot/admin/ui ([a9929e8](https://github.com/edu2105/imnot/commit/a9929e85f6447079036c538987b975b8a7cffe37))

### Changed

- Update example partners — bookingco reservation/static, staylink report/polling ([b1dcb16](https://github.com/edu2105/imnot/commit/b1dcb16998721dafd1bc8987462d8eafae3cc315))
- Compact payload inspector to fit viewport without scrolling ([6c11cd5](https://github.com/edu2105/imnot/commit/6c11cd5482e85532f78941bcc9a40b3c71d8becd))
- UI style tweaks — token values and header font sizes ([fbaff40](https://github.com/edu2105/imnot/commit/fbaff40269ec5915ba64cdddf0763a717cecc904))
- Replace Tailwind build with plain CSS split across css/ files ([6f2d6b5](https://github.com/edu2105/imnot/commit/6f2d6b59f825f9c666ba4b65cdfb48e2d7055676))

### Documentation

- Update README for admin UI — config section, endpoint description, limitations ([2448a9b](https://github.com/edu2105/imnot/commit/2448a9bb9f0d5c302f6362816df9f426cd8524c7))

### Fixed

- Resolve log dir via data/ subdir in Docker deployments ([04e7236](https://github.com/edu2105/imnot/commit/04e7236329c395d1682d6e380c8efbf03c45b8bc))
- Remove npm ci from docker-smoke CI step (Tailwind removed) ([0784427](https://github.com/edu2105/imnot/commit/0784427cbaf3f6c713388fff6730507c6f113b64))
- Accordion panel — upload button onclick, GET body visibility ([1400706](https://github.com/edu2105/imnot/commit/1400706ae8980a74ce813d58823afd7bfaa410b8))

### Maintenance

- Merge main into feat/admin-ui — resolve test_cli.py conflict ([3db416d](https://github.com/edu2105/imnot/commit/3db416d5c9ec6bbae4614ed89fc8abd9ae5e482c))
- Add PyPI version badge to README ([2a656c4](https://github.com/edu2105/imnot/commit/2a656c49307e052153bbc899052923962d12b467))

## [0.6.0] - 2026-04-22

### Added

- Rename async→polling and push→callback patterns ([d6fbd2e](https://github.com/edu2105/imnot/commit/d6fbd2e023e1de428616e05d45286ee66e1c5ee6))
- Register trailing-slash alias for all consumer routes ([5d9477e](https://github.com/edu2105/imnot/commit/5d9477ef70a0e125070beaca226404385191d2dc))

## [0.5.2] - 2026-04-21

### Fixed

- Write imnot.toml and logs to db_path.parent, not CWD ([6552d05](https://github.com/edu2105/imnot/commit/6552d05c4f4d906eb721a64a891a1418327649ca))

## [0.5.1] - 2026-04-21

### Fixed

- Resolve log dir relative to db_path.parent, not CWD ([b04f3c2](https://github.com/edu2105/imnot/commit/b04f3c23d86c1f587ace729acda2db0940a71608))

## [0.5.0] - 2026-04-21

### Added

- Add paginated pattern with offset/limit slicing and configurable default ([161d37b](https://github.com/edu2105/imnot/commit/161d37bec09fc0995abaa376bd53b68ba8a6cb65))
- Wire configure_logging into all CLI subcommands ([85fca7d](https://github.com/edu2105/imnot/commit/85fca7d2e67e0d6fba0b57d6f160a6c76f6f65c0))
- Structured logging, imnot.toml config, zero-partners start ([8e344a3](https://github.com/edu2105/imnot/commit/8e344a3f586cd51d136debec0ecf67596f45b75a))

### Fixed

- Strip trailing slashes from endpoint paths at load time ([6878537](https://github.com/edu2105/imnot/commit/687853787bfa305afb9008ffbf40d367b3e864b8))
- Ruff formatting and add missing patch coverage for paginated + server ([af340b5](https://github.com/edu2105/imnot/commit/af340b5074748ad08e1acabf853cf11c74456737))

### Maintenance

- Fix ruff lint errors in new files ([488c3a1](https://github.com/edu2105/imnot/commit/488c3a126485ebf042f60a1cdc7dc87c48b2a84b))
- Add CODECOV_TOKEN to coverage upload step ([62ad514](https://github.com/edu2105/imnot/commit/62ad514677590df6912198d2a5336153a129d668))
- Add ruff linting and pytest-cov coverage reporting ([7fd9a91](https://github.com/edu2105/imnot/commit/7fd9a91e4b5cad3720e00f2338107bac3a000eec))
- Improve git-cliff config for clean, readable release notes ([09d20eb](https://github.com/edu2105/imnot/commit/09d20ebb56ad06729581936eae878c3456af7ab8))

## [0.4.5] - 2026-04-19

### Added

- Add E2E QA suite and fix reload partners list bug ([1e7be33](https://github.com/edu2105/imnot/commit/1e7be33b488b2c8ee1e3a70ff888671a520e8e8e))
- Add imnot stop command ([fbcf0eb](https://github.com/edu2105/imnot/commit/fbcf0eb182e798c4c1d063c995c5de68b9f7e152))

### Fixed

- Export CALLBACK_PORT and CALLBACK_FILE to callback server subprocess ([331a5b5](https://github.com/edu2105/imnot/commit/331a5b5a88b7e366f8b59ec61f687a316b815b8b))

### Security

- Harden partner name validation, admin auth, CI supply chain, and Docker ([66d721b](https://github.com/edu2105/imnot/commit/66d721b2da165ac526738e67a168c04e6776f521))

## [0.4.4] - 2026-04-18

### Added

- Auto-discover imnot.db by walking up from CWD ([e2467e6](https://github.com/edu2105/imnot/commit/e2467e6b1ef5dc53ee3f9173fe7350e1e46764c3))
- Add imnot --version flag ([22e656a](https://github.com/edu2105/imnot/commit/22e656a160bcba3f3b058cba9bb0609a1f5ac2bd))

## [0.4.3] - 2026-04-16

### Added

- Add imnot init command for project scaffolding ([f677ebc](https://github.com/edu2105/imnot/commit/f677ebcafee2bd34d796df1882e7cd1eb5260064))

### Fixed

- Add environment: production to publish-pypi job for OIDC trusted publishing ([550ec86](https://github.com/edu2105/imnot/commit/550ec86e279bf8d9292b911197c4799e648ab235))

## [0.4.2] - 2026-04-16

### Documentation

- Recommend pipx in Quick Start, clarify partner concept, fix start help text ([5b2cb17](https://github.com/edu2105/imnot/commit/5b2cb17e5e4703b87154d043e437b382c1354332))
- Update Quick Start to use pip install from PyPI ([e5956fa](https://github.com/edu2105/imnot/commit/e5956fab8708781cd9358f61ee08d3b36368ed97))
- Add AI-assisted contributions policy to CONTRIBUTING.md ([cd03c37](https://github.com/edu2105/imnot/commit/cd03c37e21b2f4d3bb6e460952f65a86d47212e4))

### Fixed

- Add Python 3.13 to the CI test matrix ([1ec8ad0](https://github.com/edu2105/imnot/commit/1ec8ad00a71ac74ab23444be7796783aa3d87fa5))

## [0.4.1] - 2026-04-15

### Added

- Add nametag SVG logo and update README header ([c94e495](https://github.com/edu2105/imnot/commit/c94e4954381095b1c4d7d4b92b6eee586b9c7d27))

### Documentation

- Update test count in CONTRIBUTING.md to 228 ([12b1ebd](https://github.com/edu2105/imnot/commit/12b1ebd0fa2daf2511d81432208d3288c51c02c6))
- Replace partner API jargon with external API + tighten AI prompts ([799bf2c](https://github.com/edu2105/imnot/commit/799bf2c3bf30861448be12a95e72dd815bd1377b))
- Restructure README above the fold + add AI-ready section ([5f0f44c](https://github.com/edu2105/imnot/commit/5f0f44c60fac4fc102c666e6d9fae50d7bcdfcab))
- Rewrite Why imnot? section for clarity and broader positioning ([75002f7](https://github.com/edu2105/imnot/commit/75002f72920979734d83d0bf273ae9a21cdc64b7))

### Fixed

- Restore "Hello, my name is" header text in nametag logo ([64f0d57](https://github.com/edu2105/imnot/commit/64f0d572643ebae244a52c7de3d6cda17aad40ba))

### Maintenance

- Add authors and project URLs to pyproject.toml ([fcacedf](https://github.com/edu2105/imnot/commit/fcacedfec8b8fe5e306d0b8e2973dcad33aeff60))

## [0.4.0] - 2026-04-14

### Added

- Add GET /healthz for container health probes (#6) ([e0ab4d8](https://github.com/edu2105/imnot/commit/e0ab4d8bbb0fc4b3d4ecff5dc071994e3edd91a3))

## [0.3.0] - 2026-04-14

### Added

- Rename project from mirage to imnot ([29c72c2](https://github.com/edu2105/imnot/commit/29c72c20d4a1e6df2ea4f5c7626e34960b44b518))

### Fixed

- Finish rename — update remaining Mirage product name references ([d4d0ed1](https://github.com/edu2105/imnot/commit/d4d0ed1da4da1b30f71be973cbacdeb89d99840b))

## [0.2.0] - 2026-04-14

### Added

- Add POST /mirage/admin/partners for HTTP partner registration ([908ac14](https://github.com/edu2105/imnot/commit/908ac1437d5057ef16bb10018f21fdc915ec4f45))

## [0.1.1] - 2026-04-13

### Added

- Add /mirage/docs endpoints serving README files as plain text ([c7cc6c8](https://github.com/edu2105/imnot/commit/c7cc6c8918265f7b5242a34e6fd6e8d17cec822c))

## [0.1.0] - 2026-04-13

### Added

- Add --partner filter to mirage export postman ([4d95707](https://github.com/edu2105/imnot/commit/4d957075ebf8e1cdc265cdda76933a85a18c8fac))
- Add Postman collection export ([1e09785](https://github.com/edu2105/imnot/commit/1e09785e89fae49bc1057f5c399bf4f751c3f5c5))
- Implement push pattern (webhooks) ([064a5c5](https://github.com/edu2105/imnot/commit/064a5c51ae4d1c3bf395b1edc3aa0660e5707112))
- Add mirage generate command ([02f4fe9](https://github.com/edu2105/imnot/commit/02f4fe9595205f8dadba10e3efe484bcc81f4734))
- Migrate staylink partner from poll to async pattern ([7e0cd70](https://github.com/edu2105/imnot/commit/7e0cd70c3cbb57918737d70a3e62e9125ae203d3))
- Add async pattern dispatch to router ([9fd50a8](https://github.com/edu2105/imnot/commit/9fd50a8abaa0b12a58d6c435aa5034d28f8a31b9))
- Add async to supported YAML patterns, remove poll ([1a188d2](https://github.com/edu2105/imnot/commit/1a188d28ffd262f0c0f8aa5d0fbf0099fa496990))
- Complete async pattern with static and fetch handlers ([808d506](https://github.com/edu2105/imnot/commit/808d506e15d3cc372b9fea5fec7071d21d888f32))
- Add async pattern submit handler (header and body ID delivery) ([9375172](https://github.com/edu2105/imnot/commit/9375172640a079d0aa41736e31835c8849d54f83))
- Add Docker support ([353b0f9](https://github.com/edu2105/imnot/commit/353b0f97eb74a45b8a89ebf1ba6113b92d05fd7c))
- Add SVG logo with reflection shimmer effect ([f5f1846](https://github.com/edu2105/imnot/commit/f5f1846854fd3c21cd9111a92a9d9b700329639c))
- Static/fetch patterns, a first example partner, expanded CLI, and CI ([ccedb56](https://github.com/edu2105/imnot/commit/ccedb5653ae41c2e7a509025ad5fd0510eda2cc6))
- Admin GET endpoints to inspect stored payloads ([4c018c4](https://github.com/edu2105/imnot/commit/4c018c40ca8d5348b9a2aae63959aea01b0cb58d))
- App factory, CLI, and smoke test — POC complete ([dffa5d9](https://github.com/edu2105/imnot/commit/dffa5d99aa2995ee9302363875aafd6f27c0861b))
- Router, pattern handlers, and session store ([4837b26](https://github.com/edu2105/imnot/commit/4837b26b75ba6766e433fe3cee9d5af1a61efd13))
- Project scaffold, loader, session store, and pattern handlers ([f55f36a](https://github.com/edu2105/imnot/commit/f55f36acea314f63cca67e5ef3fba625b5961fef))

### Changed

- Rename poll_requests table and methods to async_requests ([054c7d5](https://github.com/edu2105/imnot/commit/054c7d57a8f3978d62a62eb20b4c39e07827ae8a))

### Documentation

- Replace provider-specific cloud section with agnostic deployment notes ([303460e](https://github.com/edu2105/imnot/commit/303460e9853c6057cf5d5d8e1feda52484433ac1))
- Document --partner filter for mirage export postman ([c1f63cd](https://github.com/edu2105/imnot/commit/c1f63cdcb77744298221f5331a64553e7fc2ea68))
- Add going-public design doc and workstream plan ([4932dd9](https://github.com/edu2105/imnot/commit/4932dd9b641e722bf579323abe14b2ed1b1eab80))
- Add end-to-end example to mirage generate design doc ([de47b8d](https://github.com/edu2105/imnot/commit/de47b8d255b802ec10e91413ba417c17062c03c3))
- Add design doc for mirage generate command ([210d1b8](https://github.com/edu2105/imnot/commit/210d1b808f4e259b5b632624562c020ac4d98504))
- Make local install the primary quick start, demote Docker ([8b80cb9](https://github.com/edu2105/imnot/commit/8b80cb9f64b83e740b829cd5ae1052dd44a55666))
- Fix Docker quick start to show mirage routes via exec ([38efb88](https://github.com/edu2105/imnot/commit/38efb88f7515e522a6e50467248e8c3fe71df43c))
- Update README and partners guide to replace poll with async pattern ([84ee268](https://github.com/edu2105/imnot/commit/84ee268b75a9902facd2bc19f3f6442ae2c53cef))
- Fix stale poll comment in staylink partner.yaml ([36da756](https://github.com/edu2105/imnot/commit/36da756f95889dd1d74bfb86b8423a3b76b27de5))
- Add async pattern implementation plan ([c6d4182](https://github.com/edu2105/imnot/commit/c6d41821d350c9aef810b54599e207f553db7a06))
- Add design spec for async pattern (replaces poll) ([0b199cd](https://github.com/edu2105/imnot/commit/0b199cd53b5b61de7e663118914e02e4077177ad))
- Expand README with Why Mirage, sequence diagram, Quick Start, Deploy, Limitations, Contributing ([1368803](https://github.com/edu2105/imnot/commit/136880318d56754550da03e4fe30ec092ad5c545))
- Document admin endpoint auth and Docker network exposure ([73c94b9](https://github.com/edu2105/imnot/commit/73c94b9dcf0f3ba855da597419cfba635b206db5))
- Use PNG logo, clean up stale references in README ([0a3a950](https://github.com/edu2105/imnot/commit/0a3a950cc6d22e39e6f8553440e88aee724886ce))
- Add partner YAML authoring guide ([90d09db](https://github.com/edu2105/imnot/commit/90d09dbe70706b106b6e51636f314601a734f436))

### Fixed

- Detect and reject cross-partner route collisions at startup ([5de4d47](https://github.com/edu2105/imnot/commit/5de4d47eeb5766e5bc0c3ce7bb56c00f584c7645))
- Partners dir discovery, remove admin routes for oauth/static, add hot reload ([8cf8c91](https://github.com/edu2105/imnot/commit/8cf8c914b3762f84ab16e4941e52e5a625c42b32))
- Include partner in static handler __name__ to prevent OpenAPI operationId collisions ([469b665](https://github.com/edu2105/imnot/commit/469b665c01902540eb1e942fd0da9a3e7d19d17d))
- Async stubs return callables and validate id delivery config ([849d59a](https://github.com/edu2105/imnot/commit/849d59ad13fbf09c9441fbe2290847bbaebfcd05))
- Update poll.py callers and harden migration guard after store rename ([b7b4ce4](https://github.com/edu2105/imnot/commit/b7b4ce4f51bf63be7d08b49c7a46d62e3227f763))
- Copy README.md before pip install and use non-editable install ([98beead](https://github.com/edu2105/imnot/commit/98beead61ee9b6985dbf7151a289c51190e9db1d))
- Return 400 on malformed JSON in admin payload endpoints ([259bdc0](https://github.com/edu2105/imnot/commit/259bdc07bc403df200bac7f0a67f2db24bb68b15))
- Smoke test counter arithmetic and global payload fallback assertion ([01f29ac](https://github.com/edu2105/imnot/commit/01f29ac6890788ebe809d7adc2f1e2e4517e4588))

### Maintenance

- Update README and gitignore for release tooling ([9ed9129](https://github.com/edu2105/imnot/commit/9ed912980614a8afc2202ff7f4161f439d9fb479))
- Add CHANGELOG, cliff config, and ghcr.io publish workflow ([6ff49c5](https://github.com/edu2105/imnot/commit/6ff49c5122c7f1c83bad345c95673c534d3d1928))
- Remove provider-specific references from SECURITY.md scope ([ef8d034](https://github.com/edu2105/imnot/commit/ef8d034dc9142934939bfc190524535519f97a3f))
- Fix copyright year and broaden SECURITY.md deployment scope ([e496ae1](https://github.com/edu2105/imnot/commit/e496ae1841b74913ede94c5aa56c047e476de1e4))
- Add CODE_OF_CONDUCT, PR template, and issue templates ([cd77e07](https://github.com/edu2105/imnot/commit/cd77e0792c23be1a567a2af9e859505aaeb9f252))
- Add LICENSE, SECURITY.md, and CONTRIBUTING.md ([2d512c8](https://github.com/edu2105/imnot/commit/2d512c8f5d7114bbae845471e6acb341a9b7dd69))
- Suppress bandit false positives and add bandit to CI ([7d88cdf](https://github.com/edu2105/imnot/commit/7d88cdf664f63bbebd69a927f97eaa4453b21cf1))
- Remove apaleo partner (was testing only) ([7b19f4d](https://github.com/edu2105/imnot/commit/7b19f4d66a46c1ef8040afefff5d4327e415b374))
- Add apaleo example partner (oauth + fetch + static) ([04b9169](https://github.com/edu2105/imnot/commit/04b916939b92d74b2f21555b20cf7140b74d56f5))
- Remove real partner names from README ([6e374a5](https://github.com/edu2105/imnot/commit/6e374a5b4cfafd891cb559e57d83281bf5919de3))
- Remove superpowers plugin output and ignore it ([84b79fd](https://github.com/edu2105/imnot/commit/84b79fdcb5af67a6f74a0655bf219f736bac92cc))
- Remove poll pattern (replaced by async) ([331c610](https://github.com/edu2105/imnot/commit/331c6104df6ec6fe05e0252798d7402b8f6dce11))
- Replace a real partner name with the fictional staylink example partner ([7adba19](https://github.com/edu2105/imnot/commit/7adba19ce3e716b8f037caa0c87aa48c07c44efc))
- Replace a real partner name with the fictional bookingco example partner ([d190fa6](https://github.com/edu2105/imnot/commit/d190fa6c14e1ab01345dcc36e320e8bcf641d278))
- Tighten .gitignore ([3a19fff](https://github.com/edu2105/imnot/commit/3a19fff45a1151e9e0504f05829f1f856247677c))
- Exclude CLAUDE.md and PLAN.md from version control ([cdd65c0](https://github.com/edu2105/imnot/commit/cdd65c06a22b9425ea717f6a4f66282e5b1d0844))

### Security

- Restrict admin endpoint exposure and add optional auth ([ade5942](https://github.com/edu2105/imnot/commit/ade59426b2d246033449a84c2a87c9597143af81))

