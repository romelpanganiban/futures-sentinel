"""Private outbound-only comparison notifications via the existing durable queue."""
import getpass
import os
from copy import deepcopy
from paper_alerts import AlertError, TelegramClient, PaperAlertWorker
from trade_research import stats


def money(n):
    return f"{n:+.2f} USDT"


def summary_line(label,trades):
    q=stats(trades)
    rate="—" if q["win_rate"] is None else f"{q['win_rate']:.1f}%"
    return (f"{label}: {q['trades']} closed | {q['wins']}W / {q['losses']}L / {q['breakeven']}BE"
            f" | wins {rate} | realized {money(q['net_pnl'])}")


class ComparisonAlertWorker(PaperAlertWorker):
    def __init__(self,run,client):
        self.run=run
        super().__init__(run.lock,lambda:run.engines["baseline"],run.path,client,clock=run.clock)

    def observe(self):
        # Copy just the relevant paper snapshots under the trading lock.
        # All SQLite and Telegram operations happen AFTER releasing that lock.
        with self.run.lock:
            meta=dict(self.run.meta)
            now=self.clock()
            snapshots=[]
            reports=[]
            for mode,e in self.run.engines.items():
                s=e.s
                label="F · AMD" if mode=="amd" else "G · ICT" if mode=="ict" else "D · Flexible SMC (5m FVG)" if mode=="flex_smc" else "E · Flexible Hybrid (5m FVG)" if mode=="flex_hybrid" else "A · RSI/EMA" if mode=="baseline" else "C · Hybrid" if mode=="hybrid" else "B · Standalone SMC" if self.run.three_way else "B · Enhanced SMC" if self.run.enhanced else "B · FVG/SMC"
                events=deepcopy(s["events"])
                trades=[{k:v for k,v in t.items() if k!="entry_plan"} for t in s["trades"]]
                position={k:v for k,v in s["position"].items() if k!="entry_plan"} if s["position"] else None
                for event in events:
                    msg=event.get("message","")
                    if msg.startswith(("Paper LONG opened;","Paper SHORT opened;")):
                        match=next((t for t in reversed(trades) if t["opened"]==event["time"] and t.get("symbol")==event.get("symbol")),None)
                        p=position if position and position["opened"]==event["time"] and position["symbol"]==event.get("symbol") else match
                        if p:
                            msg+=f"\nEntry {p['entry']:.8g}"
                            if p.get("stop") is not None and p.get("target") is not None:
                                msg+=f" · SL {p['stop']:.8g} · TP {p['target']:.8g}"
                            if p.get('planned_target_pnl') is not None:msg+=f"\nPlanned loss {p['risk']:.2f} · modeled target {money(p['planned_target_pnl'])}"
                    elif msg.startswith("Paper position closed:"):
                        t=next((t for t in reversed(trades) if t["closed"]==event["time"] and t.get("symbol")==event.get("symbol")),None)
                        if t:msg+=f"\nExit {t['exit']:.8g} · fees {t['fees']:.3f} USDT"
                    event["message"]=msg
                snapshots.append({"account":mode,"label":label,"seq":s["event_seq"],"events":events})
                reports.append((label,trades))
            start=meta["started_at"]
            end=meta["stopped_at"] if meta["stopped_at"] is not None else now
            day=min(7,max(0,int((end-start)//86400))) if start is not None else 0
        for snapshot in snapshots:self.journal.observe(snapshot)
        prefix=f"Futures Sentinel · PAPER ONLY · {self.run.path.stem}"
        # Report the latest finished 24-hour window only (no flood of old
        # reports when alerts are enabled late). Closed trades are actual
        # observed results, not extrapolated returns.
        if day and meta["completed_at"] is None:
            lower,upper=start+(day-1)*86400,start+day*86400
            lines=[summary_line(label,[t for t in trades if lower<=t["closed"]<upper]) for label,trades in reports]
            self.journal.report_once(day,prefix+f"\nDay {day} closed-trade results\n"+"\n".join(lines))
        if meta["completed_at"] is not None:
            lines=[summary_line(label,trades) for label,trades in reports]
            self.journal.report_once(8,prefix+"\nFinal comparison results\n"+"\n".join(lines)+"\nModeled costs only; funding/liquidation excluded.")


def setup_alerts(run,enabled):
    if not enabled:return
    try:
        token=os.getenv("BOT_TELEGRAM_TOKEN") or getpass.getpass("Telegram bot token (local only): ")
        chat=os.getenv("BOT_TELEGRAM_CHAT_ID") or input("Your Telegram private chat ID: ").strip()
        run.alerts=ComparisonAlertWorker(run,TelegramClient(token,chat))
        print("Comparison Telegram alerts enabled (outbound only).",flush=True)
    except (AlertError,OSError,EOFError) as exc:
        run.alert_error=str(exc) if isinstance(exc,AlertError) else "Local Telegram setup unavailable."
        print("Telegram alerts not enabled: "+run.alert_error+" Paper trading remains independent.",flush=True)
