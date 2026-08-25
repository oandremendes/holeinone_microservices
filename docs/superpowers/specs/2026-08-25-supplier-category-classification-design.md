# Supplier categories & invoice-type classification — design

Date: 2026-08-25
Status: **design approved in chat 2026-08-25; implementation not started.**
Repos: `addons-hio/hio_purchase_management` (main), `invoice_classification`
(extraction profile), QA_Faturas (none — visibility only, later).

## Problem (owner's words)

Four things need isolating: (1) beverage suppliers whose stock must be
current for the monthly count (Soares…); (2) suppliers of tracked goods
counted at least yearly (glasses, mint — incl. rare drink purchases at
Lidl); (3) restaurants/hotels/renting tracked as pure expenses, never
PO→Stock→INV; (4) Plate, whose food we resell and whose bills must stay
ITEMIZED to reconcile purchases against sales. `invoice_type` today is
inferred by the webhook — a workaround from the Parseur/DocuPipe era to
route documents to the right channel — and needs a proper home.

## Current state (verified 2026-08-25 on prod snapshot)

- Pipeline sends `invoice_type='beverage'` for everything except Makro
  (`odoo_send.py`): 798 claude records over **120 vendors** typed
  beverage, including restaurants, hotels, bank fees, a notary.
- The webhook trusts the payload; default `'beverage'` — the worst
  default (gates the record, pollutes stock).
- `import.ocr.match.partner.invoice_type` (per-partner default) already
  exists, is already correct for the 12 mapped partners, and is
  **consumed nowhere** — abandoned scaffolding for exactly this design.
- Type drives real flow differences: beverage/makro get reconciliation
  gate + PO matching; ticket/expense skip both.
- Coverage: 131 distinct vendors, 12 partner mappings, 399 invoices with
  no partner mapping at all.

## Decisions (owner-confirmed)

1. Five category values, replacing the current four:
   `beverage` · `stock` (trackable goods) · `resale_food` · `expense` ·
   `makro` (kept as its own channel). `ticket` retires → `expense`.
2. **The partner owns the category.** `match.partner.invoice_type` is
   the single source of truth, edited in Odoo (partner-match wizard
   gains the picker, so a new supplier is classified exactly once, at
   first contact).
3. Webhook: when the partner resolves, its category **overrides** the
   payload; the payload field remains only as a bootstrap hint for
   never-seen vendors, and its default flips `beverage` → `expense`.
4. Pipeline stops guessing (`odoo_send` drops the field; keeps `makro`
   during transition). Its supplier registry keeps naming, validation
   quirks and the **extraction profile**: full itemization for
   `resale_food`; the meal-collapse (Despesa Refeição 6/13/23%) applies
   only to `expense` restaurants. Without this, a Plate invoice would be
   flattened and the purchased-vs-sold reconciliation impossible.
5. Gate follows category: reconciliation gate stays on beverage+makro
   only. `stock` is checked by the yearly count; `resale_food` by the
   sales reconciliation (a future report, not a gate); `expense` is
   inert.
6. Mixed baskets (drinks at Lidl) are a **line** problem: category sets
   the default channel; product matching can route stocked lines later
   (Makro is the precedent). Until then the per-invoice override field
   stays editable for the rare case.
7. Owner answers: (a) tracked goods are stockable/consumable products in
   Odoo from day one (any non-stockable is a data error to fix);
   (b) purchased-vs-sold for Plate is set up later, in Odoo;
   (c) **only Plate is resale** — Butchers, Sushimishi, Gustozza and every
   other restaurant are staff meals → `expense`. **Plate is the business
   name of Sofian**: one supplier, two vendor-name variants; both must
   resolve to the same partner, category `resale_food`.

## Plan

### Phase 1 — Odoo (`hio_purchase_management`)
- Extend both selections (`import.ocr.invoice`, `import.ocr.match.partner`)
  with `stock` and `resale_food`; migration maps `ticket` → `expense`
  everywhere (2 partner rows, historical invoices).
- Webhook `_process_invoice`: after partner prematch resolves, set
  `invoice_type` from `match_partner.invoice_type`; payload fallback
  default becomes `expense`.
- Gate/PO conditions unchanged (`in ('beverage','makro')`).
- Tests: partner override beats payload; unknown vendor lands `expense`;
  ticket migration; gate untouched for stock/resale_food/expense.

