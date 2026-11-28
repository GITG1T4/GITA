"""OFF-by-default one-shot entrypoint; never starts a polling loop or reads legacy .env."""
import json,os
from ont_mission.staging_worker import create_worker

if __name__=='__main__':
    worker=create_worker(dict(os.environ))
    print(json.dumps(worker.run_one() if worker else {'state':'DISABLED'}))
