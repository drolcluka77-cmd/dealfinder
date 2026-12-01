"""Finančne projekcije: razvoj stanovanj/hiš in butični wellness hotel.

Izračuni so deterministični (brez AI), da so številke preverljive. Vsi vnosi
imajo privzete vrednosti, ki jih v portalu prepišeš za vsak projekt.
"""
import re

# (ključ, oznaka, privzeto, enota)
DEV_INPUTS = [
    ("land_price", "Cena zemljišča", 250000, "€"),
    ("land_costs_pct", "Davki in stroški nakupa", 4, "%"),
    ("gfa_m2", "Bruto tlorisna površina (BTP)", 2400, "m²"),
    ("net_ratio", "Delež neto prodajne površine", 78, "%"),
    ("avg_unit_m2", "Povprečna velikost enote", 70, "m²"),
    ("build_cost_m2", "Gradnja na m² BTP", 1450, "€/m²"),
    ("soft_pct", "Projekti, nadzor, dovoljenja (od gradnje)", 12, "%"),
    ("utility_fee", "Komunalni prispevek in priključki", 120000, "€"),
    ("contingency_pct", "Rezerva za nepredvideno", 7, "%"),
    ("sale_price_m2", "Prodajna cena na neto m²", 3600, "€/m²"),
    ("sales_cost_pct", "Prodaja in trženje", 3, "%"),
    ("months", "Trajanje projekta", 30, "mesecev"),
    ("loan_ltc_pct", "Kredit (delež stroškov)", 60, "%"),
    ("interest_pct", "Obrestna mera", 6.5, "%"),
    ("target_margin_pct", "Ciljni dobiček na stroške", 18, "%"),
]

HOTEL_INPUTS = [
    ("purchase_price", "Nakupna cena", 450000, "€"),
    ("purchase_costs_pct", "Davki in stroški nakupa", 4, "%"),
    ("gfa_m2", "Površina objekta", 900, "m²"),
    ("renovation_m2", "Prenova na m²", 1300, "€/m²"),
    ("rooms", "Število sob", 16, ""),
    ("ffe_per_room", "Oprema na sobo (FF&E)", 18000, "€"),
    ("wellness_capex", "Wellness (savne, bazen)", 250000, "€"),
    ("pre_opening", "Stroški pred odprtjem", 60000, "€"),
    ("adr", "Povprečna cena sobe na noč (ADR)", 160, "€"),
    ("occupancy_pct", "Zasedenost", 58, "%"),
    ("other_rev_pct", "Ostali prihodki (wellness, F&B) od sob", 40, "%"),
    ("gop_margin_pct", "GOP marža", 32, "%"),
    ("fixed_pct", "Fiksni stroški (zavarovanje, NUSZ, upravljanje)", 8, "%"),
    ("growth_pct", "Letna rast NOI", 2, "%"),
    ("hold_years", "Obdobje držanja", 7, "let"),
    ("exit_cap_pct", "Izstopna kapitalizacijska stopnja", 7.5, "%"),
    ("loan_ltc_pct", "Kredit (delež investicije)", 50, "%"),
    ("interest_pct", "Obrestna mera", 6, "%"),
    ("amort_years", "Doba odplačila", 20, "let"),
]

MODELS = {"razvoj": ("Razvoj (stanovanja / hiše)", DEV_INPUTS), "hotel": ("Butični wellness hotel", HOTEL_INPUTS)}


def defaults(model):
    return {k: d for k, _, d, _ in MODELS[model][1]}


def parse_num(v):
    """'250.000', '250000', '1.234,5', '6,5', '1234.5' -> float (None, če ni število)"""
    if v in (None, ""):
        return None
    s = str(v).replace(" ", "").replace("€", "").replace("%", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_inputs(model, form):
    out = defaults(model)
    for k in out:
        v = form.get(k)
        if v not in (None, ""):
            n = parse_num(v)
            if n is not None:
                out[k] = n
    return out


def irr(flows, lo=-0.99, hi=10.0):
    def npv(r):
        return sum(cf / (1 + r) ** t for t, cf in enumerate(flows))
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2, 4)


