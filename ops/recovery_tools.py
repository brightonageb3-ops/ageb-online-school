"""Private operator tools. No production credentials or backups in GitHub.
Requires PostgreSQL client tools and cryptography; does not run in the web app.
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit, parse_qs
from cryptography.fernet import Fernet, InvalidToken

MAX_ARCHIVE = 256 * 1024 * 1024

def connection_env(url):
    p = urlsplit(url)
    if p.scheme not in ('postgresql','postgres') or not p.hostname or not p.username or not p.path.strip('/'):
        raise ValueError('Use a valid direct PostgreSQL connection in the private environment.')
    if '-pooler' in p.hostname: raise ValueError('Use a direct, not pooled connection for backup/restore.')
    q=parse_qs(p.query)
    if q.get('sslmode',['require'])[0] not in ('require','verify-ca','verify-full'):
        raise ValueError('Encrypted PostgreSQL connections are required.')
    env={k:v for k,v in os.environ.items() if not k.startswith('PG') and k not in ('DATABASE_URL','AGEB_BACKUP_KEY','AGEB_RECOVERY_DATABASE_URL')}
    env.update(PGHOST=p.hostname, PGPORT=str(p.port or 5432), PGDATABASE=unquote(p.path.strip('/')), PGUSER=unquote(p.username), PGPASSWORD=unquote(p.password or ''), PGSSLMODE=q.get('sslmode',['require'])[0], PGCONNECT_TIMEOUT='20')
    if 'channel_binding' in q: env['PGCHANNELBINDING']=q['channel_binding'][0]
    return env, (env['PGHOST'],env['PGPORT'],env['PGDATABASE'])

def cipher(key):
    try:return Fernet(key.encode())
    except Exception as exc:raise ValueError('AGEB_BACKUP_KEY must be a valid privately stored Fernet key.') from exc

def encrypted_write(source, dest, key):
    if source.stat().st_size>MAX_ARCHIVE:raise ValueError('Archive exceeds tested size limit; use an approved streaming backup process.')
    raw=source.read_bytes(); f=cipher(key); encrypted=f.encrypt(raw)
    if f.decrypt(encrypted)!=raw: raise ValueError('Backup encryption verification failed.')
    # Exclusive creation prevents replacing an older backup.
    fd=os.open(dest, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd,'wb') as out: out.write(encrypted);out.flush();os.fsync(out.fileno())
    except Exception:
        Path(dest).unlink(missing_ok=True);raise
    return dest

def decrypt_archive(source,target,key):
    if source.stat().st_size > (MAX_ARCHIVE * 2): raise ValueError('Encrypted archive exceeds tested size limit.')
    try:data=cipher(key).decrypt(source.read_bytes())
    except InvalidToken as exc:raise ValueError('Invalid backup authentication; no archive restored.') from exc
    if len(data)>MAX_ARCHIVE:raise ValueError('Archive exceeds tested size limit.')
    with open(target,'xb') as f:f.write(data)
    os.chmod(target,0o600)

def check_private_path(path):
    # Never use a cloned repository as the default or explicit backup directory.
    resolved=path.expanduser().resolve()
    if any((p/'.git').exists() for p in (resolved,*resolved.parents)):
        raise ValueError('Backups must be stored outside every Git working tree.')
    return resolved

def run(cmd,env,timeout=900):
    # Do not expose server messages, URLs, passwords or database content in logs.
    result=subprocess.run(cmd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
    if result.returncode:raise RuntimeError(f'{Path(cmd[0]).name} failed (exit {result.returncode}); investigate privately.')
    return result.stdout.strip()

def backup(destination, source_url, key):
    env,_=connection_env(source_url);cipher(key)
    destination=check_private_path(destination);destination.mkdir(mode=0o700,parents=True,exist_ok=True)
    filename='ageb-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.pgdump.fernet'
    with tempfile.TemporaryDirectory(prefix='ageb-private-backup-') as tmp:
        archive=Path(tmp)/'archive.dump'
        run(['pg_dump','--format=custom','--no-owner','--no-acl','--file',str(archive)],env)
        os.chmod(archive,0o600)
        run(['pg_restore','--list',str(archive)],env)
        dest=encrypted_write(archive,destination/filename,key)
        return dest

def drill(archive,source_url,target_url,key):
    _,source=connection_env(source_url);env,target=connection_env(target_url)
    # Explicit requirement: different host AND recovery-only database name.
    if target==source or target[0]==source[0] or not target[2].startswith('ageb_recovery_'):
        raise ValueError('Restore target must be on a different host and named ageb_recovery_*.')
    archive=check_private_path(archive)
    existing=run(['psql','-X','-A','-t','-v','ON_ERROR_STOP=1','-c',"SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema') AND table_type='BASE TABLE'"],env)
    if existing!='0':raise ValueError('Recovery target is not empty; refusing to write.')
    with tempfile.TemporaryDirectory(prefix='ageb-private-drill-') as tmp:
        plaintext=Path(tmp)/'archive.dump';decrypt_archive(archive,plaintext,key)
        run(['pg_restore','--list',str(plaintext)],env)
        run(['pg_restore','--single-transaction','--exit-on-error','--no-owner','--no-acl','--dbname',target[2],str(plaintext)],env)
    tables=run(['psql','-X','-A','-t','-v','ON_ERROR_STOP=1','-c',"SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'"],env)
    key_tables=run(['psql','-X','-A','-t','-v','ON_ERROR_STOP=1','-c',"SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' AND table_name IN ('user','classroom','fee','partner_school','partner_member','finance_budget','recruit_vacancy')"],env)
    if not tables.isascii() or not tables.isdigit() or int(tables)<87 or key_tables!='7':raise ValueError('Restored schema did not pass AGEB release checks.')
    return int(tables),int(key_tables)

def main():
    parser=argparse.ArgumentParser(description=__doc__);cmds=parser.add_subparsers(dest='command',required=True)
    b=cmds.add_parser('backup');b.add_argument('--destination',type=Path,required=True)
    r=cmds.add_parser('drill');r.add_argument('--archive',type=Path,required=True);r.add_argument('--confirm-isolated-target',action='store_true',required=True)
    args=parser.parse_args();source=os.environ.get('DATABASE_URL','');key=os.environ.get('AGEB_BACKUP_KEY','')
    try:
        if args.command=='backup':
            print('Encrypted authenticated backup created:',backup(args.destination,source,key).name)
        else:
            tables,keys=drill(args.archive,source,os.environ.get('AGEB_RECOVERY_DATABASE_URL',''),key);print(f'Isolated restore validated: {tables} tables, {keys} key tables.')
    except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired) as exc:
        # Validation messages are intentionally generic. OSError can contain private paths.
        print('Recovery operation failed:',str(exc) if isinstance(exc,(ValueError,RuntimeError)) else type(exc).__name__);return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
