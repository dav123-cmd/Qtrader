from django.conf import settings

HELP_TEXT = """I can help with:
- Analyse an instrument: "Analyse EUR/USD" or "Analyse Bitcoin on the 4h" (trade timeframes: 15m, 1h, 4h)
- Multi-timeframe view: "Analyse GBP/USD using multiple timeframes"
- Compare two instruments: "Compare Gold and Silver"
- Explain a decision: "Explain why BTC is bullish", or just "why?" after an analysis
- Position size: "Position size for EURUSD balance 10000 risk 1% entry 1.0850 stop 1.0820"
- Recent decisions: "Show my recent decisions"
- Remember things: "Remember that I prefer swing trading EUR/USD on the 4h", "What do you remember?", "Forget note 3"
- Look back: "What did we discuss about gold last week?" or "Continue with EUR/USD from last week"
- Strategies: "Which strategy has performed best?" or "Which strategy suits EUR/USD now?"
- Risk: "Show my risk limits" or "Emergency stop"
- Paper trading: "Paper trade this" after an analysis, "Show my positions", "Show my journal"
Coming later: market scanning (Phase 9) and journal and performance reviews (Phase 12).

My answers are rule-based assessments of closed candles, not predictions or financial advice. Your notes never change a decision or the risk checks."""


class Responder:
    """Turns a structured answer into text. Implementations: rule-based and Claude."""
    name = "base"
    info = {}

    def render(self, answer, question="", user=None):
        raise NotImplementedError


def _block(lines, title, items):
    if items:
        lines.append(f"{title}:")
        lines.extend(f"  - {item}" for item in items)
        lines.append("")


