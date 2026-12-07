from math import fsum


def settle(meters, rows, rules, hours, warmup=0, *, journal=None):
    if rules is None:
        return None
    span = rules["interval_steps"]
    eligible = rules["eligible"]
    intervals, charges, credits, recovery_charges = [], [], [], []
    owners = dict.fromkeys(meters.values(), 0)
    for start in range(warmup, len(rows), span):
        period = start // span
        stop = start + span
        if journal:
            # At most 32 full rows are loaded at once, even for long settlement intervals.
            totals = dict.fromkeys(meters, (0.0, 0.0))
            for offset in range(start, stop, 32):
                block = rows[offset:min(stop, offset + 32)]
                for meter, (before_i, before_x) in totals.items():
                    totals[meter] = (
                        fsum((before_i, fsum(row["signals"][f"meter/{meter}.import"] for row in block))),
                        fsum((before_x, fsum(row["signals"][f"meter/{meter}.export"] for row in block))),
                    )
            first, last = rows[start], rows[stop - 1]
        else:
            block = rows[start:stop]
            totals = {
                meter: (
                    fsum(row["signals"][f"meter/{meter}.import"] for row in block),
                    fsum(row["signals"][f"meter/{meter}.export"] for row in block),
                ) for meter in meters
            }
            first, last = block[0], block[-1]
        accounts = {}
        for meter, owner in meters.items():
            import_energy, export_energy = totals[meter]
            tariff = rules["tariffs"].get(meter, {})
            accounts[meter] = {
                "owner": owner, "import": import_energy, "export": export_energy,
                "energy_cost": import_energy * tariff.get("import", rules["import"])[period]
                - export_energy * tariff.get("export", rules["export"])[period],
            }
        shared = min(fsum(accounts[m]["import"] for m in eligible),
                     fsum(accounts[m]["export"] for m in eligible))
        credit = shared * rules["sharing"][period]
        item = {
            "start": first["start"], "end": last["end"],
            "phase": first["phase"], "meters": accounts, "shared": shared, "community_credit": credit,
            "net_cost": fsum(a["energy_cost"] for a in accounts.values()) - credit,
        }
        credits.append(credit)
        charges.append(item["net_cost"])
        if item["phase"] == "recovery":
            recovery_charges.append(item["net_cost"])
        for account in accounts.values():
            owners[account["owner"]] += account["energy_cost"]
        if journal:
            journal("interval", item)
        else:
            intervals.append(item)
    credit = fsum(credits)
    allocation = rules.get("allocation", {})
    flex = rules.get("flexibility")
    service, flex_credits, recovery_flex = [], [], []
    if flex is not None:
        for index in range(warmup, len(rows)):
            request = flex["request"][index]
            if request == 0:
                continue
            row = rows[index]
            actual = fsum(row["signals"][f"meter/{meter}.power"] for meter in flex["meters"])
            delivered = min(request, max(0, flex["baseline"][index] - actual)) * hours
            shortfall = max(0, request * hours - delivered)
            item = {
                "start": row["start"], "end": row["end"], "baseline_power": flex["baseline"][index],
                "phase": row["phase"], "actual_power": actual, "requested_energy": request * hours,
                "delivered_energy": delivered, "shortfall": shortfall,
                "credit": delivered * flex["payment"][index] - shortfall * flex["penalty"][index],
            }
            flex_credits.append(item["credit"])
            if item["phase"] == "recovery":
                recovery_flex.append(item["credit"])
            if journal:
                journal("flexibility", item)
            else:
                service.append(item)
    flex_credit = fsum(flex_credits)
    cash_flow = fsum(charges) - flex_credit
    recovery_cash_flow = fsum(recovery_charges) - fsum(recovery_flex)
    wear = {signal: fsum(abs(rows[index]["signals"][signal]) * hours
                        for index in range(warmup, len(rows))) * rate
            for signal, rate in rules.get("wear", {}).items()}
    terminal = {signal: {"quantity": rows[-1]["signals"][signal],
                         "rate": rate, "value": rows[-1]["signals"][signal] * rate}
                for signal, rate in rules.get("terminal", {}).items()}
    return {
        "version": rules["version"], "intervals": intervals, "owner_energy_cost": owners,
        "community_credit": credit,
        "owner_sharing_credit": {owner: credit * weight for owner, weight in allocation.items()},
        "flexibility": service,
        "flexibility_credit": flex_credit,
        **({"interval_count": len(charges), "flexibility_count": len(flex_credits)} if journal else {}),
        "operating_cash_flow_cost": cash_flow - recovery_cash_flow,
        "recovery_cash_flow_cost": recovery_cash_flow,
        "net_cost": cash_flow,
        "wear_cost": wear,
        "terminal": terminal,
        "adjusted_cost": cash_flow + fsum(wear.values()) - fsum(t["value"] for t in terminal.values()),
    }
