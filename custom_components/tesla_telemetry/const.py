"""Constants for the tesla_telemetry integration."""
from __future__ import annotations

import base64
import binascii
import hmac
import json

DOMAIN = "tesla_telemetry"

# Telemetry signal names — must match enum names in
# teslamotors/fleet-telemetry protos/vehicle_data.proto.
# ----- Driving / nav -----
SIGNAL_LOCATION = "Location"
SIGNAL_GPS_STATE = "GpsState"
SIGNAL_VEHICLE_SPEED = "VehicleSpeed"
SIGNAL_ODOMETER = "Odometer"
SIGNAL_GEAR = "Gear"
SIGNAL_GPS_HEADING = "GpsHeading"
SIGNAL_DESTINATION_NAME = "DestinationName"
SIGNAL_DESTINATION_LOCATION = "DestinationLocation"
SIGNAL_MILES_TO_ARRIVAL = "MilesToArrival"
SIGNAL_MINUTES_TO_ARRIVAL = "MinutesToArrival"
SIGNAL_ROUTE_LINE = "RouteLine"
SIGNAL_SELF_DRIVING_MILES = "SelfDrivingMilesSinceReset"
# ----- Battery / range -----
SIGNAL_BATTERY_LEVEL = "BatteryLevel"
SIGNAL_SOC = "Soc"
SIGNAL_EST_BATTERY_RANGE = "EstBatteryRange"
SIGNAL_RATED_RANGE = "RatedRange"
# ----- Charging -----
SIGNAL_DETAILED_CHARGE_STATE = "DetailedChargeState"
SIGNAL_AC_CHARGING_POWER = "ACChargingPower"
SIGNAL_DC_CHARGING_POWER = "DCChargingPower"
SIGNAL_AC_CHARGING_ENERGY_IN = "ACChargingEnergyIn"
SIGNAL_DC_CHARGING_ENERGY_IN = "DCChargingEnergyIn"
SIGNAL_FAST_CHARGER_PRESENT = "FastChargerPresent"
SIGNAL_CHARGING_CABLE_TYPE = "ChargingCableType"
SIGNAL_CHARGE_LIMIT_SOC = "ChargeLimitSoc"
SIGNAL_TIME_TO_FULL_CHARGE = "TimeToFullCharge"
SIGNAL_CHARGE_PORT_DOOR_OPEN = "ChargePortDoorOpen"
SIGNAL_CHARGER_VOLTAGE = "ChargerVoltage"
SIGNAL_CHARGE_AMPS = "ChargeAmps"
# ----- Climate / cabin -----
SIGNAL_INSIDE_TEMP = "InsideTemp"
SIGNAL_OUTSIDE_TEMP = "OutsideTemp"
SIGNAL_HVAC_AC_ENABLED = "HvacACEnabled"
SIGNAL_HVAC_AUTO_MODE = "HvacAutoMode"
# ----- Body / security -----
SIGNAL_DOOR_STATE = "DoorState"
SIGNAL_WINDOW_FRONT_DRIVER = "FdWindow"
SIGNAL_WINDOW_FRONT_PASSENGER = "FpWindow"
SIGNAL_WINDOW_REAR_DRIVER = "RdWindow"
SIGNAL_WINDOW_REAR_PASSENGER = "RpWindow"
SIGNAL_LOCKED = "Locked"
SIGNAL_DRIVER_SEAT_OCCUPIED = "DriverSeatOccupied"
# ----- Software update -----
SIGNAL_SOFTWARE_UPDATE_VERSION = "SoftwareUpdateVersion"
SIGNAL_SOFTWARE_UPDATE_DOWNLOAD_PCT = "SoftwareUpdateDownloadPercentComplete"
SIGNAL_SOFTWARE_UPDATE_INSTALL_PCT = "SoftwareUpdateInstallationPercentComplete"
# ----- Powertrain / performance -----
# Drive-inverter signals are suffixed F (front) / R (rear). RWD cars only
# report the rear drive unit, so the front entities stay unavailable on them.
SIGNAL_MOTOR_STATOR_TEMP_FRONT = "DiStatorTempF"
SIGNAL_MOTOR_STATOR_TEMP_REAR = "DiStatorTempR"
# HV battery pack
SIGNAL_MODULE_TEMP_MAX = "ModuleTempMax"
SIGNAL_MODULE_TEMP_MIN = "ModuleTempMin"

