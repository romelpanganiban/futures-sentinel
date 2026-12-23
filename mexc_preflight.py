"""MEXC read-only readiness inspection. No order submission, cancel, transfer or withdrawal.

This is an independent local CLI, not a dashboard/live-mode switch. The
account inspection is optional, requires existing read-only credentials and
does not create or persist credentials. Even a clean snapshot is NOT approval.
"""
import argparse
import getpass
import hashlib
import hmac
import json
import re
import time
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

BASE="https://api.mexc.com"
PUBLIC={"contract":"/api/v1/contract/detail","ticker":"/api/v1/contract/ticker"}
PRIVATE={"assets":"/api/v1/private/account/assets","positions":"/api/v1/private/position/open_positions",
         "orders":"/api/v1/private/order/list/open_orders"}
SYMBOL=re.compile(r"[A-Z0-9]{2,20}_USDT")
MAX_BYTES=2_000_000
D=Decimal

class InspectionError(ValueError):pass

def number(value,minimum=None):
    if isinstance(value,bool):raise InspectionError("Invalid numeric field.")
    try:n=D(str(value))
    except (InvalidOperation,ValueError,TypeError):raise InspectionError("Invalid numeric field.") from None
    if not n.is_finite() or (minimum is not None and n<minimum):raise InspectionError("Invalid numeric field.")
    return n

def positive(value):
    n=number(value,D(0))
    if n==0:raise InspectionError("Expected positive numeric field.")
    return n

def symbol_ok(symbol):
    if not isinstance(symbol,str) or not SYMBOL.fullmatch(symbol):raise InspectionError("Expected USDT perpetual symbol.")
    return symbol

def format_d(value):
    return format(value,"f")

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        raise InspectionError("API redirect refused.")

def signed_read_headers(access,secret,params,stamp):
    """MEXC GET HMAC: sorted URL query string, matching exact sent parameters."""
    if not access or not secret:raise InspectionError("Existing read-only API key and secret required.")
    query=urlencode(sorted(params.items()))
    signature=hmac.new(secret.encode(),(access+str(stamp)+query).encode(),hashlib.sha256).hexdigest()
    return query,{"ApiKey":access,"Request-Time":str(stamp),"Signature":signature}

class MexcReadOnly:
    """Only explicitly enumerated HTTPS GET endpoints, never a generic write client."""
    def __init__(self,access=None,secret=None,opener=None,clock=time.time):
        self._access=access;self._secret=secret;self._opener=opener or build_opener(NoRedirect());self._clock=clock

    def _get(self,kind,symbol=None):
        params={}
        headers={"Accept":"application/json","User-Agent":"FuturesSentinel-ReadOnly/1","Language":"English"}
        if kind in PUBLIC:
            path=PUBLIC[kind];params={"symbol":symbol_ok(symbol)};query=urlencode(params)
        elif kind in PRIVATE:
            if symbol is not None:raise InspectionError("Account inspection must cover all ordinary positions/orders.")
            path=PRIVATE[kind]
            if kind=="orders":params={"page_num":1,"page_size":100}
            query,signed=signed_read_headers(self._access,self._secret,params,int(self._clock()*1000))
            headers.update(signed)
        else:raise InspectionError("Endpoint not allowlisted.")
        req=Request(BASE+path+("?" + query if query else ""),headers=headers,method="GET")
        try:
            with self._opener.open(req,timeout=12) as res:
                raw=res.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES:raise InspectionError("Oversized response refused.")
            result=json.loads(raw)
        except (HTTPError,URLError,OSError,ValueError) as exc:
            # Do not expose signed request details, server body, credentials or raw account data.
            code=getattr(exc,"code",None)
            raise InspectionError("MEXC read failed"+(f" (HTTP {code})" if isinstance(code,int) else "")+". No fallback or write attempted.") from None
        if not isinstance(result,dict) or result.get("success") is not True or result.get("code")!=0 or "data" not in result:
            raise InspectionError("MEXC rejected the read or returned an unexpected response.")
        return result["data"]

    def market(self,symbol):
        return self._get("contract",symbol),self._get("ticker",symbol)

    def account(self):
        return self._get("assets"),self._get("positions"),self._get("orders")

