# Tesla Fleet Telemetry for Home Assistant

A custom Home Assistant integration that consumes Tesla's
[Fleet Telemetry](https://developer.tesla.com/docs/fleet-api/fleet-telemetry)
push stream — an mTLS WebSocket carrying Protobuf-in-FlatBuffers frames — and
surfaces the vehicle's live state as Home Assistant entities.

Unlike a polled integration, the vehicle *pushes* updates: location and speed
arrive every few seconds while the car is awake, and discrete events (doors,
locks, charging state) arrive the moment they change.

> **This is an advanced integration.** Tesla delivers Fleet Telemetry only to
> a publicly reachable endpoint that terminates mutual TLS. You must run a
> reverse proxy (nginx is assumed throughout this document) and hold a Tesla
> developer *partner* account. If you only want polled climate/charging/door
> data with no infrastructure to manage, use the official
> [`tesla_fleet`](https://www.home-assistant.io/integrations/tesla_fleet/)
> integration instead.

This integration **complements** `tesla_fleet`: run both side by side and the
telemetry entities give you a real-time mirror of the polled ones. It is
read-only apart from one opt-in command, `tesla_telemetry.navigate`, which
sends a destination to the car's navigation and is off until you enable it
(see [Services](#services)).

## Entities

One Home Assistant **device per vehicle**, carrying 48 entities by default.
Add the integration once per VIN to track multiple cars. Each signal you add
from the catalog adds one more sensor (see [Choosing signals](#choosing-signals)).

| Platform | Count | Examples |
| --- | --- | --- |
| `device_tracker` | 2 | Location, Route (active nav destination) |
| `sensor` | 33 | Speed, State of charge, Charging state, Inside temperature, Motor stator temperatures, Signals received |
| `binary_sensor` | 15 | Doors ×6, Windows ×4, Lock, Charge port door, Charge cable, Charging, User present |

<details>
<summary>Full entity list</summary>

**Device trackers**: Location (with a `heading` attribute), Route

**Sensors**
* *Driving & navigation*: Speed, Heading, Gear, Distance to arrival,
  Time to arrival, Self-driving distance
* *Battery & range*: Battery level, State of charge, Battery range,
  Rated range
* *Charging*: Charging state, AC charging power, DC charging power,
  AC charge energy added, DC charge energy added, Fast charger type,
  Charging cable, Charge limit, Time to full charge, Charger voltage\*,
  Charger current\*
* *Climate*: Inside temperature, Outside temperature
* *Software update*: Software version, Software update download,
  Software update install
* *Powertrain & thermal*: Front motor stator temperature, Rear motor stator
  temperature, Battery temperature (max), Battery temperature (min),
  Battery temperature (avg, calculated)
* *Diagnostic*: Signals received, Estimated signal cost

**Binary sensors**: Front/rear driver/passenger doors, Frunk, Trunk,
Front/rear driver/passenger windows, Lock, Charge port door, Charge cable,
Charging, User present

*Self-driving distance* is the car's FSD odometer (`SelfDrivingMilesSinceReset`).
Tesla streams no "FSD engaged" signal, so this counter rising while the car
moves is the way to tell FSD is driving. Tesla only streams it in whole-mile
steps (a required `minimum_delta` of 1), so it moves once per FSD mile. It
stays unknown on cars without FSD.

\* Off by default: these stay unavailable until you give `ChargerVoltage` /
`ChargeAmps` an interval under *Charging* in the options (see
[Choosing signals](#choosing-signals)). Both jitter for the whole of an AC
charge, so each costs about one signal per interval while charging.

Rear-wheel-drive cars only report the rear drive unit, so *Front motor stator
temperature* stays unknown on them.

</details>

Entity IDs follow the vehicle's name, e.g. `sensor.<vehicle>_speed`,
`device_tracker.<vehicle>_location`.

## How it works

```
┌──────────┐  mTLS WSS   ┌────────┐  HTTP (X-Tesla-* headers)  ┌────────────────┐
│  Tesla   │ ──────────► │ nginx  │ ─────────────────────────► │ Home Assistant │
│ Vehicle  │             │ (mTLS  │                            │ /api/tesla_    │
│ (Hermes) │             │  term) │                            │ telemetry/ws   │
└──────────┘             └────────┘                            └────────────────┘
```

* **No sidecar service.** nginx terminates mTLS, then forwards the WebSocket
  upgrade to Home Assistant's own HTTP server. The integration registers a
  view at `/api/tesla_telemetry/ws`.
* **OAuth via `application_credentials`.** Home Assistant Core owns the Tesla
  OAuth token lifecycle. Each integration instance gets its own grant — no
  refresh-token contention with `tesla_fleet`.
* **`Tesla.SS256` JWT signing.** Tesla's `fleet_telemetry_config_jws` endpoint
  requires a JWT signed with RFC 8235 Schnorr over P-256. The signer is
  implemented in `crypto.py`.
* **FlatBuffers + Protobuf decoding.** Tesla wraps Protobuf payloads in a
  FlatBuffers envelope; the generated bindings are vendored under `proto/`.

## Requirements

* Home Assistant **2026.9** or later. The config and options forms use
  `probatio`, the validation engine Home Assistant Core switched to in 2026.9
  ([background](https://contributors.home-assistant.io/blog/2026/09/30/probatio-validation-engine/));
  older releases expect `voluptuous` schemas and cannot render these forms.
* A **Tesla developer account** with a registered *partner application*
  ([developer.tesla.com](https://developer.tesla.com/)). North America and
  Europe are supported — pick the region at the start of the config flow.
  (China is excluded, as in HA core's tesla_fleet: separate infrastructure,
  untested.)
* An **EC P-256 (secp256r1) partner key pair**, with the public key hosted at
  `https://<partner-domain>/.well-known/appspecific/com.tesla.3p.public-key.pem`.
* A **publicly reachable reverse proxy** (nginx assumed) that:
  * presents a valid TLS server certificate,
  * terminates mutual TLS, verifying the vehicle's client certificate against
    Tesla's fleet CA,
  * proxies the WebSocket upgrade to Home Assistant,
  * injects the `X-Tesla-Proxy-Secret` and `X-Tesla-Verified-Vin` headers.
* Python packages `protobuf` and `flatbuffers`, declared in `manifest.json`
  and installed automatically by Home Assistant (`cryptography` ships with
  Home Assistant itself).

## Setup

### 1. Tesla developer / partner application

1. Create an application at [developer.tesla.com](https://developer.tesla.com/).
   Note the **client ID** and **client secret**.
2. Add `https://my.home-assistant.io/redirect/oauth` to the application's
   **Allowed Redirect URIs** (Home Assistant's OAuth flow uses it).
3. Request the scopes `openid`, `offline_access`, `vehicle_device_data`, and
   `vehicle_location` (newer developer apps need `vehicle_location` for the
   location signals; without it `bootstrap` fails with a 403).
4. Generate the partner key pair and host its public half:
   ```sh
   openssl ecparam -genkey -name prime256v1 -noout -out partner.key
   openssl ec -in partner.key -pubout -out public-key.pem
   ```
   Publish `public-key.pem` at
   `https://<partner-domain>/.well-known/appspecific/com.tesla.3p.public-key.pem`.
   Keep `partner.key` — you paste it into Home Assistant later.

### 2. nginx reverse proxy

nginx terminates mutual TLS and forwards the WebSocket to Home Assistant.
Download Tesla's fleet CA (`config/files/prod_ca.crt` from
[`teslamotors/fleet-telemetry`](https://github.com/teslamotors/fleet-telemetry))
and use it as the client-certificate trust anchor.

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name tesla-telemetry.example.com;

    # Server certificate presented to the vehicle. Its chain must be
    # anchored in the CA bundle pushed as fleet_telemetry_config.ca — the
    # integration's default bundle covers Let's Encrypt and Sectigo/ZeroSSL.
    ssl_certificate     /etc/letsencrypt/live/tesla-telemetry.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/tesla-telemetry.example.com/privkey.pem;

    # Mutual TLS: require and verify the vehicle's client certificate
    # against Tesla's fleet CA.
    ssl_client_certificate /etc/nginx/tesla/prod_ca.crt;
    ssl_verify_client on;
    ssl_verify_depth 2;

    # The vehicle connects to the root path (Tesla's telemetry config carries
    # only a hostname and port), so proxy "/" to the integration's endpoint.
    location / {
        proxy_pass http://127.0.0.1/api/tesla_telemetry/ws;
        proxy_http_version 1.1;

        # WebSocket upgrade.
        proxy_set_header Upgrade    $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host       $host;

        # Trusted only because ssl_verify_client succeeded above.
        proxy_set_header X-Tesla-Proxy-Secret  "REPLACE-WITH-YOUR-PROXY-SECRET";
        proxy_set_header X-Tesla-Verified-Vin  $ssl_client_s_dn;

        # Telemetry streams are long-lived.
        proxy_read_timeout 1h;
        proxy_send_timeout 1h;
    }
}
```

The proxy secret is a shared string of at least 32 characters; the
integration generates a 64-character one for you in the config flow, and you
paste that same value into the `proxy_set_header` line above.

> **Keep the proxy secret secret.** `/api/tesla_telemetry/ws` is served by
> Home Assistant's own HTTP server, so it is reachable wherever Home Assistant
> is — not only through nginx — and Home Assistant does not ask for a login on
> it. The secret is what tells a real, mTLS-verified vehicle connection apart
> from anyone else claiming a VIN (VINs are not secret). Don't publish the
> nginx config, and if the secret leaks, delete and re-add the integration to
> get a new one. `proxy_set_header` replaces any `X-Tesla-*` header a client
> sends, so nginx itself can't be used to forge them.

### 3. Install the integration

The integration is in the HACS default store, so there is no custom repository
to add.

[![Open this repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=johnbr&repository=ha-tesla-fleet-telemetry&category=integration)

1. In HACS, search for **Tesla Fleet Telemetry** and download it (or use the
   button above).
2. Restart Home Assistant.

If your HACS doesn't list it yet (the default store can take a few hours to
refresh), add it as a custom repository instead: HACS → ⋯ → **Custom
repositories** → `https://github.com/johnbr/ha-tesla-fleet-telemetry`, type
*Integration*, then continue from step 1.

(Manual install: copy `custom_components/tesla_telemetry` into your Home
Assistant `config/custom_components/` directory and restart.)

### 4. Configure in Home Assistant

1. **Settings → Devices & Services → Application Credentials** — add the Tesla
   **client ID** and **client secret** from step 1.
2. **Settings → Devices & Services → Add Integration → Tesla Fleet Telemetry.**
3. Complete the Tesla OAuth login, then pick the **VIN** to track.
4. On the **endpoint** step, enter:
   * the public **hostname** and **port** nginx listens on,
   * the **partner domain** hosting your `.well-known` public key,
   * the **proxy secret** (used in the nginx config above),
   * the **partner private key** (`partner.key` contents from step 1).

### 5. Bootstrap and verify

1. Run the **`tesla_telemetry.bootstrap`** service once. It registers your
   partner domain with Tesla and pushes the initial telemetry configuration.
2. **Approve your key on the car.** A vehicle only accepts a telemetry config
   signed by a key it has paired, so open
   `https://tesla.com/_ak/<partner-domain>` on the phone signed in to the Tesla
   app and approve the prompt it opens. Until you do, Tesla still answers the
   push with success but lists the car as skipped:
   ```yaml
   telemetry_config:
     skipped_vehicles:
       missing_key:
         - <VIN>
   ```
   and the integration logs `Tesla accepted the telemetry config request but
   skipped vin=… (missing_key) — the vehicle will not stream`. Once the key is
   approved, run **`tesla_telemetry.resync_telemetry_config`** to push the
   config again — or wait: a push Tesla skipped is retried at every daily
   check until Tesla takes it.
3. Run **`tesla_telemetry.get_telemetry_config`** and confirm `synced: true`
   in the response. Tesla's `synced` flag can lag several minutes behind a
   successful push.
4. Wake the vehicle (open the Tesla app) and watch the nginx access log for
   the telemetry vhost — a `Hermes/...` user agent connecting is the sign the
   car has picked up the configuration. Entities begin updating shortly after.

## Choosing signals

The integration streams a curated default set of signals. To change it, open
**Settings → Devices & Services → Tesla Fleet Telemetry → Configure**. No
update or restart is needed, and saving re-pushes the config to the car.

* **Retune**: each signal's value is the minimum number of seconds between
  updates. Tesla sends a signal when it changes, and no more often than that.
* **Disable**: set a signal to `0`.
* **Enable an off-by-default signal**: `ChargerVoltage` and `ChargeAmps` sit
  under *Charging* at `0`. Give one an interval (for example `60`) to stream
  it into its *Charger voltage* / *Charger current* sensor.
* **Add**: under *Add signals from the full Tesla catalog*, pick any signal.
  It streams at 60 s, and its interval then appears under *Additional signals*.

Each added signal gets a **generic sensor** named after it, such as
`sensor.<vehicle>_sentry_mode`. Its state is decoded from what the car sends:
numbers become measurements that chart and feed long-term statistics, enums
become friendly text (`armed`), booleans become `on`/`off`, and composite
values (location, doors, …) become a summary with each field as an attribute.
The `value_type` attribute shows which kind arrived. Setting an added signal
back to `0` removes its sensor.

`RouteLine` is the exception. A route runs far past HA's 255-character state
limit, so its sensor's state is the text's length and the text itself is in a
`route_line` attribute the recorder skips. It's a base64 protobuf, not the plain
polyline Tesla documents: field 1 is a precision 6 polyline and repeated field 2
holds route lengths in km. Field 1 is absent once a route ends.

Generic sensors have no unit. To add one, use HA's customize:

```yaml
homeassistant:
  customize:
    sensor.my_car_odometer:
      unit_of_measurement: mi
      device_class: distance
```

Notes:

* **Billing**: every streamed datum counts toward Tesla's signal bill. Watch
  *Signals received* → `by_signal` after you add something.
* **Older and newer vehicles**: support differs by model year and firmware.
  Pre-2021 Model S/X may never report some catalog signals; their sensors
  stay `unknown`, and that costs nothing. If Tesla rejects the whole config
  for a vehicle (e.g. `unsupported_firmware`), a warning is logged. The car
  also reports a single field it can't stream (`unsupported_field`) as a
  warning. Some cars report a field that way while streaming it anyway: a
  2016 Model S does this for `RouteLine`. When the field has already
  arrived, the report is logged once at INFO and not as a warning.
* Signals are chosen per vehicle, so each car can stream a different set.

## Multiple vehicles

Add the integration again for each additional VIN. The endpoint settings
(hostname, proxy secret, partner key) are deployment-wide, so the endpoint
step is pre-filled from your first vehicle — just confirm it. Each VIN becomes
its own Home Assistant device with its own entities. Service calls take an
`entry_id` to select the vehicle when more than one is configured.

## Feeding TeslaMate

If you also run [TeslaMate](https://github.com/teslamate-org/teslamate), it can
take its live data from this integration instead of opening its own path to
Tesla. TeslaMate reads from `TESLA_WSS_HOST`, and this integration serves that
protocol at `/api/tesla_telemetry/streaming/`, so the car streams once and both
systems read it.

**Enable it first.** It is off by default: open **Settings → Devices &
Services → Tesla Fleet Telemetry → Configure → TeslaMate bridge** and turn it
on. Nothing is served, and no extra API call is made, while it is off. The
change takes effect when the entry reloads.

The reverse proxy is required, not optional: TeslaMate's only setting is the
host, and it cannot send a header of its own. The proxy is what adds the same
`X-Tesla-Proxy-Secret` the vehicle endpoint uses, so the TeslaMate hop carries
no credential and needs no second secret.

TeslaMate appends `/streaming/` to whatever host you give it, so the location
is exactly that path. Use a **complete `server` block on a LAN address**, not a
bare `location` in your public one — with the secret injected, anyone who can
reach it gets a live feed of the car's location:

```nginx
server {
    # A LAN address: this listener is not reachable from the internet even if
    # the host has a public interface.
    listen 192.168.1.10:8081;
    server_name teslamate-bridge.lan;

    # Belt and braces, in case the listen address above is ever widened.
    allow 192.168.0.0/16;
    allow 10.0.0.0/8;
    allow 172.16.0.0/12;
    deny all;

    location /streaming/ {
        proxy_pass http://127.0.0.1/api/tesla_telemetry/streaming/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade    $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header X-Tesla-Proxy-Secret "REPLACE-WITH-YOUR-PROXY-SECRET";
        proxy_read_timeout 1h;
    }
}
```

```
TESLA_WSS_HOST: ws://192.168.1.10:8081
```

`proxy_pass` omits the port because Home Assistant listens on **80** by
default — since 2026.8 on Home Assistant OS. Container and Core installs still
default to **8123**, so use `http://127.0.0.1:8123/...` there.

TeslaMate names the vehicle it wants by Tesla's numeric id, not the VIN, unless
`TESLA_WSS_USE_VIN` is set. The integration records that id when the bridge is
enabled, looking it up once if the entry predates it, so this line is only
needed if that lookup could not find it. It is harmless either way:

```
TESLA_WSS_USE_VIN: "true"
```

`ws://` is fine for a hop inside your network — the secret never travels over
it — but the telemetry itself, including location, does, so use
`wss://` if that hop leaves the LAN.

What to expect:

* **TeslaMate still polls.** `TESLA_WSS_HOST` only replaces the streaming
  source; TeslaMate keeps fetching `vehicle_data` for what the stream doesn't
  carry (lock, sentry, charge state, software update). With streaming on it
  polls every 15 s while driving instead of every 2.5 s, so this cuts its Fleet
  API usage substantially — it doesn't eliminate it.
* **Columns need signals.** TeslaMate asks for speed, odometer, state of
  charge, location, heading, power, gear and range. If one isn't in your
  vehicle's signal selection, that column stays empty. Most are streamed by
  default; `Odometer` is not, and adding it has a side effect — see below.
* **Elevation, and why it argues against streaming `Odometer`.** Fleet
  telemetry carries no elevation, so streamed positions have none. TeslaMate
  fills missing elevation from SRTM — but it first decides whether a drive
  came from a stream, and it recognises one by a position carrying an
  odometer without an ideal battery range, which is exactly what a streamed
  position looks like. So:

  - leave `Odometer` out and the drives look polled: TeslaMate backfills
    every position from SRTM, and elevation, ascent and descent all work;
  - add `Odometer` from the catalog under **Configure** and the drives are
    recognised as streamed: the backfill is skipped, and elevation stays
    empty for good.

  TeslaMate's own polling still records odometer on the positions it fetches,
  so the first option loses very little.
* **An HA restart drops TeslaMate's stream.** It backs off and reconnects, and
  keeps polling in the meantime.

## Services

All services except `navigate` are **admin-only**: they change what the car
streams (and so what Tesla bills), the CA it trusts, or expose the partner
setup.

| Service | Purpose |
| --- | --- |
| `tesla_telemetry.bootstrap` | One-time onboarding: register the partner domain and push the initial config. |
| `tesla_telemetry.resync_telemetry_config` | Re-push the config. Runs automatically (the config's `exp` is ~30 days); rarely needed by hand. |
| `tesla_telemetry.get_telemetry_config` | Fetch Tesla's current config for the VIN — check `synced`. |
| `tesla_telemetry.dump_public_key` | Emit the partner public key PEM, ready to host at `.well-known`. |
| `tesla_telemetry.set_interval_preset` | Switch streaming intervals between `default` and `high_rate` (~1 s location/speed/heading). |
| `tesla_telemetry.navigate` | Send a destination to the car's navigation: free text (`destination`) or `latitude`/`longitude`. Off until *Allow vehicle commands* is turned on in the options. |

`navigate` is the integration's only write to the vehicle, and it is **off
unless you turn it on**: *Settings → Devices & services → Tesla Fleet Telemetry
→ Configure → Vehicle commands → Allow vehicle commands*. Free text goes out as
Tesla's `navigation_request`, the same command as sharing a location from the
Tesla phone app, so the car looks the text up itself (`locale`, default
`en-US`, sets the language it reads it in); coordinates go out as
`navigation_gps_request`, with an optional `order` (0 = car decides, 1 =
replace the trip, 2 = next stop, 3 = last stop). It needs:

* the **`vehicle_cmds` scope** in the entry's token. Setup asks Tesla only for
  read access (`vehicle_device_data`); turning the option on checks the token
  and, if the scope is missing, starts a **re-authentication** (Settings →
  Devices & services shows it) that asks for `vehicle_cmds` too. Your Tesla
  developer app must be approved for vehicle commands. Tesla issues a token
  with every scope the account has granted that app, so an account that
  authorized the same app through HA's `tesla_fleet` may already have it and
  need no re-auth.
* a vehicle that accepts **unsigned Fleet API commands**, i.e. pre-2021
  Model S/X. Newer vehicles require Tesla's signed Vehicle Command Protocol,
  which this integration does not implement.
* an **awake** car. An asleep car answers 408.

```yaml
action: tesla_telemetry.navigate
data:
  destination: "1 Tesla Road, Austin, TX"
```

The telemetry configuration expires on Tesla's side after roughly 30 days. The
integration checks daily and re-pushes automatically once the config the car
reports expires within 7 days, so no manual upkeep is required. The expiry comes
from Tesla's own copy, so a last-sync stamp that no longer reflects reality (a
restored backup, a push from another instance) does not delay the renewal. The
check also runs once Home Assistant has started, because the daily interval
restarts its countdown on every restart. When Tesla reports no expiry — the
read fails, or the car reports no config at all, as it may once a config has
lapsed — the integration falls back to its own stamp and re-pushes when its
last push is more than 7 days old.

An entry that has never pushed a config itself — one re-added after the v1 → v2
migration, say — adopts the config the car already holds: if Tesla reports one
naming this entry's hostname, it is re-pushed and stamped rather than left to
expire. That is an inference from the hostname, so an entry you never
bootstrapped will still take over a config that already points at your
endpoint.

## Troubleshooting

* **Everything looks fine but no signals arrive.** Check the
  `bootstrap`/`resync_telemetry_config` response (run it from **Developer
  tools → Actions**) or the log for `missing_key`: the car hasn't paired your
  partner key. Approve it at `https://tesla.com/_ak/<partner-domain>` and
  re-run `resync_telemetry_config` — see step 2 of
  [Bootstrap and verify](#5-bootstrap-and-verify).
* **`synced: false` for a long time.** Tesla's flag lags reality. If the nginx
  access log shows a `Hermes/...` connection, the car has the config.
* **TLS handshake failures in the nginx error log.** The vehicle is rejecting
  nginx's server certificate. Make sure the certificate chain is anchored in
  the CA bundle pushed as `fleet_telemetry_config.ca` — pass a `ca_pem`
  override to `bootstrap`/`resync_telemetry_config` if you use a CA outside
  the default bundle.
* **nginx connects but no entities update.** Check the `X-Tesla-Proxy-Secret`
  header in the nginx config matches the proxy secret stored in the config
  entry, and that `X-Tesla-Verified-Vin` carries the certificate subject.
* Enable debug logging with:
  ```yaml
  logger:
    logs:
      custom_components.tesla_telemetry: debug
  ```

## License

[MIT](LICENSE).

## Disclaimer

This integration is not affiliated with, endorsed by, or sponsored by Tesla,
Inc. "Tesla" is a trademark of Tesla, Inc.
