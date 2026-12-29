"""School-side AGEB Pay control centre; no financial data or credentials cross the bridge."""
import hashlib,hmac,json,os,re,secrets,time
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError
from flask import abort,render_template,request
from flask_login import current_user

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def configuration():
    origin=os.getenv('AGEB_PAY_PORTAL_URL','').strip().rstrip('/')
    key=os.getenv('AGEB_PAY_BRIDGE_KEY','')
    try:
        u=urlsplit(origin)
        if (u.scheme!='https' or not u.hostname or not re.fullmatch(r'[a-zA-Z0-9.-]+',u.hostname)
            or not '.' in u.hostname or u.username or u.password or u.port not in (None,443)
            or u.path or u.query or u.fragment or len(key)<32):return None
    except ValueError:return None
    return origin,key

def exchange(config,path,data):
    origin,key=config
    raw=json.dumps(data,separators=(',',':')).encode()
    stamp=str(int(time.time()));nonce=secrets.token_hex(16)
    sig=hmac.new(key.encode(),'\n'.join(['POST',path,stamp,nonce,hashlib.sha256(raw).hexdigest()]).encode(),hashlib.sha256).hexdigest()
    req=Request(origin+path,data=raw,headers={'Content-Type':'application/json','X-AGEB-Time':stamp,'X-AGEB-Nonce':nonce,'X-AGEB-Signature':sig},method='POST')
    try:
        with build_opener(NoRedirect()).open(req,timeout=12) as res:
            buf=res.read(131073)
            if len(buf)>131072:raise ValueError()
            result=json.loads(buf)
        if not isinstance(result,dict) or result.get('live_payments') is not False:raise ValueError()
        return result
    except (URLError,HTTPError,ValueError,OSError):
        return None

def sanitized_status(data,selected):
    if not data:return None
    if selected:
        if type(data.get('linked')) is not bool or data.get('status') not in ('pending','approved','suspended','not linked'):return None
        return dict(linked=data['linked'],status=data['status'])
    if not all(type(data.get(k)) is int and 0<=data[k]<=100000000 for k in ('organizations','approved','network_linked')):return None
    return {k:data[k] for k in ('organizations','approved','network_linked')}

def sanitized_roster(data):
    if not data:return None
    rows=data.get('organizations')
    if not isinstance(rows,list) or len(rows)>200:return None
    for r in rows:
        if (not isinstance(r,dict) or not isinstance(r.get('code'),str) or not re.fullmatch(r'APO-[A-F0-9]{20}',r['code'])
            or not isinstance(r.get('name'),str) or not 1<=len(r['name'])<=150 or r.get('kind') not in ('school','business')
            or r.get('status') not in ('approved','pending','suspended') or type(r.get('linked')) is not bool):return None
    return [{k:r[k] for k in ('code','name','kind','status','linked')} for r in rows]

def install_ageb_pay_bridge(app,db,User,roles_required):
    m=app.extensions['ageb_models'];School=m['PartnerSchool'];Member=m['PartnerMember'];Audit=m['Audit']
    def school_for(sid):
        if current_user.role!='admin':
            member=db.session.get(Member,current_user.id,populate_existing=True)
            if not member or not member.active or member.role!='coordinator' or member.school_id!=sid:abort(403)
        school=db.get_or_404(School,sid)
        if school.status!='approved':abort(403)
        return school

    def audited(message):
        db.session.add(Audit(actor_id=current_user.id,action=message));db.session.commit()

    def render(school=None,admin=False):
        conf=configuration();status=None;invitation=None;roster=None;message=None
        options=School.query.filter_by(status='approved').order_by(School.name).limit(200).all() if admin else []
        if request.method=='POST':
            if not conf:abort(409,description='AGEB Pay bridge is not configured.')
            if request.form.get('confirm')!='yes':abort(400)
            action=request.form.get('action')
            # Enrollment and verified second factor required for any external administrative action.
            mfa=db.session.get(m['StaffMFA'],current_user.id)
            if not mfa or not app.extensions['ageb_mfa_session_valid'](current_user):abort(403,description='Enable two-factor authentication and sign in again first.')
            selected=school
            if admin:
                sid=request.form.get('school_id','')
                if sid not in ('','root'):
                    if not re.fullmatch('[1-9][0-9]{0,9}',sid):abort(400)
                    selected=school_for(int(sid))
            school_key=('AGEB-SCHOOL-'+str(selected.id)) if selected else ('AGEB-ROOT' if request.form.get('school_id')=='root' else None)
            if action=='status':
                data=exchange(conf,'/api/network/status',{'school_key':school_key} if school_key else {})
                status=sanitized_status(data,school_key)
                message='Status received.' if status else 'Portal unavailable or response not accepted.'
            elif action=='invite':
                if not school_key:abort(400)
                data=exchange(conf,'/api/network/invite',{'school_key':school_key,'school_name':selected.name if selected else 'AGEB ONLINE SCHOOL'})
                value=data.get('invitation_code') if data else None
                invitation=value if isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_-]{43}',value) else None
                message='Private invitation generated.' if invitation else 'Invitation could not be generated. Check connection or existing link.'
                if invitation:audited('AGEB Pay network invitation issued for '+school_key)
            elif action=='roster' and admin:
                roster=sanitized_roster(exchange(conf,'/api/network/organizations',{}))
                message='Organization records received.' if roster is not None else 'Portal unavailable or response not accepted.'
            elif action=='review' and admin:
                code=request.form.get('code','');decision=request.form.get('decision');reason=request.form.get('reason','').strip()
                if (not re.fullmatch(r'APO-[A-F0-9]{20}',code) or decision not in ('approve','suspend')
                    or not 1<=len(reason)<=150 or (decision=='approve' and request.form.get('documents_checked')!='yes')):abort(400)
                data=exchange(conf,'/api/network/review',dict(code=code,action=decision,reason=reason,documents_checked=request.form.get('documents_checked')=='yes',actor=str(current_user.id)))
                ok=data and data.get('code')==code and data.get('status')==('approved' if decision=='approve' else 'suspended')
                message='Review recorded in AGEB Pay.' if ok else 'Review not confirmed; refresh status before retrying.'
                if ok:audited(f'AGEB Pay organization {code}: {decision}')
            else:abort(400)
        response=app.make_response(render_template('ageb_pay_control.html',configured=bool(conf),portal=conf[0] if conf else None,school=school,schools=options,admin=admin,status=status,invitation=invitation,roster=roster,message=message))
        response.headers['Cache-Control']='no-store'
        response.headers['X-Robots-Tag']='noindex'
        response.headers['Referrer-Policy']='no-referrer'
        return response

    @app.route('/admin/ageb-pay',methods=['GET','POST'])
    @roles_required('admin')
    def ageb_pay_control():return render(admin=True)

    @app.route('/partners/schools/<int:sid>/ageb-pay',methods=['GET','POST'])
    @roles_required('admin','partner')
    def partner_pay_bridge(sid):return render(school=school_for(sid))
