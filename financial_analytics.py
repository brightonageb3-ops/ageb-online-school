"""Administrator-only financial summaries. Ledger streams remain distinct."""
import csv
import io
import re
from datetime import date, timedelta
from collections import defaultdict
from flask import Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import case, or_
from sqlalchemy.exc import IntegrityError
from academic_planning import local_today, utc_boundary
from tuition_progress import payment_percent

MARKET_CATEGORIES = ("Marketplace resource receipts", "Marketplace service receipts")
CATEGORIES = ("Internet and hosting", "Teaching materials", "Marketing", "Administration", "Staff payments", "Bank fees", "Donations", "Other income", "Other expense", *MARKET_CATEGORIES)

def month_start(raw):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", raw): raise ValueError()
        d = date.fromisoformat(raw + "-01")
        if not 2000 <= d.year <= 2099: raise ValueError()
        return d
    except (ValueError, TypeError):
        abort(400, description="Choose a valid month (2000–2099).")

def shift_month(d, offset):
    y, m = divmod(d.year * 12 + d.month - 1 + offset, 12)
    return date(y, m + 1, 1)

def safe_cell(text):
    """Avoid spreadsheet formula injection with user-entered category text."""
    text = str(text).replace('\r', ' ').replace('\n', ' ').replace('\t', ' ')
    return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text

