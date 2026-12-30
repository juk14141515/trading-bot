import hashlib
import json
import math
import os
import stat
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.error import HTTPError, URLError


PROFILES = {
    "paper": ("https://paper-api.alpaca.markets", "PONDER_PAPER_DATA"),
    "live_observe": ("https://api.alpaca.markets", "PONDER_LIVE_DATA"),
}
PERIODS = {"1D": "5Min", "1W": "1D", "1M": "1D", "1A": "1D"}


class CollectionUnavailable(ValueError):
    pass


def account_reference(identifier):
    if not isinstance(identifier, str) or not identifier.strip() or len(identifier) > 128:
        raise CollectionUnavailable("ACCOUNT_IDENTITY_UNAVAILABLE")
    return hashlib.sha256(identifier.encode()).hexdigest()


def money(value):
    if isinstance(value, bool) or value is None or len(str(value)) > 80:
        raise CollectionUnavailable("INVALID_BROKER_NUMBER")
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise CollectionUnavailable("INVALID_BROKER_NUMBER") from None
    if not amount.is_finite() or abs(amount) > Decimal("1e15"):
        raise CollectionUnavailable("INVALID_BROKER_NUMBER")
    return str(amount)


def configuration(value):
    expected = {"schema", "mode", "enabled", "expected_account_ref", "funding_intent_usd"}
    if not isinstance(value, dict) or set(value) != expected or type(value["schema"]) is not int or value["schema"] != 1:
        raise CollectionUnavailable("INVALID_PROFILE")
    if value["mode"] not in PROFILES or type(value["enabled"]) is not bool:
        raise CollectionUnavailable("INVALID_PROFILE")
    reference = value["expected_account_ref"]
    if reference is not None and (not isinstance(reference, str) or len(reference) != 64 or any(character not in "0123456789abcdef" for character in reference)):
        raise CollectionUnavailable("INVALID_ACCOUNT_PIN")
    if money(value["funding_intent_usd"]) != "500":
        raise CollectionUnavailable("UNREVIEWED_FUNDING_INTENT")
    return dict(value)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def injected_credentials(environment):
    """Read the fixed credential name from systemd's private credential mount.

    No key is copied into source, shared dotenv, or research-worker inputs. The
    credential keeps its broker permissions; this client still exposes GET only.
    """
    directory=environment.get('CREDENTIALS_DIRECTORY')
    if not isinstance(directory,str) or not directory.startswith('/'):return None
    descriptor=None
    try:
        descriptor=os.open(Path(directory)/'alpaca-observer.json',os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        info=os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size>2048:
            raise ValueError
        raw=os.read(descriptor,2049)
        if len(raw)>2048:raise ValueError
        value=json.loads(raw)
        if not isinstance(value,dict) or set(value)!={'key_id','secret_key'}:raise ValueError
        for secret in value.values():
            if not isinstance(secret,str) or not 8<=len(secret)<=200 or any(c.isspace() for c in secret):raise ValueError
        return value
    except (OSError,ValueError,TypeError):
        raise CollectionUnavailable('INJECTED_CREDENTIAL_UNAVAILABLE') from None
    finally:
        if descriptor is not None:os.close(descriptor)


class ReadOnlyAlpaca:
    def __init__(self, mode, environment=None):
        if mode not in PROFILES:
            raise CollectionUnavailable("INVALID_PROFILE")
        self.endpoint, prefix = PROFILES[mode]
        environment = os.environ if environment is None else environment
        self.credential_source='dedicated_environment'
        injected=injected_credentials(environment) if mode=='live_observe' and environment.get('CREDENTIALS_DIRECTORY') else None
        if injected:
            self.headers={'APCA-API-KEY-ID':injected['key_id'],'APCA-API-SECRET-KEY':injected['secret_key']}
            self.credential_source='systemd_credential'
        else:
            self.headers = {
                "APCA-API-KEY-ID": environment.get(prefix + "_KEY_ID"),
                "APCA-API-SECRET-KEY": environment.get(prefix + "_SECRET_KEY"),
            }
        if not all(isinstance(value, str) and value for value in self.headers.values()):
            raise CollectionUnavailable("DEDICATED_READ_CREDENTIALS_NOT_CONFIGURED")
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def get(self, resource, period="1M"):
        if period not in PERIODS:
            raise CollectionUnavailable("INVALID_PERIOD")
        paths = {
            "account": "/v2/account",
            "positions": "/v2/positions",
            "orders": "/v2/orders?status=open&limit=500&nested=true",
            "history": "/v2/account/portfolio/history?period=" + period + "&timeframe=" + PERIODS[period],
        }
        if resource not in paths:
            raise CollectionUnavailable("RESOURCE_NOT_ALLOWED")
        request = Request(self.endpoint + paths[resource], headers=self.headers, method="GET")
        with self.opener.open(request, timeout=12) as response:
            body = response.read(4_000_001)
        if len(body) > 4_000_000:
            raise CollectionUnavailable("BROKER_RESPONSE_TOO_LARGE")
        try:
            return json.loads(body)
        except (ValueError, UnicodeError):
            raise CollectionUnavailable("INVALID_BROKER_RESPONSE") from None


class AccountMonitor:
    def __init__(self, profile, transport_factory=ReadOnlyAlpaca, clock=None):
        self.profile = configuration(profile)
        self.transport_factory = transport_factory
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def snapshot(self, period="1M"):
        if period not in PERIODS:
            raise CollectionUnavailable("INVALID_PERIOD")
        result = {
            "schema": 1, "mode": self.profile["mode"], "source": "alpaca",
            "collected_at": self.clock().isoformat(), "connected": False,
            "identity_verified": False, "account_ref": None,
            "account": None, "positions": None, "open_orders": None, "history": None,
            "positions_known": False, "orders_known": False, "sources": [],
            "execution_enabled": False, "funding_intent_usd": "500",
            "funding_intent_is_balance": False,
        }
        if not self.profile["enabled"]:
            return dict(result, status="MONITOR_DISABLED")
        if self.profile["expected_account_ref"] is None:
            return dict(result, status="ACCOUNT_PIN_REQUIRED")
        try:
            client = self.transport_factory(self.profile["mode"])
            result['credential_source']=getattr(client,'credential_source','configured_observer')
            account = client.get("account", period)
            reference = account_reference(account.get("id"))
            if reference != self.profile["expected_account_ref"]:
                return dict(result, status="ACCOUNT_IDENTITY_MISMATCH")
            result.update(identity_verified=True, account_ref=reference, connected=True)
            result["account"] = {key: money(account.get(key)) for key in ("equity", "cash", "buying_power")}
            for key in ("trading_blocked", "account_blocked"):
                if type(account.get(key)) is not bool:
                    raise CollectionUnavailable("ACCOUNT_ELIGIBILITY_UNKNOWN")
                result["account"][key] = account[key]
            result["sources"].append(self.source("account", "observed"))
            for resource in ("positions", "orders", "history"):
                try:
                    payload = client.get(resource, period)
                    if resource == "positions":
                        if not isinstance(payload, list) or len(payload) > 10000:
                            raise CollectionUnavailable("INVALID_POSITIONS")
                        result["positions"] = [self.position(row) for row in payload]
                        if len({row["symbol"] for row in result["positions"]}) != len(payload):
                            raise CollectionUnavailable("DUPLICATE_POSITIONS")
                        result["positions_known"] = True
                    elif resource == "orders":
                        if not isinstance(payload, list) or len(payload) >= 500:
                            raise CollectionUnavailable("ORDER_SNAPSHOT_INCOMPLETE")
                        result["open_orders"] = [self.order(row) for row in payload]
                        result["orders_known"] = True
                    else:
                        result["history"] = self.history(payload)
                    result["sources"].append(self.source(resource, "observed"))
                except Exception:
                    if resource == "positions":
                        result.update(positions=None, positions_known=False)
                    elif resource == "orders":
                        result.update(open_orders=None, orders_known=False)
                    result["sources"].append(self.source(resource, "unavailable"))
            final_account = client.get("account", period)
            if account_reference(final_account.get("id")) != reference:
                raise CollectionUnavailable("ACCOUNT_CHANGED_DURING_COLLECTION")
        except Exception as error:
            # Only fixed diagnostic codes leave the credential-bearing process.
            code = 'ACCOUNT_COLLECTION_FAILED'
            if isinstance(error, HTTPError):
                code = 'ACCOUNT_AUTH_REJECTED' if error.code in (401, 403) else 'ACCOUNT_PROVIDER_UNAVAILABLE'
            elif isinstance(error, (URLError, OSError)):
                code = 'ACCOUNT_NETWORK_UNAVAILABLE'
            elif isinstance(error, CollectionUnavailable):
                code = 'ACCOUNT_RESPONSE_INVALID'
            return {**result, "status": "ACCOUNT_COLLECTION_UNAVAILABLE", "connected": False,
                    "failure_code": code,
                    "identity_verified": False, "account_ref": None, "account": None,
                    "positions": None, "positions_known": False, "open_orders": None,
                    "orders_known": False, "history": None}
        partial = any(source["status"] != "observed" for source in result["sources"])
        return dict(result, status="PARTIAL" if partial else "OBSERVED")

    def source(self, name, status):
        return {"name": name, "provider": "alpaca", "mode": self.profile["mode"],
                "collected_at": self.clock().isoformat(), "status": status,
                "upstream_observed_at": None,
                "timestamp_note": "Collection time, not a quote timestamp."}

    @staticmethod
    def position(row):
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or not 1 <= len(symbol) <= 80:
            raise CollectionUnavailable("INVALID_POSITION_SYMBOL")
        return {"symbol": symbol, "asset_class": row.get("asset_class", "unknown"),
                "side": row.get("side", "unknown"), **{
                    key: money(row.get(key)) for key in
                    ("qty", "market_value", "avg_entry_price", "current_price", "unrealized_pl")
                }}

    @staticmethod
    def order(row):
        fields = ("symbol", "side", "status", "type", "submitted_at", "filled_at", "time_in_force", "expires_at", "order_class")
        result = {key: row.get(key) for key in fields}
        result["qty"] = money(row["qty"]) if row.get("qty") is not None else None
        result["filled_qty"] = money(row["filled_qty"]) if row.get("filled_qty") is not None else None
        return result

    @staticmethod
    def history(payload):
        times, values = payload.get("timestamp"), payload.get("equity")
        if not isinstance(times, list) or not isinstance(values, list) or len(times) != len(values) or len(times) > 100000:
            raise CollectionUnavailable("INVALID_HISTORY")
        result, previous = [], None
        for stamp, value in zip(times, values):
            if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not math.isfinite(stamp) or (previous is not None and stamp <= previous):
                raise CollectionUnavailable("INVALID_HISTORY_TIME")
            result.append({"observed_at": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                           "equity": None if value is None else money(value)})
            previous = stamp
        return {"points": result, "scope": "This broker account only; not reconciled trading profit."}