# Per-field intervals sent in fleet_telemetry_config (seconds). Tesla emits a
# signal on change AND no more than once per the configured interval; it does
# NOT poll, so a high value is just a ceiling for high-churn signals — values
# that rarely change still arrive immediately when they do.
DEFAULT_INTERVALS_SECONDS: dict[str, int] = {
    # high-churn / driving — needs throttling
    SIGNAL_LOCATION: 5,
    SIGNAL_VEHICLE_SPEED: 5,
    SIGNAL_GEAR: 5,
    # compass heading (degrees, 0 = north) — turns the car's map marker.
    # Push-on-change, so it is silent while parked and costs at most one
    # signal per 5 s on the move, the same ceiling as Location's default.
    SIGNAL_GPS_HEADING: 5,
    # navigation — only meaningful while a route is active. The destination
    # itself changes only when a route is set or cleared (a handful of times
    # a trip), so 1 s costs nothing in signals and gets a newly set route —
    # including one sent by the `navigate` service — to HA at once. The
    # arrival countdowns tick all through a drive, so they stay throttled.
    SIGNAL_DESTINATION_NAME: 1,
    SIGNAL_DESTINATION_LOCATION: 1,
    SIGNAL_MILES_TO_ARRIVAL: 15,
    SIGNAL_MINUTES_TO_ARRIVAL: 15,
    # FSD odometer — Tesla streams no "FSD engaged" state, so a rise in this
    # counter while moving is the only way to see FSD driving. It moves only
    # while FSD is in control (silent on cars without FSD). Tesla requires a
    # minimum_delta of >= 1 mile (FIELD_MINIMUM_DELTAS), so it arrives once per
    # FSD mile; 10 s only bounds back-to-back miles.
    SIGNAL_SELF_DRIVING_MILES: 10,
    # charging — fluctuates while charging, idle otherwise.
    # DetailedChargeState is the exception: a discrete enum (Disconnected /
    # NoPower / Starting / Charging / Complete) that moves a handful of times
    # per session, so it belongs with the push-on-change group below at 1 s
    # rather than the throttled power/energy signals. Measured against the
    # by_signal counter, its nearest analogues cost 3-4 signals per session
    # (FastChargerPresent, ChargingCableType) — ~0.1% of stream volume.
    SIGNAL_DETAILED_CHARGE_STATE: 1,
    SIGNAL_AC_CHARGING_POWER: 10,
    SIGNAL_DC_CHARGING_POWER: 10,
    SIGNAL_AC_CHARGING_ENERGY_IN: 30,
    SIGNAL_DC_CHARGING_ENERGY_IN: 30,
    SIGNAL_FAST_CHARGER_PRESENT: 60,
    SIGNAL_CHARGING_CABLE_TYPE: 60,
    SIGNAL_TIME_TO_FULL_CHARGE: 30,
    SIGNAL_CHARGE_PORT_DOOR_OPEN: 5,
    # battery / range — drifts slowly, EXCEPT the displayed pack percentage
    # under fast DC charge, where it can step more than once per 30 s and the
    # old ceiling was the thing making the dashboard SOC look stale. Push-on-
    # change means the lower ceiling costs nothing while parked or driving: it
    # only binds when the value is genuinely moving that fast. Kept in step
    # with DCChargingPower above (also 10 s) so the power reading and the SOC
    # it is moving arrive on the same cadence.
    SIGNAL_BATTERY_LEVEL: 10,
    SIGNAL_SOC: 30,
    SIGNAL_EST_BATTERY_RANGE: 30,
    SIGNAL_RATED_RANGE: 60,
    # climate / cabin
    SIGNAL_INSIDE_TEMP: 30,
    SIGNAL_OUTSIDE_TEMP: 60,
    SIGNAL_HVAC_AC_ENABLED: 30,
    SIGNAL_HVAC_AUTO_MODE: 30,
    # body / security — discrete, push-on-change is what we want
    SIGNAL_DOOR_STATE: 1,
    SIGNAL_WINDOW_FRONT_DRIVER: 1,
    SIGNAL_WINDOW_FRONT_PASSENGER: 1,
    SIGNAL_WINDOW_REAR_DRIVER: 1,
    SIGNAL_WINDOW_REAR_PASSENGER: 1,
    SIGNAL_LOCKED: 1,
    SIGNAL_DRIVER_SEAT_OCCUPIED: 5,
    # user-set / discrete — push-on-change delivers instantly, so the ceiling
    # only bounds back-to-back changes; keep it low, there's no flood risk
    SIGNAL_CHARGE_LIMIT_SOC: 10,
    SIGNAL_SOFTWARE_UPDATE_VERSION: 3600,
    SIGNAL_SOFTWARE_UPDATE_DOWNLOAD_PCT: 60,
    SIGNAL_SOFTWARE_UPDATE_INSTALL_PCT: 60,
    # powertrain / performance — high-churn while driving, so use low ceilings
    # to keep them live without flooding (push-on-change still applies)
    SIGNAL_MOTOR_STATOR_TEMP_FRONT: 10,
    SIGNAL_MOTOR_STATOR_TEMP_REAR: 10,
    SIGNAL_MODULE_TEMP_MAX: 30,
    SIGNAL_MODULE_TEMP_MIN: 30,
}