def install_financial_analytics(app, db, User, roles_required):
    m = app.extensions['ageb_models']
    Cash, Fee, Claim, Online, Bill, Pay, Grant, Agreement, Audit = (m[k] for k in (
        'CashbookEntry','Fee','PaymentClaim','OnlinePayment','PayrollBill','PayrollPayment','MarketGrant','MarketAgreement','Audit'))

    class FinanceBudget(db.Model):
        __tablename__ = 'finance_budget'
        month = db.Column(db.Date, primary_key=True)
        income_target = db.Column(db.BigInteger, nullable=False)
        expense_limit = db.Column(db.BigInteger, nullable=False)
        revision = db.Column(db.Integer, nullable=False, default=1)
        updated_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
        updated_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now(), onupdate=db.func.now())
        __table_args__ = (db.CheckConstraint('income_target>=0 AND income_target<=100000000000 AND expense_limit>=0 AND expense_limit<=100000000000', name='finance_budget_bounds'),)
    m['FinanceBudget'] = FinanceBudget

    def sum_value(column, *conditions):
        return int(db.session.query(db.func.coalesce(db.func.sum(column), 0)).filter(*conditions).scalar())
    def count_rows(model, *conditions):
        return model.query.filter(*conditions).count()
    def trend_values(column, stamp, starts, stops, *filters, utc=False):
        boundaries = [(utc_boundary(a), utc_boundary(b)) if utc else (a,b) for a,b in zip(starts,stops)]
        bucket = case(*[(stamp < end, idx) for idx, (_,end) in enumerate(boundaries)], else_=-1)
        return dict(db.session.query(bucket, db.func.sum(column)).filter(stamp >= boundaries[0][0], stamp < boundaries[-1][1], *filters).group_by(bucket).all())

    def snapshot(start):
        end=shift_month(start,1); lo,hi=utc_boundary(start),utc_boundary(end)
        # Aggregated cashbook categories, excluding voided rows. No cross-ledger addition.
        cash_conditions=(Cash.date>=start,Cash.date<end,Cash.voided.is_(False))
        categories=defaultdict(int)
        for kind,cat,amount in db.session.query(Cash.kind, Cash.category, db.func.sum(Cash.amount)).filter(*cash_conditions).group_by(Cash.kind,Cash.category).all():
            categories[(kind,cat)] += int(amount)
        income=sum(v for (k,c),v in categories.items() if k=='Income')
        expense=sum(v for (k,c),v in categories.items() if k=='Expense')
        marketplace=sum(v for (k,c),v in categories.items() if k=='Income' and c.strip().casefold() in {x.casefold() for x in MARKET_CATEGORIES})
        category_rows=sorted([(k,c,v) for (k,c),v in categories.items()],key=lambda x:(x[0],-x[2],x[1]))
        # The dates are verification dates, not bank settlement dates, and current statuses
        # reflect corrections. Sandbox and unresolved payments never enter verified figures.
        manual_filters=(Claim.status=='Verified',)
        online_filters=(Online.status=='Verified',Online.mode=='live')
        paid_filters=(Pay.voided.is_(False),)
        manual=sum_value(Claim.amount,*manual_filters,Claim.reviewed_at>=lo,Claim.reviewed_at<hi)
        online=sum_value(Online.amount,*online_filters,Online.verified_at>=lo,Online.verified_at<hi)
        payroll=sum_value(Pay.amount,*paid_filters,Pay.payment_date>=start,Pay.payment_date<end)
        net_bill=db.func.coalesce(Bill.units,0)*Bill.rate+Bill.extras-Bill.deductions
        payroll_due=sum_value(net_bill,Bill.month==start)
        bill_paid=sum_value(Pay.amount,*paid_filters,Pay.bill_id.in_(db.session.query(Bill.id).filter(Bill.month==start)))
        billed, recorded=db.session.query(db.func.coalesce(db.func.sum(Fee.amount),0), db.func.coalesce(db.func.sum(Fee.paid),0)).one()
        outstanding=sum_value(Fee.amount-Fee.paid,Fee.amount>Fee.paid)
        manual_all=sum_value(Claim.amount,*manual_filters)
        live_all=sum_value(Online.amount,*online_filters)
        sandbox=sum_value(Online.amount,Online.status=='Verified',Online.mode=='sandbox')
        # Not necessarily cash: opening credits, direct edits or historical discrepancies.
        residual=int(recorded)-manual_all-live_all-sandbox
        pending_count=count_rows(Claim,Claim.status=='Pending')
        pending_amount=sum_value(Claim.amount,Claim.status=='Pending')
        online_pending=(Online.mode=='live',Online.status.in_(['Initiating','Pending','Needs review']))
        unresolved_count=count_rows(Online,*online_pending)
        unresolved_amount=sum_value(Online.amount,*online_pending)
        # Exact normalized reference candidates only; no automated correction or deduplication.
        normalized=lambda col: db.func.upper(db.func.trim(col))
        ref=normalized(Cash.reference)
        manual_match=db.session.query(Claim.id).filter(Claim.status=='Verified', normalized(Claim.reference)==ref).exists()
        online_match=db.session.query(Online.id).filter(Online.status=='Verified',Online.mode=='live',or_(normalized(Online.reference)==ref,normalized(Online.confirmation)==ref)).exists()
        payroll_match=db.session.query(Pay.id).filter(Pay.voided.is_(False),normalized(Pay.reference)==ref).exists()
        possible_matches=count_rows(Cash,*cash_conditions,or_(manual_match,online_match,payroll_match))
        # Marketplace grant/contract values reflect authorization or proposal, not income.
        authorized=sum_value(Grant.price,Grant.status=='approved')
        authorized_count=count_rows(Grant,Grant.status=='approved',Grant.price>0)
        agreement_value=sum_value(Agreement.fee,Agreement.status.in_(['active','completed']))
        agreement_count=count_rows(Agreement,Agreement.status.in_(['active','completed']))
        starts=[shift_month(start,i) for i in range(-5,1)]; stops=[shift_month(a,1) for a in starts]
        inc=trend_values(Cash.amount,Cash.date,starts,stops,Cash.voided.is_(False),Cash.kind=='Income')
        exp=trend_values(Cash.amount,Cash.date,starts,stops,Cash.voided.is_(False),Cash.kind=='Expense')
        man=trend_values(Claim.amount,Claim.reviewed_at,starts,stops,*manual_filters,utc=True)
        onl=trend_values(Online.amount,Online.verified_at,starts,stops,*online_filters,utc=True)
        disb=trend_values(Pay.amount,Pay.payment_date,starts,stops,*paid_filters)
        trend=[dict(month=a.strftime('%Y-%m'),income=int(inc.get(i,0)),expense=int(exp.get(i,0)),manual=int(man.get(i,0)),online=int(onl.get(i,0)),payroll=int(disb.get(i,0))) for i,a in enumerate(starts)]
        budget=db.session.get(FinanceBudget,start)
        return dict(start=start,end=end-timedelta(days=1),month=start.strftime('%Y-%m'),income=income,expense=expense,net=income-expense,marketplace=marketplace,categories=category_rows,
                    manual=manual,online=online,payroll=payroll,payroll_due=payroll_due,payroll_bill_paid=bill_paid,payroll_balance=max(0,payroll_due-bill_paid),billed=int(billed),recorded=int(recorded),outstanding=outstanding,
                    percent=payment_percent(int(billed),int(recorded)),sandbox=sandbox,residual=residual,pending_count=pending_count,pending_amount=pending_amount,unresolved_count=unresolved_count,unresolved_amount=unresolved_amount,
                    possible_matches=possible_matches,authorized=authorized,authorized_count=authorized_count,agreement_value=agreement_value,agreement_count=agreement_count,trend=trend,budget=budget)

    @app.get('/admin/finance')
    @roles_required('admin')
    def finance_analytics():
        data=snapshot(month_start(request.args.get('month', local_today().strftime('%Y-%m'))))
        return render_template('finance_analytics.html', **data, today=local_today(), category_choices=CATEGORIES, market_categories=MARKET_CATEGORIES)

    @app.post('/admin/finance/budget')
    @roles_required('admin')
    def finance_budget():
        start=month_start(request.form.get('month',''))
        try:
            target=int(request.form.get('income_target','')); limit=int(request.form.get('expense_limit','')); revision=int(request.form.get('revision',''))
            if not 0<=target<=100000000000 or not 0<=limit<=100000000000 or revision<0:raise ValueError()
        except (TypeError,ValueError):abort(400,description='Enter nonnegative whole UGX targets up to 100 billion.')
        if request.form.get('confirm')!='yes':abort(400,description='Confirm the budget is a plan, not a receipt or payment.')
        old=FinanceBudget.query.filter_by(month=start).populate_existing().with_for_update().first()
        if revision!=(old.revision if old else 0):abort(400,description='The budget has changed. Reload before saving.')
        prior=f'{old.income_target}/{old.expense_limit}' if old else 'unset'
        if old:
            # Conditional update also guards against stale writes on local SQLite.
            changed=FinanceBudget.query.filter_by(month=start,revision=revision).update(dict(income_target=target,expense_limit=limit,revision=revision+1,updated_by=current_user.id),synchronize_session=False)
            if changed!=1:db.session.rollback();abort(400,description='Budget changed. Reload before saving.')
        else:db.session.add(FinanceBudget(month=start,income_target=target,expense_limit=limit,revision=1,updated_by=current_user.id))
        db.session.add(Audit(actor_id=current_user.id,action=f'Cashbook budget {start:%Y-%m}: income/expense {prior} -> {target}/{limit}'))
        try:db.session.commit()
        except IntegrityError:db.session.rollback();abort(400,description='Budget changed. Reload before saving.')
        flash('Cashbook budget saved. No payment or charge was created.','success')
        return redirect(url_for('finance_analytics',month=start.strftime('%Y-%m')))

    @app.get('/admin/finance/export.csv')
    @roles_required('admin')
    def finance_export():
        d=snapshot(month_start(request.args.get('month',local_today().strftime('%Y-%m'))))
        buf=io.StringIO(newline='');w=csv.writer(buf)
        w.writerow(['AGEB ONLINE SCHOOLS','Financial management summary',d['month'],'UGX']);w.writerow(['Current recorded statuses; do not add overlapping ledger streams. Not a bank balance or audited statement.'])
        w.writerow(['Metric','Value'])
        for key,label in [('income','Cashbook other income (month)'),('expense','Cashbook expenses (month)'),('net','Cashbook net (month)'),('marketplace','Marketplace-tagged cashbook receipts (included in other income)'),('manual','Verified manual tuition (verification month)'),('online','Verified live online tuition (verification month)'),('payroll','Payroll payments (payment month)'),('payroll_due','Payroll net bills (bill month)'),('payroll_bill_paid','Payments toward selected month bills (all dates)'),('payroll_balance','Selected month payroll remaining (all dates)'),('billed','Tuition billed (all periods)'),('recorded','Tuition recorded paid (all periods; may include sandbox and legacy credits)'),('outstanding','Tuition outstanding (all periods)'),('sandbox','Sandbox verified amount excluded from real receipt series (all periods)'),('residual','Difference between bill credits and current verified records (all periods)'),('pending_count','Pending manual claims (all periods; count)'),('pending_amount','Pending manual claims (all periods; UGX)'),('unresolved_count','Unresolved live payments (all periods; count)'),('unresolved_amount','Unresolved live payments (all periods; UGX)'),('possible_matches','Possible matching cross-ledger cashbook references (month; count)'),('authorized','Approved license fees (all periods; NOT confirmed cash)'),('agreement_value','Active/completed agreement values (all periods; NOT confirmed cash)')]:w.writerow([label,d[key]])
        b=d['budget'];w.writerow(['Cashbook income target',b.income_target if b else 'Not set']);w.writerow(['Cashbook expense limit',b.expense_limit if b else 'Not set'])
        w.writerow([]);w.writerow(['Cashbook categories (month)','Category','UGX'])
        for kind,cat,value in d['categories']:w.writerow([kind,safe_cell(cat),value])
        w.writerow([]);w.writerow(['Month','Cashbook other income','Cashbook expenses','Verified manual tuition','Verified live online tuition','Payroll payments'])
        for row in d['trend']:w.writerow([row[k] for k in ('month','income','expense','manual','online','payroll')])
        return Response(buf.getvalue(),mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename="AGEB_finance_{d["month"]}.csv"','Cache-Control':'no-store','X-Robots-Tag':'noindex'})