def calc_dev(i):
    p = lambda k: i[k] / 100  # noqa: E731
    land = i["land_price"] * (1 + p("land_costs_pct"))
    build = i["gfa_m2"] * i["build_cost_m2"]
    soft = build * p("soft_pct")
    contingency = (build + soft) * p("contingency_pct")
    before_fin = land + build + soft + i["utility_fee"] + contingency
    loan = before_fin * p("loan_ltc_pct")
    financing = loan * p("interest_pct") * i["months"] / 12 * 0.55   # povprečna črpanost ~55 %
    total = before_fin + financing
    nsa = i["gfa_m2"] * p("net_ratio")
    revenue = nsa * i["sale_price_m2"]
    sales = revenue * p("sales_cost_pct")
    profit = revenue - sales - total
    equity = total - loan
    roe = profit / equity if equity else None
    yrs = i["months"] / 12
    # rezidualna vrednost zemljišča pri ciljni marži
    max_total = (revenue - sales) / (1 + p("target_margin_pct"))
    residual = (max_total - (total - land)) / (1 + p("land_costs_pct"))
    return {
        "Zemljišče s stroški": land, "Gradnja": build, "Projekti in dovoljenja": soft,
        "Komunala": i["utility_fee"], "Rezerva": contingency, "Financiranje": financing,
        "Skupaj stroški": total, "Neto prodajna površina (m²)": nsa,
        "Število enot (ocena)": nsa / i["avg_unit_m2"] if i["avg_unit_m2"] else None,
        "Prihodki od prodaje": revenue, "Stroški prodaje": sales, "Dobiček": profit,
        "Dobiček na stroške": profit / total if total else None,
        "Dobiček na prihodke": profit / revenue if revenue else None,
        "Kredit": loan, "Lastni kapital": equity, "Donos na kapital (ROE)": roe,
        "Letni donos na kapital": ((1 + roe) ** (1 / yrs) - 1) if roe is not None and roe > -1 and yrs else None,
        "Najvišja cena zemljišča pri ciljni marži": residual,
        "Strošek na neto m²": total / nsa if nsa else None,
    }


def calc_hotel(i):
    p = lambda k: i[k] / 100  # noqa: E731
    capex = (i["purchase_price"] * (1 + p("purchase_costs_pct")) + i["gfa_m2"] * i["renovation_m2"]
             + i["rooms"] * i["ffe_per_room"] + i["wellness_capex"] + i["pre_opening"])
    rooms_rev = i["rooms"] * i["adr"] * 365 * p("occupancy_pct")
    revenue = rooms_rev * (1 + p("other_rev_pct"))
    gop = revenue * p("gop_margin_pct")
    noi = gop - revenue * p("fixed_pct")
    loan = capex * p("loan_ltc_pct")
    r, n = p("interest_pct"), int(i["amort_years"])
    debt_service = loan * r / (1 - (1 + r) ** -n) if r and n else (loan / n if n else 0)
    equity = capex - loan
    years = max(1, int(i["hold_years"]))
    flows, bal, nois = [-equity], loan, []
    for y in range(1, years + 1):
        noi_y = noi * (1 + p("growth_pct")) ** (y - 1)
        nois.append(noi_y)
        interest = bal * r
        bal -= max(0, debt_service - interest)
        flows.append(noi_y - debt_service)
    exit_value = nois[-1] * (1 + p("growth_pct")) / p("exit_cap_pct") if i["exit_cap_pct"] else 0
    flows[-1] += exit_value - max(0, bal)
    moic = (sum(flows[1:]) / equity) if equity else None
    return {
        "Skupna investicija": capex, "Prihodki od sob (1. leto)": rooms_rev, "Skupni prihodki (1. leto)": revenue,
        "RevPAR": i["adr"] * p("occupancy_pct"), "GOP": gop, "NOI (1. leto)": noi,
        "Donos na investicijo (NOI / investicija)": noi / capex if capex else None,
        "Investicija na sobo": capex / i["rooms"] if i["rooms"] else None,
        "Kredit": loan, "Letni obrok kredita": debt_service, "Lastni kapital": equity,
        "Pokritje dolga (DSCR)": noi / debt_service if debt_service else None,
        "Denarni tok za lastnika (1. leto)": noi - debt_service,
        "Izstopna vrednost": exit_value, "IRR lastnega kapitala": irr(flows),
        "Večkratnik kapitala": moic,
    }


def calc(model, inputs):
    return calc_dev(inputs) if model == "razvoj" else calc_hotel(inputs)


PCT_KEYS = ("na stroške", "na prihodke", "ROE", "Letni donos", "Donos na investicijo", "IRR")


def fmt(key, v):
    if v is None:
        return "–"
    if any(k in key for k in PCT_KEYS):
        return f"{v * 100:.1f} %"
    if "DSCR" in key or "Večkratnik" in key:
        return f"{v:.2f}×"
    if "(m²)" in key or "Število" in key:
        return f"{v:,.0f}".replace(",", ".")
    return f"{v:,.0f} €".replace(",", ".")