# Curated signals that are OFF unless the user gives them an interval in the
# options flow. They sit in a SIGNAL_CATEGORIES section (so they're one number
# away from enabled, with a purpose-built entity) but are never pushed by
# default. Charger voltage and current were default-on until v0.4.0 and were
# dropped for churn: both jitter for the whole of an AC session, so each costs
# a signal per interval while charging — and the polled integration already
# reports them, just up to a poll late.
OFF_BY_DEFAULT_SIGNALS: frozenset[str] = frozenset(
    {
        SIGNAL_CHARGER_VOLTAGE,
        SIGNAL_CHARGE_AMPS,
    }
)

# Per-field ``minimum_delta`` sent alongside the interval. Tesla REJECTS the
# whole fleet_telemetry_config (HTTP 400, every field) when a field that
# requires one is pushed without it — so a missing entry here doesn't just
# drop that signal, it stops the config push and, ~30 days later, the stream.
# Units are the signal's own (miles for SelfDrivingMilesSinceReset, which
# must be explicitly >= 1).
FIELD_MINIMUM_DELTAS: dict[str, float] = {
    SIGNAL_SELF_DRIVING_MILES: 1,
}

# Curated grouping of the default signals into collapsible sections for the
# options flow. Every key of DEFAULT_INTERVALS_SECONDS and every
# OFF_BY_DEFAULT_SIGNALS member must appear in exactly one category (guarded
# by tests/test_signals.py). Signals the user adds from
# the full Tesla catalog that aren't listed here surface under a synthetic
# "Additional signals" section instead.
SIGNAL_CATEGORIES: dict[str, list[str]] = {
    "driving": [
        SIGNAL_LOCATION,
        SIGNAL_VEHICLE_SPEED,
        SIGNAL_GEAR,
        SIGNAL_GPS_HEADING,
        SIGNAL_DESTINATION_NAME,
        SIGNAL_DESTINATION_LOCATION,
        SIGNAL_MILES_TO_ARRIVAL,
        SIGNAL_MINUTES_TO_ARRIVAL,
        SIGNAL_SELF_DRIVING_MILES,
    ],
    "battery": [
        SIGNAL_BATTERY_LEVEL,
        SIGNAL_SOC,
        SIGNAL_EST_BATTERY_RANGE,
        SIGNAL_RATED_RANGE,
    ],
    "charging": [
        SIGNAL_DETAILED_CHARGE_STATE,
        SIGNAL_AC_CHARGING_POWER,
        SIGNAL_DC_CHARGING_POWER,
        SIGNAL_AC_CHARGING_ENERGY_IN,
        SIGNAL_DC_CHARGING_ENERGY_IN,
        SIGNAL_FAST_CHARGER_PRESENT,
        SIGNAL_CHARGING_CABLE_TYPE,
        SIGNAL_CHARGE_LIMIT_SOC,
        SIGNAL_TIME_TO_FULL_CHARGE,
        SIGNAL_CHARGE_PORT_DOOR_OPEN,
        SIGNAL_CHARGER_VOLTAGE,
        SIGNAL_CHARGE_AMPS,
    ],
    "climate": [
        SIGNAL_INSIDE_TEMP,
        SIGNAL_OUTSIDE_TEMP,
        SIGNAL_HVAC_AC_ENABLED,
        SIGNAL_HVAC_AUTO_MODE,
    ],
    "body": [
        SIGNAL_DOOR_STATE,
        SIGNAL_WINDOW_FRONT_DRIVER,
        SIGNAL_WINDOW_FRONT_PASSENGER,
        SIGNAL_WINDOW_REAR_DRIVER,
        SIGNAL_WINDOW_REAR_PASSENGER,
        SIGNAL_LOCKED,
        SIGNAL_DRIVER_SEAT_OCCUPIED,
    ],
    "software": [
        SIGNAL_SOFTWARE_UPDATE_VERSION,
        SIGNAL_SOFTWARE_UPDATE_DOWNLOAD_PCT,
        SIGNAL_SOFTWARE_UPDATE_INSTALL_PCT,
    ],
    "powertrain": [
        SIGNAL_MOTOR_STATOR_TEMP_FRONT,
        SIGNAL_MOTOR_STATOR_TEMP_REAR,
        SIGNAL_MODULE_TEMP_MAX,
        SIGNAL_MODULE_TEMP_MIN,
    ],
}