### Phase 2 — classification session (one-time, with owner)
- Seed `match.partner` rows + categories for the ~131 vendors from the
  appendix below (owner confirms the `?` marks); doubles as fixing the
  399 partner-less invoices.
- Recompute `invoice_type` on all pending records from their partner
  (`done`/`donewarning` untouched).

### Phase 3 — pipeline (`invoice_classification`)
- `odoo_send`: stop sending `invoice_type` except `makro`.
- Supplier registry gains the extraction profile flag; Plate extracts
  fully itemized; meal-collapse restricted to expense restaurants.
- README updates in the same commits.

### Phase 4 — later (out of scope now)
- Purchased-vs-sold report for Plate in Odoo (owner sets up).
- Line-level routing for mixed baskets driven by product matching.

## Appendix — proposed vendor classification (owner to confirm `?`)

**beverage (13)**: Soares, Teófilo, Novadis, Justdrinks, Garcias, Águia,
JMV, Overseas, Absolutly Vintage, Sumol+Compal, Winecastle, Garrafeira
Nacional, Marina?

**stock (17)**: Lidl, Spar, Intermarché, Continente, Pingo Doce, Auchan,
Oriental Shopping, Semino Shopping, Golden Marina, Negócio da China,
Yuanhua, Chengzongfei, Quarteira Shopping?, Sulcones, Mourapão?,
Prosa Aromáticas, Delta?

**resale_food (1)**: Plate (= Sofian — same supplier under its business
name; map both vendor-name variants to this partner).

**makro (1)**: Makro (incl. makro_gas).

**expense (everything else, ~99)**: restaurants/staff meals (Reichurrasco,
Pizza Hut, McDonald's, American Smash, Grazie Mille, Gustozza, Sushimishi,
Taberna Modesto, Butchers, Azeitona?, Beiramar?, Império?…),
hotels (Ibis, Novotel), fuel (Galp, BP, Cepsa, Moeve, Repsol ×2, Tfuel,
Rubis), utilities/contracts (NOS, Inframoura, Hidroquarteirense, CML,
Alparques), services (Securitas, Grenke, BCP, SPAutores, Notário
Vilamoura, Plataforma Legal, Matemativerso?, Gabarito?, Apaisagem,
Equipa Aluguer, Extinlume, Matchpoint?), retail/equipment (Ikea, Leroy,
Maxmat, Worten, Rádio Popular, Fnac, Decathlon, Staples, Papelnet, Tiger,
Partyland, Norauto, Algarage, Turinox, CIN, Quimimac, Plascampo,
Ferroarte), CAPEX-flagged (Mscar 135k€ vehicle, Atlântida Metar?),
food-adjacent to confirm (Robalo?, Passarinho?, Abadia Rural?,
Estrela Guia?, Gilda da Silva?, Constantino?, Armindo Barros?,
Nicolau Rosa?, Colaço e Medeiros?, Carrasquinho?, Zembe?, Kodis?,
Litorprodutos?, Bejalar?, Jmsi?, Nortel?, Treebuto?, Requinte Favorável?,
Palma Palma?, Constamarina?, Adomarinho?, Montalgarve?), pharmacies/
drogarias (Farmácia Santos Pinto, Drogaria Moderna, Drogaria Semino),
misc (A4 Tabacaria, News, Brisatoll, Primark, Nif503769959,
Nif504203630, Nif514327596).

`?` = my best guess is the listed category but the vendor is ambiguous
(several may be food/ingredient suppliers that belong in `stock`).

## Decision log

- 2026-08-25: design discussed and approved in chat (5 categories,
  partner-owned classification, expense default, ticket retired, only
  Plate resale). Implementation awaits owner's go after appendix review.
- 2026-08-25 (later): implemented (addons-hio 2bf8e4c/920f17b/fa72855 +
  pipeline/tools commits). Open tension "gate vs e-Fatura lag" resolved by
  the owner: the gate becomes NON-BLOCKING with a safeguard — process
  beverage/makro without a reconciliation line only when the QR buyer NIF
  equals the company VAT (`reconciliation_pending` flag until the ATCUD
  recheck links it); credit notes typed from the QR doc type (payload
  `doc_type`). Late/missed invoices ride the installed
  `sh_all_in_one_backdate_adv` module (PO/receipt/bill dated from
  `date_order` = QR emission date); goods already absorbed by a stock
  count still need a compensating adjustment — backdating fixes dates,
  not quantities.