def find_market(data,symbol):
    if isinstance(data,dict):data=[data]
    if not isinstance(data,list):raise InspectionError("Invalid market response.")
    matches=[x for x in data if isinstance(x,dict) and x.get("symbol")==symbol]
    if len(matches)!=1:raise InspectionError("Requested MEXC symbol missing or ambiguous.")
    return matches[0]

def account_summary(assets,positions,orders):
    if not all(isinstance(v,list) for v in (assets,positions,orders)):
        raise InspectionError("Unexpected account snapshot format.")
    rows=[r for r in assets if isinstance(r,dict) and r.get("currency")=="USDT"]
    if len(rows)!=1:raise InspectionError("Unique USDT futures asset not found.")
    r=rows[0]
    try:
        equity=number(r["equity"],D(0)); cash=number(r["cashBalance"],D(0))
        available=min(number(r["availableBalance"],D(0)),number(r["availableOpen"],D(0)),cash)
        other_exposure=any(number(x["equity"])!=0 for x in assets if x.get("currency")!="USDT")
        uncertain=any(number(r[k],D(0))!=0 for k in ("positionMargin","frozenBalance","bonus","debtAmount"))
        if not all(isinstance(x,dict) and isinstance(x.get("symbol"),str) for x in positions+orders):
            raise InspectionError("Malformed position/order data.")
    except (KeyError,AttributeError,TypeError):raise InspectionError("Incomplete account snapshot.") from None
    return {"equity":equity,"available_cash":available,"positions":len(positions),
            "ordinary_orders_first_page":len(orders),"other_asset_exposure":other_exposure,
            "margin_bonus_debt_or_frozen":uncertain,
            # Conditional/trailing/TP-SL orders, funds flows and mode not reconciled.
            "complete_for_execution":False}

