"""One-shot existing-site worker. OFF: no legacy imports, DB queries, login or sends."""
import json,os

if __name__=='__main__':
    env=dict(os.environ)
    if env.get('ONT_ENABLED','false').lower()!='true' or env.get('ONT_IMPORT_WORKER_ENABLED','false').lower()!='true':
        print(json.dumps({'state':'DISABLED'}))
    else:
        from ont_mission.existing_worker import create_worker
        import postgres_store
        worker=create_worker(postgres_store,env)
        print(json.dumps(worker.run_one() if worker else {'state':'DISABLED'}))