class RuleBasedResponder(Responder):
    name = "rule"

    def render(self, answer, question="", user=None):
        method = getattr(self, "_" + answer["kind"], None)
        if method is None:
            return answer.get("message", "Sorry, I could not produce an answer.")
        return method(answer)

    def _help(self, a):
        return ("I did not understand that.\n\n" if a.get("unknown") else "") + HELP_TEXT

    def _clarify(self, a):
        return a["message"]

    def _error(self, a):
        return a["message"]

    def _followup(self, a):
        return "I did not understand that.\n\n" + HELP_TEXT


    def _strategy_report(self, a):
        if not a["items"]:
            return ("No strategies have been evaluated yet. Run: python manage.py evaluate_strategies "
                    "(after collect_history).")
        lines = ["Strategy evaluations (fixed rules, tested on history, net of costs):", ""]
        for i in a["items"]:
            lines.append(f"{i['name']} ({i['variant']}): {i['status'].upper()}")
            if i["dev_trades"]:
                t = "n/a" if i["t_stat"] is None else f"{i['t_stat']:+.1f}"
                lines.append(f"  {i['dev_trades']:,} trades, hit rate {i['hit_rate']:.1%} vs break-even "
                             f"{i['break_even']:.1%}, net mean R {i['mean_r']:+.3f} (t {t})")
            lines.append(f"  {i['reason']}")
        lines += ["", "A strategy can win often and still lose money, so the break-even hit rate and the net "
                      "mean R matter more than the hit rate alone. A validated strategy is a lead to confirm on "
                      "newer data, not a guarantee."]
        return "\n".join(lines)

    def _strategy_fit(self, a):
        v = a["view"]
        m = v["metrics"]
        lines = [f"Strategy view for {a['instrument']} (1h):",
                 f"  Regime: {v['regime']}"
                 + (f" (ADX {m['adx']}, ATR ratio {m['atr_ratio']}, band-width percentile {m['bw_pct']})"
                    if all(m.get(k) is not None for k in ("adx", "atr_ratio", "bw_pct")) else ""),
                 "  Suited to this regime: " + (", ".join(v["suited"]) or "none")]
        if v["setups"]:
            lines.append("  Active on the latest candle:")
            for s in v["setups"]:
                status = ("not suited to this regime" if not s["fits_regime"]
                          else "validated" if s["validated"] else "unvalidated, so it carries no weight")
                lines.append(f"    - {s['name']} ({s['variant']}), {s['side']}: {status}")
        else:
            lines.append("  No strategy setup is active on the latest candle.")
        return "\n".join(lines)



    def _remembered(self, a):
        n = a["note"]
        tag = n["kind"] + (f", {n['instrument']}" if n["instrument"] else "")
        return (f"Saved note #{n['id']} ({tag}): \"{n['text']}\"\n"
                "I will show your notes next to related analyses. Notes never change the rule-based decision "
                "or the risk checks.\n"
                f"Say \"what do you remember?\" to review your notes, or \"forget note {n['id']}\" to delete it.")

    def _forgotten(self, a):
        return f"Deleted note #{a['note_id']}."

    def _memory_show(self, a):
        lines = ["Here is what I have saved for you.", ""]
        if a["notes"]:
            _block(lines, "Your notes", [
                f"#{n['id']} ({n['kind']}{', ' + n['instrument'] if n['instrument'] else ''}): {n['text']}"
                for n in a["notes"]])
        else:
            lines += ["You have no saved notes. Try: Remember that I prefer swing trading EUR/USD on the 4h", ""]

        s = a["stats"]
        history = [f"Decisions so far: {s['total_decisions']}."]
        if s["top_instruments"]:
            history.append("Most analysed: " + ", ".join(f"{sym} ({n})" for sym, n in s["top_instruments"]) + ".")
        if s["top_timeframes"]:
            history.append("Usual trade timeframe: " + ", ".join(f"{tf} ({n})" for tf, n in s["top_timeframes"]) + ".")
        history.append(f"Conversations: {s['conversations']}.")
        lines += ["From your history (plain counts):", "  " + " ".join(history), ""]
        lines.append(f"Risk profile setting: {a['risk_profile']} (up to {a['risk_pct']}% per trade once "
                     "position sizing exists).")
        lines.append("Notes are shown next to related analyses but never change decisions or risk checks.")
        return "\n".join(lines)

    def _recall(self, a):
        scope = a.get("instrument") or "everything"
        when = a.get("window_label") or "all time"
        lines = [f"Looking back at {when} ({scope}):", ""]

        def score_text(item):
            return "--" if item["evidence_score"] is None else f"{item['evidence_score']:.2f}"

        sections = [
            ("Conversations", [f"{c['date']}: {c['summary']} (conversation #{c['id']})" for c in a["conversations"]]),
            ("Your notes", [f"#{n['id']} ({n['kind']}): {n['text']}" for n in a["notes"]]),
            ("Earlier decisions", [
                f"{d['created_at'][:16].replace('T', ' ')} UTC: {d['instrument']} {d['trade_timeframe']} "
                f"{d['action']}, score {score_text(d)}" + ("" if d["price"] is None else f", price {d['price']}")
                for d in a["decisions"]]),
            ("What you said about " + ", ".join(a["topic_words"]) if a["topic_words"] else "What you said",
             [f"{s['date']}: \"{s['text']}\"" for s in a["snippets"]]),
        ]
        found = False
        for title, items in sections:
            if items:
                found = True
                _block(lines, title, items)

        now = a.get("now")
        if now:
            d = now["decision"]
            ev = d["evidence"]["score"]
            lines.append(f"Where it stands now (fresh {d['trade_timeframe']} analysis): {d['action']}, evidence "
                         f"score {'--' if ev is None else f'{ev:.2f}'}, bias {d['bias'] or 'none'}, price {d['price']}.")
            if a["decisions"]:
                then = a["decisions"][0]
                text = f"Then vs now: {then['action']} ({then['created_at'][:10]}) -> {d['action']}."
                if then["price"] is not None and d["price"] is not None:
                    text += f" Price then {then['price']}, now {d['price']}."
                lines.append(text)
            lines.append("Ask \"why\" for the full reasoning.")
            found = True
        elif a.get("now_error"):
            lines.append(f"I could not run a fresh analysis: {a['now_error']}")

        if not found:
            return (f"I found nothing in my records for {scope} in {when}. I only remember conversations since "
                    "the chatbot was set up, plus notes you ask me to save (say \"Remember that ...\").")
        return "\n".join(lines).strip()

    def _unavailable(self, a):
        return f"{a['feature']} is not available yet. It is planned for {a['planned']}. {a['alternative']}"

    def _analysis(self, a):
        d = a["decision"]
        r = d.get("report") or {}
        lines = [r.get("headline") or f"{d['action']} {d['instrument']}", r.get("subheadline", ""), "", d["explanation"]]
        if a.get("timeframe_note"):
            lines += ["", a["timeframe_note"]]
        lines.append("")
        _block(lines, "Supports", [f"{x['name']}: {x['detail']}" for x in r.get("key_drivers_for", [])])
        _block(lines, "Concerns", [f"{x['name']}: {x['detail']}" for x in r.get("key_concerns", [])])
        _block(lines, "What would change this", r.get("triggers", {}).get("would_change", []))
        _block(lines, "Invalidated by", r.get("triggers", {}).get("invalidation", []))
        notes = a.get("notes") or []
        if notes:
            _block(lines, f"Your notes on {d['instrument']}", [f"#{n['id']} ({n['kind']}): {n['text']}" for n in notes])
        lines.append(f"Ask \"why\" for the full reasoning, or \"{d['instrument']} on multiple timeframes\".")
        return "\n".join(lines).strip()

    def _explain(self, a):
        d = a["decision"]
        body = d.get("report_text") or d["explanation"]
        return f"Full reasoning for {d['instrument']}:\n\n{body}"

    def _mtf(self, a):
        mtf = a["mtf"]
        lines = [f"Multi-timeframe view for {a['instrument']}:"]
        for t in mtf["timeframes"]:
            bias = t["bias"] or "no usable evidence"
            score = "" if t["score"] is None else f" (score {t['score']})"
            role = f" - {t['role']}" if t.get("role") else ""
            lines.append(f"  {t['timeframe']:>3}  {bias}{score}{role}")
        o = mtf["overall"]
        lines += ["", f"Overall: {(o['alignment'] or 'no alignment').replace('_', ' ')}, "
                      f"weighted bias {o['bias'] or 'none'}"
                      + ("" if o["score"] is None else f" ({o['score']})") + ".",
                  o["summary"]]
        if o.get("relationship"):
            lines.append(f"Lower vs higher timeframes: {o['relationship'].replace('_', ' ')}.")
        return "\n".join(lines)

    def _compare(self, a):
        lines = ["Comparison on the 1h trade timeframe:"]
        scores = []
        for item in a["items"]:
            if item.get("error"):
                lines.append(f"  {item['instrument']}: {item['error']}")
                continue
            d = item["decision"]
            score = d["evidence"]["score"]
            shown = "--" if score is None else f"{score:.2f}"
            lines.append(f"  {d['instrument']}: {d['action']}, evidence score {shown}, bias {d['bias'] or 'none'}")
            if d["blockers"]:
                lines.append(f"      blocked: {d['blockers'][0]}")
            elif d["held_back_by"]:
                lines.append(f"      held back: {d['held_back_by'][0]}")
            if score is not None:
                scores.append((score, d["instrument"]))
        if len(scores) == 2 and scores[0][0] != scores[1][0]:
            best, other = max(scores), min(scores)
            lines.append(f"Higher evidence score: {best[1]} ({best[0]:.2f} vs {other[0]:.2f}).")
        lines.append("This compares rule-based evidence, not expected returns. Ask \"why\" about either one for details.")
        return "\n".join(lines)

    def _recent(self, a):
        if not a["items"]:
            return "No decisions yet. Try \"Analyse EUR/USD\"."
        lines = ["Your most recent decisions:"]
        for i in a["items"]:
            score = "--" if i["evidence_score"] is None else f"{i['evidence_score']:.2f}"
            when = i["created_at"][:16].replace("T", " ")
            lines.append(f"  {when} UTC  {i['instrument']} ({i['trade_timeframe']}): {i['action']}, score {score}")
        lines.append("Tracking outcomes against these decisions arrives with paper trading (Phase 12).")
        return "\n".join(lines)

    def _position_size_missing(self, a):
        lines = ["To calculate a position size I still need:"]
        lines += [f"  - {m}" for m in a["missing"]]
        lines.append("You can also add \"risk 1%\". Otherwise I use your risk profile's default.")
        lines.append("Example: Position size for EURUSD balance 10000 risk 1% entry 1.0850 stop 1.0820")
        return "\n".join(lines)

    def _position_size(self, a):
        r, i = a["result"], a["inputs"]
        lines = [
            f"Position size for {a['instrument']}:",
            f"  Risk: {i['risk_pct']}% of {i['balance']:,.2f} = {r['risk_amount']:,.2f} USD"
            + (" (default for your risk profile)" if a["risk_defaulted"] else ""),
            f"  Stop distance: {r['stop_distance']} ({r['stop_distance_pct']}% of entry)",
            f"  Units: {r['units']:,.2f}" + ("" if r["lots"] is None else f"  ({r['lots']:.2f} standard lots)"),
            f"  Notional value: {r['notional']:,.2f} USD",
            f"  Actual risk at this size: {r['actual_risk']:,.2f} USD",
            "",
            "Assumptions:",
        ]
        lines += [f"  - {x}" for x in r["assumptions"]]
        return "\n".join(lines)

    def _emergency_stop(self, a):
        head = "Emergency stop is ON." if a["newly_engaged"] else "Emergency stop was already ON."
        return (head + " Every trade will be rejected by the risk engine until you resume from the Risk "
                "Management page. For safety, resuming is not available in chat.")

    def _risk_status(self, a):
        o = a["overview"]
        acc, lim, use, ks = o["account"], o["limits"], o["usage"], o["kill_switch"]
        trading = "STOPPED" + (f" ({ks['reason']})" if ks["reason"] else "") if ks["active"] else "ENABLED"
        return "\n".join([
            f"Risk status (profile {o['profile']}):",
            f"  Trading: {trading}",
            f"  Equity {acc['equity']:,.2f} (peak {acc['peak_equity']:,.2f}); today {acc['daily_pnl']:+,.2f}; "
            f"drawdown {use['drawdown_pct']}% of a {lim['max_drawdown_pct']:g}% limit",
            f"  Daily loss {use['daily_loss_pct']}% of {lim['max_daily_loss_pct']:g}%; open positions "
            f"{use['open_positions']} of {lim['max_open_positions']}; open risk {use['open_risk_pct']}% of "
            f"{lim['max_total_open_risk_pct']:g}%; losing streak {use['consecutive_losses']} of {lim['max_consecutive_losses']}",
            f"  Risk per trade {lim['risk_per_trade_pct']:g}%; maximum leverage {lim['max_leverage']:g}x; "
            f"correlated positions allowed {lim['max_correlated']}",
            "",
            "The account is a virtual one until paper trading exists. Limits are controls, not predictions.",
        ])

    def _paper_proposal(self, a):
        p = a["position"]
        size = f"{p['lots']} lots" if p["lots"] is not None else f"{p['units']:,.4f} units"
        return (f"Paper trade proposed: {p['side']} {p['symbol']}, {size}, entry about {p['planned_entry']}, "
                f"stop {p['stop_loss']}, target {p['take_profit']}, risking {p['planned_risk']:,.2f} USD.\n"
                "It is waiting for your approval on the Positions page. If you do nothing, it expires.")

    def _positions(self, a):
        o = a["overview"]
        groups = [("Awaiting approval", o["pending"]), ("Waiting to fill", o["working"]), ("Open", o["open"])]
        lines = ["Paper positions:"]
        any_found = False
        for title, rows in groups:
            if rows:
                any_found = True
                lines.append(f"  {title}:")
                lines += [f"    - {r['side']} {r['symbol']} (entry about {r['planned_entry']}, stop {r['stop_loss']}, "
                          f"target {r['take_profit']})" for r in rows]
        if not any_found:
            lines.append("  Nothing is pending, waiting or open.")
        lines.append("Mode: " + ("automation (Mode B) is ON." if o["settings"]["automation_enabled"]
                                 else "every proposal waits for your approval (Mode A)."))
        return "\n".join(lines)

    def _journal_summary(self, a):
        def block(label, s):
            if not s["trades"]:
                return f"{label}: no closed paper trades yet."
            mean_r = "n/a" if s["mean_r"] is None else f"{s['mean_r']:+.3f}"
            return (f"{label}: {s['trades']} trades, win rate {s['hit_rate']:.1%}, net {s['total_pnl']:+,.2f} USD, "
                    f"mean R {mean_r}, spread paid {s['total_spread_cost']:,.2f}.")
        lines = ["Paper trading journal:", "  " + block("Last 7 days", a["week"]), "  " + block("All time", a["all"])]
        if 0 < a["all"]["trades"] < 100:
            lines.append(f"Only {a['all']['trades']} closed trades: too few to judge. Wait for about 100.")
        return "\n".join(lines) 

def get_responder():
    name = getattr(settings, "CHATBOT", {}).get("RESPONDER", "rule")
    if name == "claude":
        from .claude_responder import ClaudeResponder  # imported here so the SDK stays optional
        return ClaudeResponder()
    return RuleBasedResponder()