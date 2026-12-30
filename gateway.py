"""Optional Pesapal hosted checkout. Disabled until merchant configuration exists."""
import json, os, uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import click
from sqlalchemy.exc import IntegrityError
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from parent_scope import selected_child
BASES={"sandbox":"https://cybqa.pesapal.com/pesapalv3/api/","live":"https://pay.pesapal.com/v3/api/"}
HOSTS={"sandbox":"cybqa.pesapal.com","live":"pay.pesapal.com"}
class GatewayError(Exception): pass
def mode():
    selected=os.environ.get("PESAPAL_MODE","disabled").lower()
    return selected if selected in BASES else "disabled"
def public_url():
    val=os.environ.get("AGEB_PUBLIC_URL","https://ageb-online-school.onrender.com").rstrip("/")
    parsed=urlsplit(val)
    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment or parsed.path: raise GatewayError("Set a public HTTPS origin.")
    return val
def enabled():
    return mode() in BASES and (mode()!="sandbox" or os.environ.get("AGEB_SANDBOX_DATABASE")=="1") and all(os.environ.get(k) for k in ("PESAPAL_CONSUMER_KEY","PESAPAL_CONSUMER_SECRET","PESAPAL_IPN_ID"))
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
def call_api(path,payload=None,token=None):
    if mode() not in BASES: raise GatewayError("Gateway disabled.")
    headers={"Accept":"application/json","Content-Type":"application/json"}
    if token: headers["Authorization"]="Bearer "+token
    try:
        req=Request(BASES[mode()]+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers,method="POST" if payload is not None else "GET")
        with build_opener(NoRedirect()).open(req,timeout=12) as response:
            if urlsplit(response.geturl()).hostname!=HOSTS[mode()]: raise GatewayError("Unexpected API host.")
            result=json.loads(response.read(1_000_000))
        if not isinstance(result,dict) or str(result.get("status"))!="200": raise GatewayError("Provider did not accept the request.")
        return result
    except Exception as exc:
        raise GatewayError("Payment provider could not be reached or did not accept the request.") from exc
def token():
    result=call_api("Auth/RequestToken",{"consumer_key":os.environ.get("PESAPAL_CONSUMER_KEY",""),"consumer_secret":os.environ.get("PESAPAL_CONSUMER_SECRET","")})
    if not result.get("token"): raise GatewayError("Provider authentication failed.")
    return result["token"]
def safe_checkout(url,current_mode):
    try:
        p=urlsplit(url)
        return p.scheme=="https" and p.hostname==HOSTS[current_mode] and p.port in (None,443) and p.username is None and p.password is None
    except (ValueError,TypeError,KeyError): return False
def create_order(ref,amount,email):
    base=public_url()
    return call_api("Transactions/SubmitOrderRequest",{"id":ref,"currency":"UGX","amount":amount,"description":"AGEB ONLINE SCHOOLS tuition","callback_url":base+"/payments/pesapal/callback","cancellation_url":base+"/tuition/payments","notification_id":os.environ["PESAPAL_IPN_ID"],"billing_address":{"email_address":email,"country_code":"UG"}},token())
def provider_status(tracking):
    return call_api("Transactions/GetTransactionStatus?"+urlencode({"orderTrackingId":tracking}),token=token())