# Per-signal overrides configured through the options flow, stored on
# ``entry.options`` as ``{signal_name: interval_seconds}``. A stored 0 disables
# a signal that's on by default; a positive value overrides its interval. Only
# deviations from DEFAULT_INTERVALS_SECONDS are stored, so an entry with no
# overrides pushes exactly the default config above.
CONF_SIGNAL_OVERRIDES = "signal_overrides"

# Interval assigned to a catalog signal the moment it's added from the full
# Tesla catalog (an added signal has no default of its own).
DEFAULT_NEW_SIGNAL_INTERVAL = 60

# Bounds for a per-signal minimum-refresh interval (seconds). 0 is accepted in
# the form as the "disable this signal" sentinel; enabled signals are >= MIN.
SIGNAL_INTERVAL_MIN = 1
SIGNAL_INTERVAL_MAX = 86_400

# Named interval presets.  ``high_rate`` rewrites Location/VehicleSpeed/
# GpsHeading down to 1s for live trace / driving log style use (heading moves
# with them so the map marker turns as often as it moves); all other signals
# (Gear, charging, etc.) keep their default ceilings.  Apply via the
# ``set_interval_preset`` service; revert with the ``default`` preset (or just
# wait for the next auto-resync, which always re-pushes defaults).
INTERVAL_PRESET_DEFAULT = "default"
INTERVAL_PRESET_HIGH_RATE = "high_rate"

INTERVAL_PRESET_OVERRIDES: dict[str, dict[str, int]] = {
    INTERVAL_PRESET_DEFAULT: {},
    INTERVAL_PRESET_HIGH_RATE: {
        SIGNAL_LOCATION: 1,
        SIGNAL_VEHICLE_SPEED: 1,
        SIGNAL_GPS_HEADING: 1,
    },
}

# Currently-applied preset name. Persisted in entry.data so a HA restart
# preserves any user-selected high-rate session. The auto-resync timer always
# uses the preset stored here.
CONF_INTERVAL_PRESET = "interval_preset"

# After this many missed intervals an entity reports `unavailable`.
STALE_INTERVAL_MULTIPLIER = 4

# --- Signal accounting -------------------------------------------------
# Every datum the vehicle streams is one Tesla-billed "signal". The
# coordinator counts them at the single choke point (``async_publish``);
# the `Signals received` sensor exposes the running total plus a per-signal
# breakdown, and `Estimated signal cost` multiplies it by the rate below.
#
# The counter sensors flush to HA state on a timer rather than per signal —
# writing a state row on every signal would flood the recorder with exactly
# the volume we're trying to measure. One write per interval, whatever the
# signal rate.
SIGNAL_COUNT_FLUSH_INTERVAL_SECONDS = 60

# Estimated streaming cost. Tesla bills ~$1 per 150,000 streaming signals
# (per data point); the default mirrors that published US rate, expressed
# per million signals so it stays a readable number to override. Configured
# per entry via the options flow (``entry.options``) so the estimate can
# track Tesla's pricing or a non-US region.
CONF_COST_PER_MILLION_SIGNALS = "cost_per_million_signals"
DEFAULT_COST_PER_MILLION_SIGNALS = 1_000_000 / 150_000  # ≈ 6.667

