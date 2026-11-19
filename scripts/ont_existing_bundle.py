"""Build a review-only overlay from read-only live source copies. Never deploys/restarts."""
import argparse,ast,hashlib,json,re,shutil,subprocess,zipfile
from pathlib import Path

HOOK='''# BEGIN ONT EXISTING SITE - feature flags OFF by default
if postgres_store is not None:
    try:
        from ont_mission.integration import install as install_ont_existing
        install_ont_existing(app, postgres_store, os.environ)
        WEB_PUBLIC_ENDPOINTS.update(app.extensions.get('ont_existing_integration', {}).get('public_endpoints', ()))
    except (ValueError, OSError, ImportError):
        app.logger.warning('ONT disabled: invalid ONT configuration; existing website continues')
# END ONT EXISTING SITE

'''


def patch_web(source):
    if 'ont_mission' in source:raise ValueError('LIVE_ONT_INTEGRATION_ALREADY_PRESENT_REVIEW_REQUIRED')
    for name in ('postgres_store','WEB_PUBLIC_ENDPOINTS','app','os'):
        if not re.search(r'\b'+name+r'\b',source):raise ValueError('LIVE_INTEGRATION_ANCHOR_MISSING')
    anchors=list(re.finditer(r'^if __name__ == [\'"]__main__[\'"]:\s*$',source,re.M))
    if len(anchors)!=1:raise ValueError('LIVE_MAIN_ANCHOR_AMBIGUOUS')
    pos=anchors[0].start();patched=source[:pos]+HOOK+source[pos:]
    ast.parse(patched,feature_version=(3,11))
    return patched


def patch_navigation(source):
    if 'ont_site_navigation' in source:raise ValueError('LIVE_ONT_NAV_ALREADY_PRESENT')
    anchors=list(re.finditer(r'<nav\b[^>]*class=[\'"][^\'"]*sidebar[^\'"]*[\'"][^>]*>',source))
    if len(anchors)!=1:raise ValueError('LIVE_NAV_ANCHOR_AMBIGUOUS')
    pos=anchors[0].end()
    return source[:pos]+"\n{% include 'ont_site_navigation.html' %}"+source[pos:]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='artifacts/ont_existing_overlay')
    args=parser.parse_args()
    root=Path('.').resolve();output=Path(args.output).resolve()
    if not output.is_relative_to(root/'artifacts'):raise ValueError('PRIVATE_ARTIFACT_OUTPUT_REQUIRED')
    if output.exists():raise ValueError('OVERLAY_EXISTS_NO_OVERWRITE')
    output.mkdir(parents=True,mode=0o700)
    originals=output/'live_readonly';originals.mkdir(mode=0o700)
    key=Path.home()/'.ssh/arenhost_codex'
    source_files={}
    for name in ('web_app.py','templates/base.html'):
        command=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15','-i',str(key),
                 'telkomak@195.88.211.214','cat /home/telkomak/public_html/apps_ta_palangkaraya/'+name]
        read=subprocess.run(command,capture_output=True,timeout=30,check=True)
        path=originals/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(read.stdout);path.chmod(0o600)
        source_files[name]=read.stdout.decode('utf-8')
    overlay=output/'overlay';overlay.mkdir()
    (overlay/'web_app.py').write_text(patch_web(source_files['web_app.py']),encoding='utf-8')
    (overlay/'templates').mkdir()
    (overlay/'templates/base.html').write_text(patch_navigation(source_files['templates/base.html']),encoding='utf-8')
    shutil.copytree(root/'ont_mission',overlay/'ont_mission',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for name in ('ont_mission.html','ont_upload.html','ont_unavailable.html','ont_site_navigation.html'):
        shutil.copyfile(root/'templates'/name,overlay/'templates'/name)
    (overlay/'static').mkdir()
    for name in ('ont_upload.js','ont_mission.js'):shutil.copyfile(root/'static'/name,overlay/'static'/name)
    shutil.copyfile(root/'ont_existing_worker.py',overlay/'ont_existing_worker.py')
    shutil.copytree(root/'migrations/ont_staging',output/'manual_ont_migrations')
    manifest={'mode':'REVIEW_ONLY_NOT_DEPLOYED','production_changed':False,'flags':'OFF',
        'live_before_sha256':{n:hashlib.sha256((originals/n).read_bytes()).hexdigest() for n in source_files},
        'overlay_sha256':{str(p.relative_to(overlay)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted(overlay.rglob('*')) if p.is_file()},
        'deployment_rule':'Abort if live_before hashes changed. Backup first. Migrations/flags require separate approval.'}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    with zipfile.ZipFile(output/'ont_existing_review_bundle.zip','w',zipfile.ZIP_DEFLATED) as z:
        for p in sorted(overlay.rglob('*')):
            if p.is_file():z.write(p,str(p.relative_to(output)))
        z.write(output/'manifest.json','manifest.json')
    print(json.dumps({'state':'REVIEW_BUNDLE_BUILT_NOT_DEPLOYED','overlay_files':len(manifest['overlay_sha256']),
                      'live_files_patched_locally':list(source_files),'manifest_path':str(output/'manifest.json')}))

if __name__=='__main__':main()
