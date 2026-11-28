"""Single-flight import consumer. No browser/login, Telegram sender, or legacy bot import."""
from pathlib import Path
import hashlib,re
from .tsel import parse,InvalidWorkbook
from .tactical_worker import Worker
from .progress_service import prepare


class ImportWorker:
    def __init__(self,repository,queue,root,settings,*,enabled=False,drive_adapter=None):
        self.repository=repository;self.queue=queue;self.root=Path(root);self.settings=settings
        self.enabled=enabled;self.drive=drive_adapter

    def run_one(self):
        if not self.enabled:return {'state':'DISABLED'}
        lock=Worker(self.root)
        lock.validate_paths()
        with lock.single_flight():
            job=self.queue.claim()
            if not job:return {'state':'IDLE'}
            path=None;state='COMMITTED'
            try:
                kind=job['kind']
                if kind in {'tsel.local','tsel.import'}:
                    drive_version=None
                    if kind=='tsel.import':
                        if self.drive is None:
                            self.queue.finish(job,'BLOCKED',{'code':'RESTRICTED_DRIVE_ADAPTER_REQUIRED'})
                            return {'job_id':job['id'],'state':'BLOCKED'}
                        path,drive_version=self.drive.fetch(job['payload']['file_id'],self.root/'pending')
                    else:
                        token=job['payload'].get('file_token','')
                        if not re.fullmatch(r'[a-f0-9]{32}',token):raise ValueError('PRIVATE_FILE_TOKEN_INVALID')
                        path=self.root/'pending'/(token+'.xlsx')
                        if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):raise ValueError('PRIVATE_FILE_PATH_INVALID')
                        with path.open('rb') as stream:
                            digest=hashlib.file_digest(stream,'sha256').hexdigest()
                        if digest!=job['payload'].get('sha256'):raise ValueError('STAGED_FILE_HASH_MISMATCH')
                    parsed=parse(path,self.repository.master())
                    result=self.repository.commit_tsel(parsed,job['actor_id'])
                    result['stats']=parsed.stats
                    if drive_version is not None:
                        try:self.drive.archive_after_commit(job['payload']['file_id'],drive_version,result)
                        except Exception:
                            state='UNCERTAIN';result['archive_code']='COMMITTED_ARCHIVE_RECONCILIATION_REQUIRED'
                elif kind=='report.progress':
                    result=prepare(self.repository,self.settings,sa=None if job['scope']=='Branch' else job['scope'])
                elif kind=='exceptions.scan':
                    from .dashboard_data import record_observation
                    data=record_observation(self.repository,sa=None if job['scope']=='Branch' else job['scope'])
                    result={'anomalies':data['anomalies'],'kendala':data['kendala'],'revision':data['revision']}
                else:
                    state='BLOCKED';result={'code':'DEDICATED_SOURCE_ADAPTER_NOT_APPROVED'}
            except (InvalidWorkbook,ValueError):
                state='FAILED';result={'code':'SOURCE_VALIDATION_FAILED'}
            except Exception:
                state='UNCERTAIN';result={'code':'IMPORT_OUTCOME_REQUIRES_RECONCILIATION'}
            # Persist outcome before removing retained source. DB failure leaves the source intact.
            self.queue.finish(job,state,result)
            if path and state=='COMMITTED':path.unlink(missing_ok=True)
            return {'job_id':job['id'],'state':state}
