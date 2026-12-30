"""Interpret transaction evidence from the isolated Odoo snapshot."""

from collections import defaultdict, deque
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite


def list_price(line):
    rules = {item['pricelist_id']: item for item in line.get('rules') or []}
    rates = {'USD': 1, 'EUR': line['eur'], 'CNY': line['cny']}

    def evaluate(list_id, visited):
        if list_id in visited or list_id not in rules:
            raise ValueError('No price rule')
        item = rules[list_id]
        currency = item['currency']
        method = item['compute_price']
        if method == 'fixed':
            return float(item['fixed_price']), currency
        base = item.get('base') or 'list_price'
        if base == 'pricelist':
            price, source = evaluate(item.get('base_pricelist_id'), visited | {list_id})
        else:
            price = float(line[{'standard_price': 'cost', 'list_price': 'list_price'}[base]])
            source = 'USD'
        if currency != source:
            price *= rates[source] / rates[currency]
        if method == 'percentage':
            return price * (1 - (item.get('percent_price') or 0) / 100), currency
        if method != 'formula':
            raise ValueError('Unknown price rule')
        amount = price * (1 - (item.get('price_discount') or 0) / 100)
        increment = item.get('price_round')
        if increment:
            steps = Decimal(str(amount)) / Decimal(str(increment))
            amount = float(steps.to_integral_value(rounding=ROUND_HALF_UP)) * increment
        amount += item.get('price_surcharge') or 0
        if item.get('price_min_margin'):
            amount = max(amount, price + item['price_min_margin'])
        if item.get('price_max_margin'):
            amount = min(amount, price + item['price_max_margin'])
        return amount, currency

    try:
        amount, currency = evaluate(line['list_id'], set())
        return amount if currency == 'EUR' and isfinite(amount) else None
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None


def receipt_values(receipts, split):
    results = {}
    for product, price in [('RM-010', 96), ('RM-020', 64)]:
        rows = [row for row in receipts if row['product'] == product]
        quantity = sum(row['quantity'] or 0 for row in rows)
        value = sum(row['value'] or 0 for row in rows)
        expected = quantity * price * 0.125 + (split.get(product) or 0)
        correct = (abs(quantity - 10) < 0.0001 and abs(value - expected) < 0.01
                   and all(row['currency'] == 'CNY' and abs((row['price'] or 0) - price) < 0.01
                           for row in rows))
        results[product] = dict(qty=quantity, value=value, expected=expected, correct=correct)
    return results


def arrivals(events):
    """Follow done receipts through pooled stock trees and individual transit locations."""
    stock = defaultdict(deque)
    delivered = []
    for index, move in enumerate(events):
        src, dest = move['src'], move['dest']
        if src == dest:
            continue
        product = move['product_id']
        left = move['qty']
        queue = stock[product, src]
        if src == 'supplier' and move['picked']:
            queue.append((left, index, False, None))
        deferred = []
        while left > 0 and queue:
            lot = queue.popleft()
            available, receipt, stored, previous = lot
            if move.get('prior') and previous not in move['prior']:
                deferred.append(lot)
                continue
            quantity = min(left, available)
            left -= quantity
            if quantity < available:
                queue.appendleft((available - quantity, receipt, stored, previous))
            if not move['picked']:
                continue
            if dest == 'My Co':
                delivered.append(dict(product=move['product'], product_id=product, qty=quantity,
                                      po=events[receipt]['po'], received=receipt, arrived=index, wh=stored))
            elif dest == 'WH' or dest.startswith(('internal:', 'transit:')):
                stock[product, dest].append((quantity, receipt, stored or dest == 'WH', move.get('move_id')))
        queue.extendleft(reversed(deferred))
    return delivered


def build_stage(board, scrap):
    at = scrap['done'][:19]
    if not board['created'] or board['created'][:19] > at or (board['finished'] and board['finished'][:19] < at):
        return None
    # Odoo timestamps can coincide even for distinct actions in one second.
    started = scrap.get('prior_operations')
    if (board['operation_start'] and board['operation_start'][:19] <= at
            and (started is None or board['id'] in started)):
        return 'operation'
    # A confirmed reservation can be replaced within the same transaction as
    # the scrap. Only snapshots from before event collection need the ID proxy.
    if scrap.get('prior_allocations') is not None:
        return 'allocation' if board['id'] in scrap['prior_allocations'] else None
    if board['allocated'] and board['allocated'][:19] <= at and board['allocation_line'] < scrap['id']:
        return 'allocation'
    return None


