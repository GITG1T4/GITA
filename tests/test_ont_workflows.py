import hashlib,hmac,json,subprocess,time,unittest
from pathlib import Path
from ont_mission.service_auth import verify


class WorkflowTests(unittest.TestCase):
    def files(self):return sorted(Path('workflows/ont').glob('*.json'))
    def test_four_workflows_inactive_and_http_disabled(self):
        self.assertEqual(len(self.files()),4)
        for file in self.files():
            data=json.loads(file.read_text());self.assertFalse(data['active']);self.assertTrue(data['name'].startswith('ONT -'))
            self.assertTrue(all(n.get('disabled') is True for n in data['nodes'] if n['type']=='n8n-nodes-base.httpRequest'))
            for n in data['nodes']:
                if n['type']=='n8n-nodes-base.httpRequest':
                    self.assertFalse(n['parameters']['options']['redirect']['redirect']['followRedirects'])
            self.assertFalse(any('telegram' in n['type'].lower() for n in data['nodes']))
            self.assertFalse(any(n['type']=='n8n-nodes-base.scheduleTrigger' for n in data['nodes']))
            names={n['name'] for n in data['nodes']}
            for source,edges in data['connections'].items():
                self.assertIn(source,names)
                for group in edges['main']:
                    for edge in group:self.assertIn(edge['node'],names)
    def test_generated_node_hmac_verifies_and_replay_denied(self):
        # Run actual exported Code node locally with synthetic env; no HTTP request.
        key='synthetic-test-key-only-32-characters-long'
        for file in self.files():
            workflow=json.loads(file.read_text());code=next(n['parameters']['jsCode'] for n in workflow['nodes'] if n['type']=='n8n-nodes-base.code')
            harness="const $env=new Proxy({ONT_STAGING_RUNTIME_APPROVED:'true',ONT_ENVIRONMENT:'staging',ONT_API_BASE_URL:'https://staging.invalid'},{get:(o,k)=>o[k]||'"+key+"'});const $execution={id:'test-1'},$input={first:()=>({json:{file_id:'SYNTHETIC_PRIVATE_FILE_ID'}})};const fn=new Function('$env','$execution','$input','require',"+json.dumps(code)+");console.log(JSON.stringify(fn($env,$execution,$input,require)[0].json));"
            output=json.loads(subprocess.run(['node','-e',harness],capture_output=True,text=True,check=True).stdout)
            body=output['body'].encode();kind=json.loads(body)['kind'];seen=set()
            def claim(nonce,stamp):
                if nonce in seen:return False
                seen.add(nonce);return True
            headers={'X-ONT-Timestamp':output['timestamp'],'X-ONT-Nonce':output['nonce'],'X-ONT-Signature':output['signature']}
            self.assertEqual(verify(body,headers,key,kind,claim)['kind'],kind)
            with self.assertRaisesRegex(ValueError,'REPLAY'):verify(body,headers,key,kind,claim)
            with self.assertRaises(ValueError):verify(body+b' ',headers,key,kind,claim)
            with self.assertRaises(ValueError):verify(body,headers,key,kind,claim,now=int(output['timestamp'])+500)

    def test_draft_ids_stable_and_invalid_destination_rejected(self):
        from scripts.build_ont_workflows import build,SPECS
        for spec in SPECS:
            self.assertEqual(build(*spec),build(*spec))
        code=next(n['parameters']['jsCode'] for n in build(*SPECS[0])['nodes'] if n['type']=='n8n-nodes-base.code')
        for url in ['http://staging.invalid','https://user:password@staging.invalid','https://staging.invalid/path']:
            harness="new Function('$env',"+json.dumps(code)+")({ONT_STAGING_RUNTIME_APPROVED:'true',ONT_ENVIRONMENT:'staging',ONT_API_BASE_URL:"+json.dumps(url)+"});"
            run=subprocess.run(['node','-e',harness],capture_output=True,text=True)
            self.assertNotEqual(run.returncode,0)
            self.assertIn('ONT_HTTPS_API_REQUIRED',run.stderr)
