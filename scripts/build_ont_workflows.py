"""Generate importable, inactive n8n drafts. Does not connect to n8n or any API."""
import json
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL

SPECS=[('01','Tactical Scheduled Fetch','tactical.fetch','ONT_TACTICAL_QUEUE_HMAC_KEY'),
       ('02','TSEL Drive Inbox','tsel.import','ONT_TSEL_QUEUE_HMAC_KEY'),
       ('03','Telegram Progress Reporter','report.progress','ONT_REPORT_QUEUE_HMAC_KEY'),
       ('04','Exceptions & Escalation','exceptions.scan','ONT_EXCEPTION_QUEUE_HMAC_KEY')]


def build(number,title,kind,key_name):
    ids=[]
    def uuid4():
        ids.append(1)
        return uuid5(NAMESPACE_URL,'ont-mission:'+kind+':'+str(len(ids)))
    code="""if ($env.ONT_STAGING_RUNTIME_APPROVED !== 'true' || $env.ONT_ENVIRONMENT !== 'staging') throw new Error('ONT_RUNTIME_NOT_APPROVED');
if (!/^https:\\/\\/[^\\s\\/?#@:]+(?::[0-9]+)?$/.test($env.ONT_API_BASE_URL || '')) throw new Error('ONT_HTTPS_API_REQUIRED');
const crypto=require('crypto');
const key=$env.KEY_NAME;
if (!key || key.length<32) throw new Error('ONT_SCOPED_KEY_REQUIRED');
const input=$input.first()?.json||{};
const job={kind:'JOB_KIND',scope:'Branch',request_id:String($execution.id)};
if (job.kind==='tsel.import') {if (!/^[A-Za-z0-9_-]{16,200}$/.test(input.file_id||'')) throw new Error('PRIVATE_FILE_ID_REQUIRED');job.file_id=input.file_id;}
const body=JSON.stringify(job),timestamp=String(Math.floor(Date.now()/1000)),nonce=crypto.randomUUID();
const digest=crypto.createHash('sha256').update(body).digest('hex');
const signature=crypto.createHmac('sha256',key).update(['POST','/api/ont/jobs',timestamp,nonce,digest].join('\\n')).digest('hex');
return [{json:{body,timestamp,nonce,signature}}];""".replace('KEY_NAME',key_name).replace('JOB_KIND',kind)
    nodes=[{'id':str(uuid4()),'name':'Manual Review Only','type':'n8n-nodes-base.manualTrigger','typeVersion':1,'position':[0,0],'parameters':{}},
           {'id':str(uuid4()),'name':'Sign metadata only','type':'n8n-nodes-base.code','typeVersion':2,'position':[260,0],'parameters':{'jsCode':code}},
           {'id':str(uuid4()),'name':'Queue API - DISABLED','type':'n8n-nodes-base.httpRequest','typeVersion':4.2,'position':[520,0],
            'disabled':True,'retryOnFail':False,'parameters':{'method':'POST','url':'={{ $env.ONT_API_BASE_URL + "/api/ont/jobs" }}',
              'sendHeaders':True,'headerParameters':{'parameters':[{'name':'Content-Type','value':'application/json'},
                {'name':'X-ONT-Timestamp','value':'={{ $json.timestamp }}'},{'name':'X-ONT-Nonce','value':'={{ $json.nonce }}'},
                {'name':'X-ONT-Signature','value':'={{ $json.signature }}'}]},
              'sendBody':True,'contentType':'raw','rawContentType':'application/json','body':'={{ $json.body }}','options':{'timeout':30000,'redirect':{'redirect':{'followRedirects':False}}}}},
           {'id':str(uuid4()),'name':'Approval and dependencies','type':'n8n-nodes-base.stickyNote','typeVersion':1,'position':[0,230],
            'parameters':{'content':'DRAFT / DO NOT ACTIVATE. No schedule approved. HTTP node intentionally disabled. Requires scoped HMAC key, persistent nonce/job dedupe API, approved dedicated worker/Drive Inbox, and report sender via existing Bot SA. Never put workbook binaries or PII in execution data. Endpoint not deployed.','width':760,'height':190}}]
    return {'name':'ONT - '+number+' '+title,'active':False,'nodes':nodes,
            'connections':{'Manual Review Only':{'main':[[{'node':'Sign metadata only','type':'main','index':0}]]},
                           'Sign metadata only':{'main':[[{'node':'Queue API - DISABLED','type':'main','index':0}]]}},
            'settings':{'executionOrder':'v1','timezone':'Asia/Jakarta','saveDataErrorExecution':'none','saveDataSuccessExecution':'none','saveExecutionProgress':False,'saveManualExecutions':False},
            'pinData':{},'tags':[]}


if __name__=='__main__':
    root=Path('workflows/ont');root.mkdir(parents=True,exist_ok=True)
    for number,title,kind,key in SPECS:(root/(number+'_'+kind.replace('.','_')+'.json')).write_text(json.dumps(build(number,title,kind,key),indent=2)+'\n',encoding='utf-8')
    print('4 inactive n8n workflow drafts created; no network operations')
