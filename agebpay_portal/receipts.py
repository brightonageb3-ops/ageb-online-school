"""Immutable receipt identity and invoice totals as of verification.

Only records authorized for a specific organization may be snapshotted by the
caller. No bank settlement or actual payment-date claim is inferred here.
"""
from datetime import timezone, timedelta

EAT=timezone(timedelta(hours=3))

def receipt_snapshot(org,bill,entry,previous_paid):
    person=bill.customer
    if bill.org_id!=org.id or (person is not None and person.org_id!=org.id):
        raise ValueError('Receipt organization and billing record do not match.')
    if org.kind=='school' and (person is None or not person.learner_ref):
        raise ValueError('School receipts require a registered learner and admission reference.')
    total=previous_paid+entry.amount
    if not 0<=previous_paid<total<=bill.amount:
        raise ValueError('Invalid receipt amount or invoice balance.')
    return {
        'version':1,'organization_name':org.name,'organization_kind':org.kind,
        'organization_code':org.code,'merchant_code':org.merchant_code,
        'person_name':person.name if person else None,'person_code':person.code if person else None,
        'learner_ref':person.learner_ref if person else None,
        'invoice_number':bill.number,'billing_period':bill.period,'description':bill.description,
        'invoice_amount':bill.amount,'previous_paid':previous_paid,'amount':entry.amount,
        'total_paid':total,'remaining':bill.amount-total,'currency':'UGX'
    }

def eat_time(value):
    if value is None:return 'Not available'
    if value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
    return value.astimezone(EAT).strftime('%d %b %Y, %H:%M EAT')