def report(capital=10,floor=8,symbol="STRK_USDT",contract=None,ticker=None,account=None,now=None):
    """Restricted $10 development preflight, never a recommendation or order."""
    symbol_ok(symbol)
    cap=positive(capital); floor=positive(floor)
    if cap>D(10) or floor>=cap:raise InspectionError("This rehearsal is capped at 10 USDT; floor must be below capital.")
    usable=cap
    blockers=["Live order submission is locked.",
              "Philippine venue authorization and current account/product eligibility not verified.",
              "MEXC-native entry/exit data, actual API fees/funding, protective orders and execution reconciliation not validated."]
    if account is not None:
        usable=min(cap,account["equity"],account["available_cash"])
        if account["equity"]>cap:blockers.append("Actual futures equity exceeds the dedicated 10 USDT trial cap.")
        if account["positions"] or account["ordinary_orders_first_page"] or account["other_asset_exposure"] or account["margin_bonus_debt_or_frozen"]:
            blockers.append("Account not confirmed flat/dedicated; existing exposure or encumbrance detected.")
        blockers.append("Conditional/trailing orders, position mode and daily P&L remain unreconciled.")
    else:blockers.append("Real futures account not inspected.")
    if usable<=floor:blockers.append("Available trial capital is at or below equity floor.")
    notional=max(D(0),usable*D(".35")*D(2))
    risk=max(D(0),min(usable*D(".01"),usable-floor))
    out={"mode":"READ_ONLY_PREFLIGHT","live_enabled":False,"symbol":symbol,
         "trial_cap_usdt":format_d(cap),"available_trial_cap_usdt":format_d(usable),
         "equity_floor_usdt":format_d(floor),"max_planned_risk_usdt":format_d(risk),
         "starting_daily_loss_budget_usdt":format_d(usable*D(".03")),
         "max_leverage":2,"max_notional_before_costs_usdt":format_d(notional),"blockers":blockers}
    if account is not None:
        out["account"]={k:format_d(v) if isinstance(v,D) else v for k,v in account.items()}
    if contract is not None and ticker is not None:
        c=find_market(contract,symbol);t=find_market(ticker,symbol)
        try:
            bid=positive(t["bid1"]);ask=positive(t["ask1"])
            size=positive(c["contractSize"]);min_vol=positive(c["minVol"]);step=positive(c["volUnit"]);max_vol=positive(c["maxVol"])
            stamp=number(t["timestamp"],D(0));now=time.time() if now is None else now
            if bid>ask or min_vol>max_vol:raise InspectionError("Invalid public market fields.")
            age=number(now)-stamp/1000
            if not D(-2)<=age<=D(15):blockers.append("MEXC ticker stale; no actionable quote.")
            if c.get("state")!=0 or c.get("apiAllowed") is not True or c.get("futureType")!=1 or c.get("settleCoin")!="USDT" or c.get("positionOpenType") not in (1,3):
                blockers.append("Contract not verified as active isolated USDT perpetual API market.")
            country=c.get("countryConfigContractMaxLeverage")
            if country is None or number(country,D(0))<2 or number(c["minLeverage"],D(0))>2 or number(c["maxLeverage"],D(0))<2:
                blockers.append("Country/account or contract leverage eligibility not verified.")
            if (ask-bid)/((bid+ask)/2)>D(".003"):blockers.append("Spread exceeds 0.30% research limit.")
            # Ask is the conservative (higher) notional reference. No upward sizing.
            effective_min=(min_vol/step).to_integral_value(rounding=ROUND_UP)*step
            min_order=size*effective_min*ask
            max_contracts=(min(max_vol,notional/(size*ask))/step).to_integral_value(rounding=ROUND_DOWN)*step
            if max_contracts<effective_min:blockers.append("Minimum contract size exceeds the trial notional cap; do not round up or increase leverage.")
            out["public_market"]={"bid":format_d(bid),"ask":format_d(ask),"age_seconds":format_d(age),
                "estimated_min_order_notional_usdt":format_d(min_order),"max_contracts_before_risk_and_fees":format_d(max_contracts),
                "contract_size":format_d(size),"min_contracts":format_d(effective_min),"step":format_d(step),
                "api_market_listed":c.get("apiAllowed") is True}
        except KeyError:raise InspectionError("Incomplete MEXC contract/ticker information.") from None
    else:blockers.append("MEXC contract size and current futures quote not inspected.")
    return out

def main(argv=None):
    parser=argparse.ArgumentParser(description="Read-only MEXC readiness; real orders are always locked.")
    parser.add_argument("--capital",default="10");parser.add_argument("--floor",default="8")
    parser.add_argument("--symbol",default="STRK_USDT")
    parser.add_argument("--public",action="store_true",help="Query public MEXC contract and ticker only.")
    parser.add_argument("--account",action="store_true",help="Optional local inspection with an existing authorized read-only key; never creates credentials.")
    args=parser.parse_args(argv)
    try:
        report(args.capital,args.floor,args.symbol) # validate before any network call
        contract=ticker=snapshot=None
        if args.public:contract,ticker=MexcReadOnly().market(args.symbol)
        if args.account:
            print("Use only an existing authorized read-only key. No order permissions. Never paste secrets into chat or GitHub.")
            if input("Confirm permission to read this account locally (type READ ONLY): ").strip()!="READ ONLY":
                raise InspectionError("Account inspection cancelled.")
            access=getpass.getpass("Existing read-only access key: ")
            secret=getpass.getpass("Existing read-only secret: ")
            snapshot=account_summary(*MexcReadOnly(access,secret).account())
        print(json.dumps(report(args.capital,args.floor,args.symbol,contract,ticker,snapshot),indent=2,allow_nan=False))
        return 0
    except (InspectionError,EOFError,KeyboardInterrupt) as exc:
        print("Inspection stopped: "+(str(exc) if isinstance(exc,InspectionError) else "cancelled")+". Live trading remains locked.")
        return 1

if __name__=="__main__":raise SystemExit(main())