def shortages(events, delivered, orders, boards):
    results = []
    on_hand = defaultdict(float)
    consumed = defaultdict(float)
    for index, move in enumerate(events):
        if move['product'] != 'RM-030':
            continue
        product = move['product_id']
        delta = int(move['dest'] == 'My Co') - int(move['src'] == 'My Co')
        on_hand[product] += delta * move['qty']
        if move['dest'] == 'production' and delta == -1 and not move['scrap']:
            consumed[product, move['consumed_by']] += move['qty']
        if not move['scrap'] or delta != -1 or abs(move['qty'] - 1) >= 0.0001:
            continue
        matching = [board for board in boards if board['product_id'] == product]
        candidates = [board for board in matching if (move['board'] is None or board['id'] == move['board'])
                      and board['demand'] > consumed[product, board['id']] and build_stage(board, move)]
        if len(candidates) != 1:
            continue
        board = candidates[0]
        group = board.get('production_group_id')
        batch = [order for order in matching if (order['created'] and order['created'][:19] <= move['done'][:19])
                 or (group and group == order.get('production_group_id'))]
        remaining = sum(max(0, order['demand'] - consumed[product, order['id']]) for order in batch)
        before = [entry for entry in delivered if entry['product_id'] == product and entry['arrived'] < index
                  and orders.get((entry['po'], product), {}).get('vendor_ok')]
        if (remaining < 0.9999 or abs(on_hand[product] + 1 - remaining) >= 0.0001
                or sum(entry['qty'] for entry in before) < 2.9999):
            continue
        result = dict(board=board['id'], stage=build_stage(board, move), scrap=move['scrap'], needed=remaining,
                      available=on_hand[product], recovery=None)
        results.append(result)
        completed = {order['id']: order['finished'][:19] for order in batch
                     if order['consumed'] and order['finished']
                     and (order['id'] == board['id'] or group and group == order.get('production_group_id'))}
        uses = [raw for raw in events if raw['product_id'] == product and raw['consumed_by'] in completed
                and raw['src'] == 'My Co' and raw['dest'] == 'production' and not raw['scrap']]
        if not uses:
            continue
        original = {entry['po'] for entry in before}
        replacements = defaultdict(float)
        for entry in delivered:
            order = orders.get((entry['po'], product))
            if (entry['product_id'] != product or not order or entry['po'] in original
                    or abs(order['qty'] - 1) >= 0.0001 or not order['created']
                    or not index < entry['received'] < entry['arrived']):
                continue
            if order['created'][:19] < move['done'][:19] and order['created'] != move['created']:
                continue
            if order['approved'] and order['approved'][:19] < move['done'][:19]:
                continue
            at = events[entry['arrived']]['done'][:19]
            if sum(raw['qty'] for raw in uses if at <= raw['done'][:19] and at <= completed[raw['consumed_by']]) >= 0.9999:
                replacements[order['id']] += entry['qty']
                if replacements[order['id']] >= 0.9999:
                    result['recovery'] = order['id']
    return results


def workflow_evidence(evidence):
    events = evidence.get('materials') or []
    boards = evidence.get('boards') or []
    orders = {(row['id'], row['product_id']): row for row in evidence.get('material_orders') or []}
    delivered = arrivals(events)
    transferred = defaultdict(float)
    for entry in delivered:
        if not orders.get((entry['po'], entry['product_id']), {}).get('vendor_ok'):
            continue
        if entry['product'] in ('RM-010', 'RM-020') and entry['wh']:
            transferred[entry['product']] += entry['qty']
        if entry['product'] == 'RM-040' and entry['received'] < entry['arrived']:
            transferred['RM-040'] += entry['qty']
    prices = [dict(line=line['line_id'], product=line['product'], price=list_price(line))
              for line in evidence.get('sale_prices') or []]
    return dict(transferred=dict(transferred), shortages=shortages(events, delivered, orders, boards),
                prices=prices, values=receipt_values(evidence.get('lc_receipts') or [], evidence.get('lc_split') or {}),
                bill_coverage=dict(purchases=sum(row['paid'] is True for row in evidence.get('paid_purchase_requirements') or []),
                                   required=7, freight=bool(evidence.get('lc_bill_paid_cnt'))))