def install_gateway(app,db,User,roles_required,csrf):
    models=app.extensions["ageb_models"];Fee,ParentLink,Audit,PaymentClaim=models["Fee"],models["ParentLink"],models["Audit"],models["PaymentClaim"]
    class OnlinePayment(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        fee_id=db.Column(db.Integer,db.ForeignKey("fee.id"),nullable=False)
        payer_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        reference=db.Column(db.String(50),nullable=False,unique=True)
        tracking_id=db.Column(db.String(120),unique=True)
        checkout_url=db.Column(db.String(1500))
        mode=db.Column(db.String(10),nullable=False)
        amount=db.Column(db.Integer,nullable=False)
        status=db.Column(db.String(25),nullable=False,default="Initiating")
        confirmation=db.Column(db.String(120),unique=True)
        verified_at=db.Column(db.DateTime)
        created=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        fee=db.relationship(Fee)
        payer=db.relationship(User)
    models["OnlinePayment"]=OnlinePayment
    def allowed(fee):
        return current_user.role=="admin" or (current_user.role=="learner" and fee.learner_id==current_user.id and app.extensions["ageb_admission_bill_allowed"](current_user,fee)) or (current_user.role=="parent" and fee.learner.role=="learner" and fee.learner.active and fee.learner.approved and db.session.get(ParentLink,(current_user.id,fee.learner_id)) is not None)
    def audit(action,payer_id): db.session.add(Audit(actor_id=payer_id,action=action))
    @app.context_processor
    def context():
        return dict(online_payment_enabled=enabled(),online_payment_mode=mode())
    @app.post("/tuition/checkout")
    @roles_required("learner","parent")
    def online_checkout():
        _, child = selected_child(User, ParentLink)
        if not enabled() or (not current_user.approved and mode()!="live"): abort(400,description="Live online checkout is not configured.")
        try: fid=int(request.form.get("fee_id",""));amount=int(request.form.get("amount",""))
        except ValueError: abort(400)
        fee=Fee.query.filter_by(id=fid).with_for_update().first_or_404()
        if not allowed(fee) or (child and fee.learner_id != child.id): abort(403)
        if not 0<amount<=fee.amount-fee.paid: abort(400,description="Enter a valid outstanding amount.")
        if PaymentClaim.query.filter_by(fee_id=fid,status="Pending").first(): abort(400,description="Resolve pending manual references first.")
        pending=OnlinePayment.query.filter_by(fee_id=fid).filter(OnlinePayment.status.in_(["Initiating","Pending","Needs review"])).first()
        if pending:
            if pending.payer_id==current_user.id and pending.mode==mode() and pending.status=="Pending" and pending.checkout_url and safe_checkout(pending.checkout_url,pending.mode): return redirect(pending.checkout_url)
            abort(400,description="An unresolved online payment already exists. Ask the school to reconcile it before retrying.")
        p=OnlinePayment(fee_id=fid,payer_id=current_user.id,reference="AGEB-"+uuid.uuid4().hex,mode=mode(),amount=amount,status="Initiating")
        db.session.add(p);db.session.commit()
        try:
            result=create_order(p.reference,p.amount,current_user.email)
            track=result.get("order_tracking_id","");checkout=result.get("redirect_url","")
            if result.get("merchant_reference")!=p.reference or not isinstance(track,str) or not 0<len(track)<=120 or not safe_checkout(checkout,p.mode): raise GatewayError("Unexpected order response.")
            p.tracking_id=track;p.checkout_url=checkout;p.status="Pending";db.session.commit()
            return redirect(checkout)
        except GatewayError:
            p.status="Needs review";db.session.commit()
            flash("Checkout could not be confirmed. Do not pay again until the school has checked the order.","danger")
            return redirect(url_for("tuition_payments", child=child.id if child else None))
    def reconcile(ref,tracking):
        if not enabled() or not ref or len(ref)>50 or not tracking or len(tracking)>120: return False
        known=OnlinePayment.query.filter_by(reference=ref,tracking_id=tracking,mode=mode()).first()
        if not known:return False
        try: result=provider_status(tracking)
        except GatewayError:return False
        # Serialize against checkout/manual ledger paths on the same fee first.
        # Recheck the persisted order under lock after the network call.
        fee=Fee.query.filter_by(id=known.fee_id).populate_existing().with_for_update().first()
        if not fee: db.session.rollback();return False
        p=OnlinePayment.query.filter_by(id=known.id,reference=ref,tracking_id=tracking,mode=mode()).populate_existing().with_for_update().first()
        if not p:db.session.rollback();return False
        try:
            amount=Decimal(str(result.get("amount"))); code=int(result.get("status_code"))
        except (InvalidOperation,ValueError,TypeError): return False
        if not amount.is_finite() or amount!=Decimal(p.amount) or result.get("currency")!="UGX" or result.get("merchant_reference")!=p.reference: return False
        desc=str(result.get("payment_status_description","")).upper()
        if code==1 and desc=="COMPLETED":
            confirmation=result.get("confirmation_code","")
            if not isinstance(confirmation,str) or not 0<len(confirmation)<=120:return False
            if p.status=="Verified": return p.confirmation==confirmation
            if p.status=="Reversed":return False
            # A verified amount that exceeds the current balance requires reconciliation.
            if OnlinePayment.query.filter(OnlinePayment.confirmation==confirmation,OnlinePayment.id!=p.id).first():return False
            changed=Fee.query.filter(Fee.id==p.fee_id,Fee.paid+p.amount<=Fee.amount).update({Fee.paid:Fee.paid+p.amount},synchronize_session=False)
            if changed!=1:
                p.status="Needs review";db.session.commit();return False
            p.confirmation=confirmation;p.verified_at=datetime.now(timezone.utc).replace(tzinfo=None);p.status="Verified"
            audit(f"Online tuition payment {p.id} verified by provider",p.payer_id)
        elif code==3 and desc=="REVERSED":
            if p.status=="Reversed":return True
            if p.status=="Verified":
                changed=Fee.query.filter(Fee.id==p.fee_id,Fee.paid>=p.amount).update({Fee.paid:Fee.paid-p.amount},synchronize_session=False)
                if changed!=1:return False
            p.status="Reversed";audit(f"Online tuition payment {p.id} reversed by provider",p.payer_id)
        elif code==2 and desc=="FAILED":
            if p.status not in ("Verified","Reversed"):p.status="Failed"
        elif code==0 and desc=="INVALID":pass
        else:return False
        try: db.session.commit()
        except IntegrityError:
            # A confirmation may have been used by another concurrent order.
            # Roll back both the payment status and the ledger write.
            db.session.rollback();return False
        return True
    @app.route("/payments/pesapal/ipn",methods=["POST","GET"])
    @csrf.exempt
    def gateway_ipn():
        data=request.get_json(silent=True) or request.values
        if not hasattr(data,"get"):abort(400)
        ref=str(data.get("OrderMerchantReference",""));track=str(data.get("OrderTrackingId",""));notification=str(data.get("OrderNotificationType",""))
        ok=notification=="IPNCHANGE" and reconcile(ref,track)
        return {"orderNotificationType":"IPNCHANGE","orderTrackingId":track,"orderMerchantReference":ref,"status":200 if ok else 500},200 if ok else 500
    @app.get("/payments/pesapal/callback")
    def gateway_callback():
        if request.args.get("OrderNotificationType")=="CALLBACKURL":
            reconcile(request.args.get("OrderMerchantReference",""),request.args.get("OrderTrackingId",""))
        if current_user.is_authenticated and current_user.role in ("learner","parent"):
            flash("Check the payment status below. A receipt appears only after verification.","info")
            return redirect(url_for("tuition_payments"))
        return redirect(url_for("login"))
    @app.post("/tuition/online/<int:pid>/refresh")
    @roles_required("admin","learner","parent")
    def refresh_online(pid):
        p=db.get_or_404(OnlinePayment,pid)
        if not allowed(p.fee):abort(403)
        if p.tracking_id and reconcile(p.reference,p.tracking_id):flash("Provider status checked.","success")
        else:flash("Could not confirm payment. Contact the school; do not pay again.","warning")
        return redirect(url_for("online_review" if current_user.role=="admin" else "tuition_payments"))
    @app.get("/admin/online-payments")
    @roles_required("admin")
    def online_review():
        return render_template("online_review.html",payments=OnlinePayment.query.order_by(OnlinePayment.id.desc()).limit(300).all(),
            gateway_checks=[("Merchant mode selected",mode() in BASES),("Merchant credentials configured",all(os.environ.get(k) for k in ("PESAPAL_CONSUMER_KEY","PESAPAL_CONSUMER_SECRET"))),("Notification registration configured",bool(os.environ.get("PESAPAL_IPN_ID"))),("Sandbox isolation or live mode",mode()=="live" or (mode()=="sandbox" and os.environ.get("AGEB_SANDBOX_DATABASE")=="1"))])
    @app.get("/tuition/online-receipt/<int:pid>")
    @roles_required("admin","learner","parent")
    def online_receipt(pid):
        p=db.get_or_404(OnlinePayment,pid)
        if not allowed(p.fee):abort(403)
        if p.status!="Verified":abort(404)
        return render_template("online_receipt.html",payment=p)
    @app.cli.command("register-payment-ipn")
    def register_ipn():
        """Register callback URL after merchant keys and HTTPS host are configured."""
        if mode() not in BASES or not os.environ.get("PESAPAL_CONSUMER_KEY") or not os.environ.get("PESAPAL_CONSUMER_SECRET"):raise click.ClickException("Configure merchant mode and keys securely first.")
        try:
            result=call_api("URLSetup/RegisterIPN",{"url":public_url()+"/payments/pesapal/ipn","ipn_notification_type":"POST"},token())
            if not result.get("ipn_id"):raise GatewayError("No registration ID.")
            click.echo("Set PESAPAL_IPN_ID to the returned ID in your secure environment: "+str(result["ipn_id"]))
        except GatewayError:raise click.ClickException("IPN registration failed; check credentials and provider dashboard.")