# Storage (homeassistant.helpers.storage.Store)
STORAGE_VERSION = 1
STORAGE_KEY_PRIVATE_KEY = "tesla_telemetry_private_key"
STORAGE_KEY_OAUTH = "tesla_telemetry_oauth"

# Config entry data keys
CONF_VIN = "vin"
# Tesla's numeric vehicle id (``id_s`` in the Fleet API listing). TeslaMate
# addresses a vehicle by this by default, so the TeslaMate bridge accepts it
# as well as the VIN — see ``teslamate/``.
CONF_VEHICLE_ID = "vehicle_id"
CONF_VEHICLE_NAME = "vehicle_name"
CONF_PARTNER_DOMAIN = "partner_domain"
CONF_PROXY_SECRET = "proxy_secret"
CONF_REGION = "region"
CONF_HOSTNAME = "hostname"
CONF_PORT = "port"
CONF_PRIVATE_KEY_PEM = "private_key_pem"

# WebSocket endpoint registered on HA's HTTP server. nginx proxies the
# vehicle's mTLS WSS connection here after validating the client cert.
WS_PATH = "/api/tesla_telemetry/ws"

# Headers nginx injects after mTLS termination
HEADER_PROXY_SECRET = "X-Tesla-Proxy-Secret"
HEADER_VERIFIED_VIN = "X-Tesla-Verified-Vin"

# The WebSocket view is unauthenticated as far as HA is concerned, and it is
# reachable on HA's own port as well as through nginx: the proxy secret is the
# only thing that stops a caller who can reach HA from posing as a vehicle
# (VINs are not secret). The config flow generates 64 hex characters; this is
# the floor it accepts for a hand-typed one.
MIN_PROXY_SECRET_LENGTH = 32


def proxy_secret_is_strong(secret: str) -> bool:
    """Whether ``secret`` is long enough to be the proxy's shared secret."""
    return len(secret.strip()) >= MIN_PROXY_SECRET_LENGTH


def proxy_secret_matches(presented: str, configured: str | None) -> bool:
    """Constant-time check of the header nginx sent against the secret
    configured for the vehicle it claims to be. An unknown vehicle
    (``configured`` is None) or an empty secret never matches."""
    if not configured:
        return False
    return hmac.compare_digest(
        presented.encode("utf-8"), configured.encode("utf-8")
    )

# --- Tesla Fleet API endpoints ---------------------------------------
# User OAuth refresh (refresh_token grant). Region-agnostic.
TESLA_USER_TOKEN_URL = "https://auth.tesla.com/oauth2/v3/token"

# OAuth2 endpoints exposed via application_credentials. The token endpoint
# is the same URL we used for refresh_token grants — Tesla's auth server
# handles both `authorization_code` (fresh login) and `refresh_token`
# grants on the one URL.
OAUTH_AUTHORIZE_URL = "https://auth.tesla.com/oauth2/v3/authorize"
OAUTH_TOKEN_URL = TESLA_USER_TOKEN_URL
# `vehicle_location` is required for location signals (Location, route,
# destination) on developer apps created after Tesla split it out of
# `vehicle_device_data`; without it fleet_telemetry_config_jws returns 403.
OAUTH_SCOPES = ["openid", "offline_access", "vehicle_device_data", "vehicle_location"]

# Vehicle commands (today only the `navigate` service) are OPT-IN per entry:
# setup requests read-only scopes, and turning this option on is what adds
# `vehicle_cmds` — via a re-auth when the entry's token doesn't carry it yet.
CONF_ALLOW_VEHICLE_COMMANDS = "allow_vehicle_commands"
DEFAULT_ALLOW_VEHICLE_COMMANDS = False
VEHICLE_COMMANDS_SCOPE = "vehicle_cmds"


def oauth_scopes(allow_vehicle_commands: bool = False) -> list[str]:
    """The scopes to request on the authorize call for an entry."""
    if allow_vehicle_commands:
        return [*OAUTH_SCOPES, VEHICLE_COMMANDS_SCOPE]
    return list(OAUTH_SCOPES)

# Region → Fleet API base URL. Default is North America.
REGION_NA = "na"
REGION_EU = "eu"
REGION_CN = "cn"
FLEET_API_BASE_URLS: dict[str, str] = {
    REGION_NA: "https://fleet-api.prd.na.vn.cloud.tesla.com",
    REGION_EU: "https://fleet-api.prd.eu.vn.cloud.tesla.com",
    REGION_CN: "https://fleet-api.prd.cn.vn.cloud.tesla.cn",
}
DEFAULT_REGION = REGION_NA

# Partner OAuth (client_credentials grant). The endpoint is global — the
# same host for every region (mirrors the tesla_fleet_api library HA core
# uses); regional scoping comes from the `audience` in the request body,
# which TeslaApi sets to the entry's Fleet API base URL. Used for
# partner_accounts/register and other partner-scoped calls.
TESLA_PARTNER_TOKEN_URL = (
    "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"
)

# Regions offered in the config flow. China is deliberately excluded (as
# in HA core's tesla_fleet): it uses separate auth infrastructure and the
# paths below are untested for it. The REGION_CN entry stays in
# FLEET_API_BASE_URLS so the API client keeps validating it.
SELECTABLE_REGIONS: tuple[str, ...] = (REGION_NA, REGION_EU)

# Tesla access-token JWTs carry the account's operational region in the
# `ou_code` claim (e.g. "NA", "EU"). The config flow compares it against
# the user's region choice and logs a mismatch. Same claim HA core's
# `tesla_fleet` integration uses for region detection.
TOKEN_OU_CODES: dict[str, str] = {
    "na": REGION_NA,
    "eu": REGION_EU,
    "cn": REGION_CN,
}


def region_from_access_token(token: str) -> str | None:
    """Best-effort region detection from an access-token JWT payload.

    Decodes the unverified JWT claims and maps Tesla's ``ou_code`` claim
    to a region constant. Returns ``None`` when the claim is absent or
    unknown — callers should fall back to ``DEFAULT_REGION``. Deliberately
    no signature check: this is only ever a UX default, never a trust
    decision.
    """
    claims = _jwt_claims(token)
    if claims is None:
        return None
    return TOKEN_OU_CODES.get(str(claims.get("ou_code", "")).lower())


def scopes_from_access_token(token: str) -> frozenset[str] | None:
    """The scopes an access-token JWT carries (its ``scp`` claim), or
    ``None`` when they can't be read.

    Tesla issues a token with every scope the account has granted the
    developer app — not just the ones this integration asked for — so the
    token, not ``oauth_scopes()``, is what says whether commands will be
    accepted. Unverified decode, like ``region_from_access_token``: it only
    decides whether to ask for a re-auth, never a trust decision.
    """
    claims = _jwt_claims(token)
    if claims is None:
        return None
    scp = claims.get("scp")
    if isinstance(scp, str):
        return frozenset(scp.split())
    if isinstance(scp, list):
        return frozenset(str(s) for s in scp)
    return None


def _jwt_claims(token: str) -> dict | None:
    """Decode a JWT's payload without verifying it; ``None`` if malformed."""
    try:
        payload_b64 = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4))
        )
    except (IndexError, ValueError, TypeError, AttributeError, binascii.Error):
        return None
    return claims if isinstance(claims, dict) else None

# Buffer applied to OAuth `expires_in` so we refresh before Tesla considers
# the token stale. Seconds.
TOKEN_REFRESH_LEEWAY = 60

# Auto-resync of fleet_telemetry_config — Tesla's `exp` field is ~30 days,
# so we check daily and re-push once the config the car reports expires
# within 7 days. `last_sync_at` lives in entry.data so it survives HA
# restarts; it is only the fallback for a response without an `exp`.
CONF_LAST_SYNC_AT = "last_sync_at"
# Set when Tesla answered our last push with the VIN under `skipped_vehicles`
# (e.g. `missing_key` before the virtual key is approved): the reasons, so the
# daily check retries the push instead of treating it as a sync.
CONF_PUSH_SKIPPED = "push_skipped"
AUTO_RESYNC_CHECK_INTERVAL_SECONDS = 24 * 3600
# Renew when the car's config has less than this left before `exp`…
AUTO_RESYNC_RENEW_BEFORE_SECONDS = 7 * 24 * 3600
# …or, when Tesla reports no `exp`, when our last push is older than this.
AUTO_RESYNC_MAX_AGE_SECONDS = 7 * 24 * 3600
